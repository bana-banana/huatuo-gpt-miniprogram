# -*- coding: utf-8 -*-
"""病情初诊流水线：多轮对话 → JSON 小结 → 风险规则兜底。

为什么后端要控制轮次和模式（而不是全交给模型）：
    实测（见 out/demo-run.md）用户说"外婆 68 岁胸口闷，昨晚开始"，这已命中
    Prompt 高危信号清单第一条"胸闷"，但 7B 模型只是继续追问"是否有其他症状"。
    → 高风险判定不能只依赖模型输出，后端必须有关键词规则兜底并强制置顶警示。
"""
import re
import time
import threading

from . import (catalog, config, crossborder, intent_guard, json_extract, kb, llm_client, normalize, project_data,
               prompt_builder, trauma)

# 高危词表在 config 里（分两级），这里负责生成"容忍口语插入"的正则
_risk_pattern_cache = None
_soon_pattern_cache = None

# ★ 繁简归一：香港用户大量用繁体，实测「胸口悶」用简体词表「胸闷」匹配不上（长者胸闷漏判）。
# 这里只做"症状/部位/数量"相关的高频字映射，不追求完整繁简转换——
# 目的是让风险词能匹配上，不是把文本改写。
_TRAD_TO_SIMP = str.maketrans({
    "悶": "闷", "氣": "气", "發": "发", "燒": "烧", "熱": "热", "暈": "晕", "嘔": "呕",
    "見": "见", "紅": "红", "動": "动", "無": "无", "癢": "痒", "腫": "肿", "頭": "头",
    "頸": "颈", "關": "关", "節": "节", "醫": "医", "藥": "药", "檢": "检", "驗": "验",
    "復": "复", "診": "诊", "費": "费", "價": "价", "錢": "钱", "歲": "岁", "個": "个",
    "時": "时", "間": "间", "週": "周", "來": "来", "會": "会", "講": "讲", "邊": "边",
    "處": "处", "覺": "觉", "開": "开", "門": "门", "體": "体", "溫": "温", "歷": "历",
    "腳": "脚", "腎": "肾", "膽": "胆", "腦": "脑", "腸": "肠", "癥": "症", "狀": "状",
    "數": "数", "幾": "几", "隻": "只", "點": "点", "樣": "样", "問": "问", "題": "题",
    # 时长类常用字（实测漏了这两个，「兩個禮拜」归一失败，摘要补全识别不到）
    "兩": "两", "禮": "礼", "鐘": "钟", "續": "续", "週": "周", "劇": "剧",
    # 问价/问流程场景常用字（实测「補牙」没转成「补牙」，「问价」改写时会露繁体）
    "補": "补", "齒": "齿", "療": "疗", "掛": "挂", "預": "预", "約": "约",
    "報": "报", "銷": "销", "種": "种", "諮": "咨", "詢": "询", "矯": "矫",
    "潔": "洁", "貴": "贵", "麼": "么", "嗎": "吗", "後": "后",
})


def to_simplified(text):
    """把繁体高频字转成简体，仅用于规则匹配，不改动展示文本。"""
    return str(text or "").translate(_TRAD_TO_SIMP)


_CN_DIGIT = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
             "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def _cn_ten(m):
    """把「十 / 十三 / 三十 / 三十六」换成阿拉伯数字。"""
    a, b = m.group(1), m.group(2)
    tens = _CN_DIGIT.get(a, 1) if a else 1
    ones = _CN_DIGIT.get(b, 0) if b else 0
    return str(tens * 10 + ones)


def _norm_nums(text):
    """把「三 / 三十」这类中文数字换成阿拉伯数字，只用于比较，不改展示。

    用途：判断"摘要里是不是已经写过这个时长/年龄"。模型会写「持续头痛3天」，
    用户原话是「三天了」，字面上毫无共同点，不归一就会重复补成
    「持续头痛3天；三天，28岁」（2026-10-31 案例矩阵 A1 实际输出）。
    """
    s = str(text or "")
    s = re.sub(r"([一二两三四五六七八九])?十([一二三四五六七八九])?", _cn_ten, s)
    for cn, d in (("一", "1"), ("二", "2"), ("两", "2"), ("三", "3"), ("四", "4"),
                  ("五", "5"), ("六", "6"), ("七", "7"), ("八", "8"), ("九", "9")):
        s = s.replace(cn, d)
    # 「三日」和「三天」是同一个意思：不统一，「头痛三天」与用户原话「咗三日」对不上，
    # 摘要里就会重复补一句「；持续三日」（2026-10-31 粤语案例 A5 实际输出）。
    return s.replace("日", "天")


# 模型会自造一个「严重程度」字段（实测「…；严重程度为'轻度'；…」），五个字段里没有这一项，
# 留着既占地方又像个医学判断，直接剪掉。
_INVENTED_SEVERITY = re.compile(
    r"[；;，,。]?\s*严重程度\s*(?:为|是|约|大概)?\s*[:：]?\s*['‘’\"“”]?"
    r"[^；;，,。'‘’\"“”]{0,8}['‘’\"“”]?")

# 模型爱在「病情摘要」里猜病名（实测：「这些症状可能与多种疾病有关，如消化系统问题
# （如胃肠炎）或心理健康状况（如抑郁症）」）。病情摘要只该复述患者说了什么，
# 猜病名属于诊断，是这个产品明确不做的部分——而且猜错了会直接吓到人。
_SUMMARY_SPECULATION = re.compile(
    r"(可能|也许|大概|考虑)(与|是|为|由|有|存在)|可能与.{0,12}有关|可能性|疑似|不排除")

# ★ 2026-11-01：「病情摘要」里塞整段医嘱。实测「脸上长痘了 想去刷酸 / 很多年了 / 20」那轮，
#   模型给出的摘要是「你好！根据你提供的信息，我建议你去看皮肤科或美容科。你可以考虑去
#   皮肤科医生那里检查一下…你也可以尝试一些家庭疗法…」——三百多字，而且那是建议不是症状。
#   摘要卡是「已整理信息」，放医嘱会让人以为那是医生说的话。处理：剪寒暄 → 判口吻 → 作废回退。
_SUMMARY_ADVICE = re.compile(
    r"我建议|建议你|建议您|可以尝试|最好还是|应该去|推荐你|推荐您|请及时|注意休息|多喝水")
_SUMMARY_GREETING = re.compile(
    r"^(你好|您好|谢谢|好的|嗯|根据你提供的信息|根据您提供的信息)[！!。，,、\s]*")
_SUMMARY_MAX_CHARS = 80
# 模型还会把**提示词里的占位符**原样抄进摘要。实测「脸上长痘 想刷酸」那一轮，
# 摘要给的是「【主要症状】+【持续时间】；20岁」——括号里是我们模板的字段名，不是患者说的话。
# 摘要字段里出现任何【…】都当作照抄模板处理（渲染层的【病情摘要】是自己加的，不经过这里）。
_SUMMARY_TEMPLATE = re.compile(r"【[^】]{1,12}】")




# 允许「中间插字」的高危词白名单。
# 为什么需要白名单：用户口语会把「胸闷」写成「胸口闷」，精确匹配会漏判（医疗场景漏判最致命），
# 所以原本给所有两字词都放宽 2 个字。但这样「顺便查个血」会被匹配成「便血」——
# 实测把「高血压规律复诊开药」误判成「立即急诊/拨打 120」（out/inspect-DE.txt 案例 3）。
# 结论：**只给真正会被插字的症状词放宽，其余高危词一律精确匹配。**
_GAP_OK = ("胸闷", "胸痛", "气促", "心悸", "头晕", "头痛", "腹痛", "腹泻")


# 否定词：粤语「冇發燒」、书面「没有发烧」都不能算命中该症状。
# 实测（2026-10-22）：用户写「冇發燒冇腫」，risk_flags 里却出现「发烧」，
# 把常规补牙的病例挂上了「建议尽快就医」。与「查个血被判成便血」同属匹配放宽的代价。
_NEG_CHARS = "冇沒没唔無无不未非"
_NEG_WINDOW = 3          # 只回看紧邻的 3 个字，避免把上一句的否定算到这一句


def _hits(pats, text):
    """在 text 里找命中的高危词，跳过被否定的（「冇發燒」不算「发烧」）。"""
    out = []
    for kw, pat in pats:
        for m in pat.finditer(text):
            pre = text[max(0, m.start() - _NEG_WINDOW):m.start()]
            if any(c in _NEG_CHARS for c in pre):
                continue
            out.append(kw)
            break
    return out


# 模型自己在对话里报的价必须剪掉（项目红线：价格只能来自本地费用表）。
# 实测：提示词里写了「绝对不要给出费用数字」，模型照样答「几百到几千元之间」——
# 与既往经验一致（小模型不遵守"禁止类"要求，只跟随"取值清单"），所以只能后端剪。
_MONEY = re.compile(
    r"(\d+|[一二三四五六七八九十百千万两几]{1,4})\s*(到|至|~|－|-)?\s*"
    r"(\d+|[一二三四五六七八九十百千万两几]{0,4})\s*(元|块|块钱|人民币)")
_MONEY_SENT = re.compile(r"[^。！？；\n]+[。！？；\n]?")

# 用户问价钱的识别词（问诊链路里只做提示，绝不报价）
_PRICE_ASK = re.compile(r"錢|钱|收费|收費|费用|費用|价格|價格|價錢|价钱|幾多|多少钱")


def strip_price_claims(text):
    """删掉模型自己编的价格句，返回 (新文本, 删掉的句数)。

    只认「数字/几百几千 + 元/块」这类明确的金额表述；
    「费用因诊所而异」这种不带金额的话保留，避免把回复剪空。
    """
    if not text:
        return text, 0
    kept, dropped = [], 0
    for sent in _MONEY_SENT.findall(text):
        if _MONEY.search(sent):
            dropped += 1
            continue
        kept.append(sent)
    out = "".join(kept).strip()
    return out, dropped


# 摘要兜底时要去掉的寒暄与反问：实测用户原话「你好我运动完之后头晕恶心想吐怎么办」
# 直接当摘要读起来像聊天记录，不像病情摘要。
_GREET_PREFIX = re.compile(r"^(?:你好|您好|医生你好|醫生你好|医生|醫生|请问|請問|喂|嗨)+[，,、。呢\s]*")
_QUESTION_TAIL = re.compile(
    r"(?:怎么办|怎样办|怎麼辦|怎么办才好|如何是好|怎么处理|该如何|要不要紧|要紧吗|是什么病|可以吗|好不好|点算好|點算好|点算|點算|点办|點算)+[？?。！!\s]*$")
# 句末单独一个问号也去掉（用户常在句尾随手加）
_TAIL_Q = re.compile(r"[？?\s]+$")


def _grams(s, n=10):
    v = re.sub(r"\s+", "", str(s or ""))
    return {v[i:i + n] for i in range(max(0, len(v) - n + 1))}


# 「<科室名>」这类占位符：模型偶尔会把提示词模板原样抄出来（实测 TC04 整段都是它）。
# ★ 2026-10-26：实测 TC02 抄出来的是**没闭合**的一截——「<2~3句话:主要症状+诱因…」，
# 所以判据不能只看「以 < 开头且以 > 结尾」，**只要值里出现半角/全角左尖括号就当占位符**。
_PLACEHOLDER = re.compile(r"[<＜]")

# 咨询答复里允许出现的头衔；出现目录里没有的就整段不采用（判定标准：不补充表外资历）
_TITLE_WORDS = ["主任医师", "副主任医师", "主治医师", "医师", "教授", "副教授",
                "博士", "硕士", "院士", "院长", "科主任", "学科带头人", "专家"]


def _clean_consult_answer(text, expert):
    t = (text or "").strip()
    if len(t) < 8:
        return ""
    if _PLACEHOLDER.search(t) or re.search(r"[<＜][^>＞]{1,30}[>＞]", t):
        return ""
    if "【病情摘要】" in t or "【风险提示】" in t or "JSON" in t:
        return ""
    # 必须真的在答这位医生（否则是寒暄/跑题，如「你好！请问你最近一次就诊是什么时候？」）
    if (expert.get("姓名") or "") not in t and "擅长" not in t and "职务" not in t:
        return ""
    src = (expert.get("职务") or "") + (expert.get("擅长") or "") + (expert.get("简介") or "")
    for w in _TITLE_WORDS:
        if w in t and w not in src:
            return ""
    return t


def _strip_placeholders(clean, prov):
    """把「模板占位符」形状的字段值清掉，返回清掉的个数。"""
    n = 0
    for k, v in list(clean.items()):
        if isinstance(v, str) and _PLACEHOLDER.search(v):
            clean[k] = ""
            n += 1
        elif isinstance(v, list):
            kept = [x for x in v if not (isinstance(x, str) and _PLACEHOLDER.search(x))]
            if len(kept) != len(v):
                clean[k] = kept
                n += 1
    if n:
        prov["placeholders_removed"] = n
    return n


def _is_prompt_echo(value, prompt_grams, n=10):
    """判断某个字段的值是不是从提示词里照抄的。

    实测（2026-10-22）：给了 few-shot 之后，7B 模型会把示例整段抄进「病情摘要」——
    用户明明说的是「肚痛两周、反酸」，返回的摘要却是示例里的「68岁长者昨晚起胸口闷」。
    这种错误一眼看不出来（格式完全正确、字段齐全），但内容全错，属最危险的一类。
    判据：与 system prompt 有 12 字以上的连续重合即视为照抄。
    """
    v = re.sub(r"\s+", "", str(value or ""))
    if len(v) < n:
        return False
    return bool(_grams(v, n) & prompt_grams)


def strip_echo_fragments(text, prompt_grams):
    """把一段文字里"照抄提示词"的片段剥掉，保留其余部分。

    为什么不用「整体作废」：实测抄的往往只有一句（知识库那行症状表），
    整段丢掉会把病人其它有效描述一起扔掉。剥完还剩得下就留着，剩不下才回退成原话。
    """
    parts = re.split(r"(?<=[。；！？，,])", str(text or ""))
    kept = [p for p in parts if p.strip() and not _is_prompt_echo(p, prompt_grams)]
    out = "".join(kept).strip("，,、；; ")
    return out


# 开场白不许出现的内部口径与医疗承诺
# 开场白不许出现的内部口径与医疗承诺。
# 注意「医保」不在里面：模型实测写过「您需要带上身份证件和医保卡」——这是准备清单里
# 本来就该说的，一刀切会把正常句子毙掉。真正要挡的是**承诺**（能报销 / 一定 / 保证）。
_OPENING_BANNED = ("编码", "目录", "字段", "接口", "后端", "服务器", "参数", "模型",
                   "示例", "演示", "测试", "报销", "定点", "比例",
                   "一定能", "保证", "包治", "包好", "百分百")
_OPENING_SYSTEM = (
    "你在深港跨境医疗平台的导诊窗口工作，说话的对象是患者本人。"
    "请用一句中文，直接回应患者这句话最想问的那件事。"
    "要求：不超过 30 个字；只写一句话；不要寒暄，不要列举，不要重复患者的话；"
    "不要出现任何数字、金额、日期、百分比；不要承诺能报销、能治、一定能约到；"
    "不确定的事就说要问窗口或医生。只输出这一句话，不要解释。"
)


def _core_len(text):
    return len(re.sub(r"[\s，。、！？；：,.!?;:（）【】《》“”‘’…·—-]", "", str(text or "")))


# 金额/比例一旦出现在模型的自由发挥里就一律丢掉——价格只能来自收费目录。
# 刻意**不**禁止所有数字：实测「提前 15-30 分钟到医院」这种答复是有用的，
# 一刀切按「含数字即拒」会把好答案毙掉（第一版就是这么错杀了 8 条）。
# ★ 单位表里**不能收「分」**：它会把「15 分钟」判成金额——同一个错字面第 2 次踩到时
#   线上表现是「rejected:money」，排查全靠这个原因码。
_MONEY_RE = re.compile(r"[元%％$￥]|块钱|[0-9０-９一二两三四五六七八九十百千万几]\s*块|[0-9０-９]\s*(角|万|千)")


def _opening_ok(text, max_chars):
    """自由发挥的句子过不过护栏。不过就返回 (None, 原因)，过了返回 (句子, "on")。

    原因要写清楚（"rejected:len" / "rejected:banned:一定" / …）——否则线上只能看到
    "rejected"，排查时全靠猜。这套字段不显示给患者，只进接口返回体便于诊断。
    """
    t = re.sub(r"[ \t\u3000]+", "", str(text or ""))
    t = t.strip("`\"'“”「」『』*#-").strip()
    if not t:
        return None, "rejected:empty"
    if len(t) > max_chars:
        return None, "rejected:len(%d>%d)" % (len(t), max_chars)
    if _MONEY_RE.search(t):
        return None, "rejected:money"
    hit = [w for w in _OPENING_BANNED if w in t]
    if hit:
        return None, "rejected:banned:" + "/".join(hit)
    if "【" in t or "】" in t:
        return None, "rejected:header"      # 模型自己造了个清单标题，不是答复
    return t, "on"


def safe_opening(text):
    """Screen an acknowledgement without changing its spelling or spacing."""
    line, _ = _opening_ok(text, config.GUARD_OPENING_MAX_CHARS)
    return bool(line and not re.search(r'[\r\n]|<think|系统提示|^\s*#|```', text, re.I))


def _guard_opening(user_text, category, template):
    """给「固定答复」写一句贴合本问题的开场白（模型写，带护栏）。

    用户 2026-11-08 的原话：「不要每次都全是模板回答……先用一段个性化的回答回复患者，
    再附上准备好的一堆套话」。所以这里只负责**那一句**，后面接的仍然是原来的清单。

    返回 (opening, status)：
      status = "on"        模型写好了，可以拼在模板前面
               "short"     问句太短，模板本来就对得上，不折腾模型（0 秒）
               "off"       分支不在白名单 / 总开关关闭
               "failed"    调用失败或超时 → 用模板原文
               "rejected"  模型写的句子没过护栏 → 用模板原文
    任何一条路都不会抛异常、不会阻塞超过 config.GUARD_OPENING_TIMEOUT_SEC。
    """
    if not config.GUARD_OPENING_ENABLED:
        return None, "off"
    if category not in config.GUARD_OPENING_CATEGORIES:
        return None, "off"
    if _core_len(user_text) < config.GUARD_OPENING_MIN_CHARS:
        return None, "short"

    try:
        content, _meta = llm_client.chat_with_system(
            _OPENING_SYSTEM, str(user_text or "").strip(),
            max_tokens=config.GUARD_OPENING_MAX_TOKENS, temperature=0.3)
    except Exception:
        return None, "failed"

    line = re.sub(r"\s+", "", str(content or ""))
    line = line.strip("　 `\"'“”「」『』*#-").strip()
    # 模型偶尔会把整段回答塞进来：只取第一句
    line = re.split(r"(?<=[。！？!?])", line)[0].strip() if line else ""
    if not line:
        return None, "rejected"
    # 护栏一~三：长度 / 金额 / 内部口径与承诺词（见 _opening_ok）
    line, why = _opening_ok(line, config.GUARD_OPENING_MAX_CHARS)
    if not line:
        return None, why
    # 护栏四：不能是模板里已有的句子（那就是复述套话，毫无增益）
    if line in (template or ""):
        return None, "rejected:duplicate"
    return line, "on"


_UNKNOWN_SYSTEM = (
    "你在深港跨境医疗平台的导诊窗口工作，说话的对象是患者本人。"
    "患者这句话不属于描述病情，也没有命中任何固定答复。请直接用中文回答他最想问的事："
    "不超过 60 个字，最多两句话；说人话，不要列举清单，不要寒暄；"
    "不要出现任何数字、金额、日期、百分比；不要承诺能报销、能治好、一定能约到；"
    "拿不准的就说「这个要问收费窗口/导诊台」。只输出回答本身，不要解释你在做什么。"
)


def _unknown_reply(user_text):
    """「陌生的对话信息」的兜底答复（模型写，带护栏）。

    用户 2026-11-08：「碰到这种陌生的对话信息就先调用一下内部模型思考一下这到底属于什么
    问题、应该怎么回答」。原来这类输入一律回「请问主要是哪里不舒服？」——人家问的是
    「我妈行动不便，挂号那天要提前多久到医院」，问的既不是病也不是价，答一句「哪里不舒服」
    等于没听。

    ★ 只在**这句话里一个症状词都没有**时才用（调用方负责判断）。只要在描述身体不适，
    就必须走正常问诊，不能拿模型的自由发挥去替代问诊流程。
    任何异常/护栏不过都返回 (None, 状态)，调用方退回原来的追问句。
    """
    if not config.GUARD_OPENING_ENABLED:
        return None, "off"
    if _core_len(user_text) < config.GUARD_OPENING_MIN_CHARS:
        return None, "short"
    try:
        content, _meta = llm_client.chat_with_system(
            _UNKNOWN_SYSTEM, str(user_text or "").strip(),
            max_tokens=config.GUARD_OPENING_MAX_TOKENS * 2, temperature=0.3)
    except Exception:
        return None, "failed"
    text = str(content or "").strip()
    text = re.sub(r"[ \t\u3000]+", "", text)
    text = text.strip("`\"'“”「」『』*#-").strip()
    if not text:
        return None, "rejected"
    # 只留前两句：模型经常写着写着变成一整段
    sentences = [s for s in re.split(r"(?<=[。！？!?])", text) if s.strip()]
    if len(sentences) > 2:
        text = "".join(sentences[:2])
    text, why = _opening_ok(text, config.GUARD_OPENING_MAX_CHARS * 2)
    if not text:
        return None, why
    return text, "on"


def _compile(words):
    pats = []
    for kw in words:
        n = len(kw)
        # 只有 _GAP_OK 里的词允许「中间插字」，其余一律精确匹配。
        if kw in _GAP_OK:
            gap = 2 if n <= 2 else 1
        else:
            gap = 0
        body = (".{0,%d}" % gap).join(re.escape(c) for c in kw) if gap else re.escape(kw)
        pats.append((kw, re.compile(body)))
    return pats


def _risk_patterns():
    global _risk_pattern_cache, _soon_pattern_cache
    if _risk_pattern_cache is None:
        _risk_pattern_cache = _compile(config.RISK_IMMEDIATE)
    if _soon_pattern_cache is None:
        _soon_pattern_cache = _compile(config.RISK_SOON)
    return _risk_pattern_cache, _soon_pattern_cache

# 信息槽位：用简单启发式判断"这一轮是否已经收集到足够信息"
# 关键词里收了粤语口语（成日/呢排/尋晚/個仔…），否则港粤用户的信息一句都识别不出来。
SLOT_KEYWORDS = {
    "症状": ["痛", "闷", "疼", "咳", "烧", "热", "晕", "吐", "呕", "痒", "肿", "麻",
             "出血", "气促", "无力", "痕", "喘", "屙", "泻", "胀",
             "蛀", "崩", "缺牙", "甩", "酸",
             # 含糊主诉（2026-10-31 案例矩阵实测）：
             # 「最近很累，睡也睡不好，吃也吃不下，一个多月，65岁」原来一个症状槽都没命中，
             # 系统回的是「请问主要是哪里不舒服？」——用户明明已经说了三样。
             # 长者与慢病人群的首次表述大量是这种「说不清哪里、但整个人不对劲」，
             # 词表不收它们，等于把最常见的一类主诉挡在门外。
             "累", "乏力", "疲", "没力气", "睡不好", "睡不着", "失眠", "睡唔著",
             "吃不下", "没胃口", "胃口", "消瘦", "瘦了", "掉秤",
             "发冷", "怕冷", "出汗", "冒汗", "出冷汗", "打喷嚏", "流鼻涕", "流鼻水",
             "鼻塞", "痰", "抖", "抽筋", "心慌", "心跳", "心悸",
             "便秘", "尿频", "尿痛", "耳鸣", "视力", "模糊", "眼花", "口干",
             # 注意：「不舒服 / 难受 / 异样」**故意不收**——它们是纯含糊词，
             # 收了会让「我最近有点不舒服」这类主诉立刻出小结，而那正是该继续追问的情况。
             # ★ 2026-11-08 补「体征 / 病名」一族。
             # 用户实测：「口腔溃疡」连说三遍都还在被问「哪里不舒服」——因为这一族原来一条都不在表里，
             # 表里只有「感觉」（痛/闷/咳…），没有「病名」。而成员3 的症状桥里明明有这些词，
             # 于是系统一边把「口腔溃疡」桥到「中医（口腔黏膜）」，一边在追问阶段装作不认识它。
             # 这一族只收两字以上的词：单字「泡 / 疣 / 癣」会撞上「泡面」「泡脚」。
             "溃疡", "糜烂", "长泡", "水泡", "起泡",
             "白带", "分泌物",
             "脱发", "掉发", "掉头发", "流泪", "脚气", "癣", "疣",
             "红疹", "皮疹", "湿疹", "荨麻疹", "疹子", "血丝", "便血", "尿血",
             "肿块", "包块", "浮肿", "水肿", "瘀青", "淤青", "疤痕",
             "结石", "息肉", "囊肿", "增生", "结节",
             "打嗝", "嗳气", "反酸", "烧心", "胃酸",
             "夜尿", "尿不尽", "漏尿", "尿急",
             "麻木", "僵硬", "痉挛", "抽搐", "多梦", "健忘",
             "发炎", "感染", "肿痛"],
    "时间": ["年", "月", "日", "天", "小时", "周", "昨晚", "尋晚", "今朝", "今天", "刚才",
             "几天", "一直", "反复", "成日", "呢排", "呢幾日", "幾個禮拜", "成個月",
             "一个礼拜", "一个星期", "半小时"],
    "年龄": ["岁", "歲", "老人", "长者", "長者", "外婆", "爷爷", "奶奶", "婆婆", "公公",
             "小朋友", "孩子", "阿婆", "阿公", "阿嫲", "個仔", "個女", "細路", "老人家"],
}
# 效率优先（2026-10-22 用户定调）：不再要求至少聊 2 轮才出小结，一句话信息够就直接出表。
# 准确性优先：仍然要求「说到了症状」+「症状/时间/年龄 里至少两项」，
# 所以「我最近成日覺得唔舒服」这种含糊主诉仍会继续追问，不会硬出一份低质量小结。
MIN_ROUNDS_BEFORE_SUMMARY = 1
MAX_ROUNDS_BEFORE_FORCE = 5        # 超过 5 轮就不再追问，改为收口（仍不出结论）

# ★ 2026-11-08 用户：「e3 又是莫名其妙的科室判断，在信息不齐的情况下就不要弹这个最终结果，
# 太容易误导患者了。」
# 实测 E3「吃了药还是头痛，三天了」：只说了症状和时长、**没说年龄**，系统就弹出了
# 「【病情摘要】…【建议科室】内科【就诊紧急度】常规门诊即可」，还写着「未发现明显高危信号」。
# 更说明问题的是：同一句话加上「35岁」之后，病情摘要与科室**一个字都没变**——
# 也就是说这份「结论」跟信息齐不齐没有关系，它只是模型照着模板把已知的两个词复述了一遍。
# 那样的结论文档给患者看，等于替他做了分诊判断，而判断依据并不存在。
# 所以门槛改成：**症状 / 时长 / 年龄三样齐了才出结论**；缺任何一样就继续问，
# 问到轮次上限仍不齐就走收口（说清缺什么、给替代路径），绝不硬写一份结论。
SUMMARY_SLOTS = ("症状", "时间", "年龄")

_SLOT_LABEL = {"症状": "哪里不舒服", "时间": "大概多久了", "年龄": "今年多大年龄"}

# ★ 2026-11-08：症状槽位的第二个来源 = 成员3 的症状桥关键词（见 catalog.symptom_keyword_hit）。
# 但症状桥里有相当一批关键词其实是「项目 / 服务」而不是「症状」——
# 补牙 / 洗牙 / 拔牙 / 种植牙 / 正畸 / 牙齿美白 / 体检 / 四维彩超 / 玻尿酸 / 肉毒素 /
# 热玛吉 / 双眼皮 / 吸脂 / 隆鼻 … 把这些当成「说到症状」，
# 会让「我想补牙」被要求报时长和年龄。
# 现在挡住它们的是 intent_guard 的诊疗项目闸门（procedure），但那只是**另一道门**，
# 不能当唯一保障：项目闸门的词表没覆盖到的服务名，症状闸门就会漏。
# 所以这里再做一层减法，判定时**只减掉被命中的那个关键词，不是整句作废**——
# 「补牙的时候牙齿疼」里「补牙」被减掉、「牙齿疼」仍然成立。
SERVICE_WORDS = (
    # 牙科项目
    "补牙", "洗牙", "拔牙", "拔智齿", "种植牙", "镶牙", "义齿", "牙齿矫正", "正畸",
    "牙齿美白", "牙齿有洞", "洗过牙", "儿童龋齿",
    # 体检 / 筛查
    "体检", "入职体检", "健康体检", "全身检查", "两癌筛查", "高端体检", "定制体检",
    "妇科体检", "儿童体检", "宫颈癌筛查", "产检", "产前检查", "建档",
    # 影像 / 功能检查
    "四维", "排畸", "彩超", "B超", "超声", "胎儿影像", "脏器超声",
    # 医美项目
    "激光", "注射", "瘦脸", "玻尿酸", "肉毒素", "除皱", "抗衰", "双眼皮",
    "眼袋", "吸脂", "隆鼻", "整形", "微整", "光子嫩肤", "热玛吉", "刷酸", "果酸",
    "水杨酸", "化学焕肤", "祛斑", "祛痣", "祛痘", "医美", "医疗美容", "美白",
    # 生殖 / 产科项目（「备孕」「试管婴儿」是诉求，不是身体不舒服）
    "备孕", "试管婴儿", "人工授精", "顺产", "剖宫产", "待产",
    # 其他服务
    "疫苗", "接种", "计划免疫", "针灸", "推拿", "拔罐", "调理",
)


# ---------- 小结已出之后：这一轮说的话属于哪一类（2026-11-08）----------
# 用户原话：「生了报告之后说的话好像都直接被 ai 忽略了。你是不是设置了满多少轮问答就
# 直接生成诊断报告，也不管信息是否收集完整合理以及患者发的新信息。」
#
# 「满轮出报告」这条规则不存在（MAX_ROUNDS_BEFORE_FORCE 只在凑不齐时触发收口，方向相反），
# 但用户的感受是对的，而且问题更严重：**一旦三样信息判齐，should_summarize() 就永远为真**，
# 此后每一轮都会重出一份小结，而且科室由 kb.retrieve_department(全部用户原话) 决定——
# 「口腔溃疡」在症状桥里是最高权重命中（100+关键词长度），
# 后来才说的「我想找西医」根本进不了排序，所以科室永远是中医（口腔黏膜）。
#
# 现在把「小结已出」当成一个状态：之后每一轮先判它属于哪一类，再决定要不要重出。
#   修正 revise   —— 对结论提意见（西医/中医/不看某科/换个科）→ 按偏好重算科室，重出并说明改了什么
#   补充 supplement —— 又说了新的不舒服 / 时长 / 年龄 → 并入，重出并说明补了什么
#   复述 repeat   —— 把已经说过的又说一遍 → 不重出，明说「已经记下了」
#   追问 / 礼貌收尾由 intent_guard 在更前面接走，到不了这里。
_DEPT_WEST_RE = re.compile(r"(?:西医|西醫|看西医|找西医|西医那边|西医科)")
_DEPT_TCM_RE = re.compile(r"(?:中医|中醫|看中医|找中医|吃中药|喝中药)")
# 「不去中医」「不要中医」「不想看中医」「能不能不看中医」——注意「可以不去中医不」也命中
_DEPT_REJECT_TCM_RE = re.compile(
    r"(?:不|别|沒|没|勿|毋)(?:想|要|去|看|挂|用|考虑|打算|愿意)?[^，。！？,.?；;]{0,4}?(?:中医|中醫)")


class TriageSession(object):
    def __init__(self, session_id="", context=None):
        from .conversation import Context
        self.context = context if context is not None else Context()
        self.context.triage_session = self
        self.session_id = session_id
        self.turn_lock = threading.RLock()
        self.history = []          # [{"role":"user"/"assistant","content":...}]
        self.user_texts = []       # 只保留用户输入，用于风险扫描与槽位判断
        self.summary = None
        self.risk_flags = []
        self.timings = []
        self.kb_depts = []      # 最近一次检索到的科室名，出小结时作为科室候选
        # ★ 2026-11-08：短答要按「上一轮问的是哪个槽位」去理解（用户答「19」就是年龄）。
        self.last_asked_slots = []
        # 由「上一轮问过 X + 这一轮答了个纯数字」直接补上的槽位。
        self.extra_slots = set()
        self.age_value = None
        self._absorbed_age = False
        # 小结已出之后这一轮属于哪一类（revise / supplement / repeat），见 _classify_after_summary。
        self._after_kind = ""
        self._after_note = ""
        # 收口/小结后复述都可能连续命中；每次换一档措辞，避免逐字复读。
        self._closing_count = 0
        self._after_repeat_count = 0
        # 按患者偏好改写科室时留下的变更记录 [(原科室, 新科室)]，用于在答复里说清改了什么。
        self._dept_changes = []
        # Semantic review is the only writer when the new conversation flow is
        # active.  Full dialogue remains in history; patient facts have their
        # own literal-evidence ledger.
        from .clinical_ledger import ClinicalLedger
        self.clinical_ledger = ClinicalLedger()
        self._semantic_active = False
        self._semantic_current_facts = []
        self._semantic_fact_change = False
        self._semantic_plan = None

    def apply_verified_facts(self, semantic_plan, raw_text):
        """Commit only current-turn facts that passed model and evidence checks."""
        from . import referral
        self._semantic_active = True
        self._semantic_plan = semantic_plan or {}
        proposed = self._semantic_plan.get('clinical_facts', [])
        last_question = next((str(msg.get('content', '')) for msg in reversed(self.history)
                              if msg.get('role') == 'assistant'), '')
        accepted = self.clinical_ledger.ingest(raw_text, proposed, last_question=last_question)
        self._semantic_current_facts = accepted
        self._semantic_fact_change = self.clinical_ledger.changed
        self.user_texts = self.clinical_ledger.texts()
        self.extra_slots = {key for key, present in self.clinical_ledger.slots().items() if present}
        ages = [fact['text'] for fact in self.clinical_ledger.active() if fact['kind'] == 'age']
        self.age_value = referral.patient_age(_norm_nums(to_simplified('\n'.join(ages)))) if ages else None
        self.risk_flags = list(dict.fromkeys(flag for text in self.user_texts for flag in self.scan_risk(text)))
        if self._semantic_fact_change and self.missing_slots():
            # A withdrawal can invalidate a previous report even when the turn
            # adds no replacement fact. Never leave that stale report active.
            self.summary = None
        return accepted

    def verified_facts(self):
        return self.clinical_ledger.active()

    # ---------- 风险规则兜底 ----------
    def scan_risk(self, text):
        """高危词扫描（两级）。

        **不能用精确子串匹配**：实测「胸闷」匹配不到用户口语「胸口闷」「胸口有点闷」，
        这类漏判在医疗场景是致命的（commented 自检抓到的第一个 bug）。
        改为「字符序列 + 有限间隙」匹配，但间隙只给白名单词（见 _GAP_OK）。

        ★ 这里必须先做繁简归一：实测粤语文案「胸口悶」是繁体，不做归一就一条都匹配不上，
        risk_flags 会恒为空（而 risk_verdict 做了归一因此能命中）——两处口径必须一致。
        """
        text = to_simplified(text)
        imm_pats, soon_pats = _risk_patterns()
        return _hits(imm_pats, text) + _hits(soon_pats, text)

    def risk_verdict(self):
        """分级判定：返回 (等级, 依据说明)。

        等级取 None / 建议尽快就医 / 立即急诊。这是"后端说了算"的那部分——
        模型的紧急度只作参考，规则命中的等级**只升不降**。

        注意：判定前先做繁简归一，否则繁体「胸口悶」匹配不上简体「胸闷」。
        """
        # 不允许插字正则跨两轮输入拼成一个症状；换行不会被 . 匹配。
        text = to_simplified("\n".join(self.user_texts))
        imm_pats, soon_pats = _risk_patterns()
        imm = _hits(imm_pats, text)
        soon = _hits(soon_pats, text)

        if imm:
            return normalize.URGENCY_EMERGENCY, "命中急诊级高危词：" + "、".join(imm)

        if trauma.has_trauma(text):
            danger = trauma.danger_signals(text)
            if danger:
                return normalize.URGENCY_EMERGENCY, "外伤危险信号：" + "、".join(danger)

        # 同样的否定规则要作用在「发热」上：「冇發燒」不能配上「三天」就判尽快就医
        fever = False
        for k in config.FEVER_WORDS:
            for m in re.finditer(re.escape(k), text):
                pre = text[max(0, m.start() - _NEG_WINDOW):m.start()]
                if not any(c in _NEG_CHARS for c in pre):
                    fever = True
                    break
            if fever:
                break
        long_dur = any(k in text for k in config.DURATION_LONG)
        if fever and long_dur:
            return normalize.URGENCY_SOON, "发热且持续 3 天以上"
        if soon:
            return normalize.URGENCY_SOON, "命中需尽快就医的症状：" + "、".join(soon)
        if trauma.has_trauma(text):
            return normalize.URGENCY_SOON, "外伤需要尽快线下评估"
        return None, ""

    def all_risk_flags(self):
        flags = set(self.risk_flags)
        return sorted(flags)

    def _fallback_summary(self, max_len=70):
        """模型给的摘要不能用时，直接用用户自己的原话拼一个。

        为什么不写「整理失败，请重试」：用户看到的应该是有用的信息。
        用户原话本来就是最忠实的摘要，截断即可。

        但要先洗掉寒暄和反问：「你好我运动完之后头晕恶心想吐怎么办」这种原话
        直接当摘要，读起来像聊天记录而不是病情摘要（实测截图里就长这样）。
        """
        if self._semantic_active:
            return self.clinical_ledger.summary() or SUMMARY_INSUFFICIENT
        parts, symptom_parts = [], []
        for x in self.user_texts:
            seg = _GREET_PREFIX.sub("", str(x or "").strip())
            seg = _TAIL_Q.sub("", _QUESTION_TAIL.sub("", seg)).strip()
            seg = re.sub(r"\s+", "", seg)
            # Keep the fallback summary aligned with the risk scanner's
            # normalized wording while remaining grounded in the user text.
            seg = seg.replace("胸口悶", "胸闷").replace("胸口闷", "胸闷")
            if not seg:
                continue
            # ★ 2026-11-08：偏好句不是病情——实测原来会把「可以不去中医不我想找西医」
            # 拼进病情摘要，患者的**提问**被当成症状写进了病历。偏好句两种口径下都剔掉。
            if any(rx.search(seg) for rx, kind in _SUMMARY_BAN_RE if kind == "preference"):
                continue
            # 问句要分两种用法：
            #   · 「请问正畸费用大概多少呢」→ 交给 _topic_summary 改写成「患者咨询…费用」，
            #     不能在这里就扔掉（扔掉会得到「请补充主要症状与持续时间」，把问价丢了）。
            #   · 「可以不去中医吗」→ 落在下面的「纯症状段」口径里，不进摘要。
            parts.append(seg)
            is_q = any(rx.search(seg) for rx, kind in _SUMMARY_BAN_RE if kind == "question")
            if not is_q and len(seg) > 2:
                symptom_parts.append(seg)
        t = "；".join(parts).strip("，,、；;：:")
        if not t:
            return "（请补充主要症状与持续时间）"
        # 用户只是来问价、没有描述症状时，原话本身是问句（「想上深圳睇下補牙要幾錢」），
        # 直接当「病情摘要」读起来不像病历。改写成一句陈述，并如实说明没有症状描述。
        # 只在「没有命中任何症状词 + 确实在问钱」时改写，宁可不改也不乱改。
        topic = self._topic_summary(t)
        if topic:
            return topic
        # 用「纯症状段」那版：问句与 2 字以内的碎片（「19」「好」）都不进病历。
        t = "；".join(symptom_parts).strip("，,、；;：:")
        if not t:
            return "（请补充主要症状与持续时间）"
        if len(t) > max_len:
            t = t[:max_len].rstrip("，、；,;") + "…"
        return t

    def _retain_summary_facts(self, summary, current_text=''):
        """Cleaning may remove short answers or a change the model omitted.

        Restore only asserted patient text and explicitly supplied short slots,
        after the model and source checks have finished.
        """
        if self._semantic_active:
            return self.clinical_ledger.summary() or SUMMARY_INSUFFICIENT
        from . import followup
        retained = str(summary or '')
        additions = []
        if self._after_kind == 'supplement':
            actual = followup.extract_patient_update(self, current_text)
            if actual and re.sub(r'\s+', '', actual) not in re.sub(r'\s+', '', retained):
                additions.append(actual)
        for raw in self.user_texts:
            text = to_simplified(str(raw)).strip()
            actual = followup.extract_patient_update(self, text)
            terms = [w for w in set(SLOT_KEYWORDS['症状']) | set(intent_guard.SYMPTOM_WORDS)
                     if len(w) >= 2 and w in actual and w not in retained]
            if actual and terms:
                additions.append(actual)
            match = re.fullmatch(r'\s*((?:半|一|两|二|三|四|五|六|七|八|九|十|[0-9]+)\s*(?:个)?(?:小时|钟头|天|日|星期|礼拜|周|个月|月|年|分钟))\s*(?:了|左右)?\s*', text)
            if match and _norm_nums(match.group(1)) not in _norm_nums(to_simplified(retained)):
                additions.append(match.group(1))
        stated_ages = [m.group(1) for raw in self.user_texts for m in self._AGE_PAT.finditer(to_simplified(str(raw)))]
        known_age = self.age_value if self.age_value is not None else stated_ages[-1] if stated_ages else None
        if known_age is not None:
            age = str(known_age) + '岁'
            if _norm_nums(age) not in _norm_nums(to_simplified(retained)):
                additions.append(age)
        for fact in dict.fromkeys(additions):
            if fact not in retained:
                retained = retained.rstrip('；;，, ') + '；' + fact
        return retained

    _MONEY_ASK = re.compile(r"(?:幾錢|几钱|幾多錢|几多钱|多少錢|多少钱|乜嘢價|什麼價|什么价"
                            r"|價錢|价钱|價格|价格|收費|收费|費用|费用|幾多|几多|多少)")
    _ASK_FILLER = re.compile(r"(?:想問下|想问下|想問|想问|請問|请问|問下|问下|睇下|看一下|看看"
                             r"|麻煩|麻烦|幫我|帮我|唔該|一下|大概|大約|大约|然后|然後"
                             r"|想|要|問|问|呢|呀|嘛|啊|吧|的|了)")
    _LEAD_ME = re.compile(r"^\s*(?:我|本人|我想|我要)+")

    def _topic_summary(self, text):
        """把「问价」原话改写成一句中文陈述；不满足条件返回空串（交回原逻辑）。"""
        _, got = self.info_score()
        if got.get("症状"):
            return ""
        if not self._MONEY_ASK.search(text):
            return ""
        if len(text) > 40:
            return ""
        topic = to_simplified(text)
        topic = self._MONEY_ASK.sub("", self._ASK_FILLER.sub("", topic))
        topic = self._LEAD_ME.sub("", topic)
        topic = re.sub(r"[？?。！!，,、；;：:\s]", "", topic)
        if len(topic) < 2:
            return "患者咨询相关费用，未描述具体不适"
        return "患者咨询%s相关费用，未描述具体不适" % topic

    # 追问得到的「时长/年龄」要补进摘要：实测模型只顾描述症状，
    # 用户答了「半小时 19」，摘要里却一个字都没提。
    _TIME_PAT = re.compile(r"(?:半|一|两|二|三|四|五|六|七|八|九|十|[0-9]+)\s*"
                           r"(?:个)?(?:小时|钟头|钟|天|日|星期|礼拜|周|个月|月|年|分钟)"
                           r"|(?:尋晚|寻晚|昨晚|今朝|昨天|今天|頭先|头先|刚才|琴日)")
    _AGE_PAT = re.compile(r"([0-9]{1,3}|[一二三四五六七八九十]{1,3})\s*(?:岁|歲)")
    _BARE_NUM = re.compile(r"^\s*([0-9]{1,3})\s*$")

    def _enrich_summary(self, summary):
        """把追问拿到的时长/年龄补到摘要末尾（摘要里已经提到的不重复补）。"""
        if self._semantic_active:
            return self.clinical_ledger.summary() or SUMMARY_INSUFFICIENT
        if not summary or summary.startswith("（"):
            return summary
        # 模型爱给一个我们自己没定义的字段「严重程度」（实测：「…；严重程度为'轻度'；…」），
        # 那是它自己编的，五个字段里没有这一项，直接剪掉；顺带清掉混进来的 ASCII 引号。
        summary = _INVENTED_SEVERITY.sub("", summary).replace("'", "").strip("；;，, ")
        # 再剪掉「可能与…有关」这类猜测病名的句子（只剪整句，剪空了就保留原文）
        kept = [seg for seg in re.split(r"(?<=[。；;])", summary)
                if seg and not _SUMMARY_SPECULATION.search(seg)]
        cleaned = "".join(kept).strip("；;，, ")
        if len(cleaned) >= 6:
            summary = cleaned
        # 摘掉「你好！」这类寒暄，再判是不是医嘱口吻 / 太长；是就整段作废，回退成用户原话
        # （摘要只复述患者说了什么，不给建议——给了就是替医生说话）。
        summary = _SUMMARY_GREETING.sub("", str(summary or "")).strip()
        if (_SUMMARY_ADVICE.search(summary) or _SUMMARY_TEMPLATE.search(summary)
                or len(summary) > _SUMMARY_MAX_CHARS):
            summary = self._fallback_summary()
        summary = _SUMMARY_GREETING.sub("", str(summary or "")).strip()
        extras = []
        # 摘要里的繁简要和用户原话统一后再比，否则「三個鐘」与「三个钟」会被判成没出现过、
        # 重复补一遍（实测摘要出现「三個鐘；持续三个钟」这种啰嗦）。
        # ★ 还要把中文数字换成阿拉伯数字再比：「持续头痛3天」与「三天」在字面上毫无共同点，
        #   不做这步就会出现「持续头痛3天；三天，28岁」这种同义重复（2026-10-31 实测）。
        s_flat = _norm_nums(to_simplified(summary))
        for seg in self.user_texts:
            # 先繁简归一：粤语/繁体用户写「兩個禮拜」，正则里是简体「两个」
            for m in self._TIME_PAT.finditer(to_simplified(str(seg))):
                tok = m.group(0).replace(" ", "")
                tok_s = _norm_nums(to_simplified(tok))
                if tok_s in s_flat or ("持续" + tok_s) in s_flat:
                    continue
                # 「尋晚」这种是时间点不是时长，不加「持续」二字
                if any(k in tok for k in ("晚", "朝", "天", "头先", "頭先", "刚才")):
                    extras.append(tok)
                else:
                    extras.append("持续" + tok)
        # 年龄：只在我们确实问过年龄、或用户明说「X岁」时才认，
        # 否则会把剂量、体温之类的纯数字误当成年龄。
        asked_age = any("年龄" in str(h.get("content", ""))
                        for h in self.history if h.get("role") == "assistant")
        if "岁" not in summary and "歲" not in summary:
            age = None
            for seg in self.user_texts:
                m = self._AGE_PAT.search(seg)
                if m:
                    age = m.group(1) + "岁"
                    break
            if not age and asked_age:
                # 「半小时 19」这种一句里塞了两个答案，要按空格拆词再试
                for seg in self.user_texts:
                    for tok in str(seg).split():
                        m = self._BARE_NUM.match(tok)
                        if m and 1 <= int(m.group(1)) <= 120:
                            age = m.group(1) + "岁"
                            break
                    if age:
                        break
            if age:
                # 用户一句里就把年龄带上了（「很多年了 20」→ 摘要已含「很多年了20」），
                # 再补一次「；20岁」会变成「很多年了20；20岁」这种重复，跳过。
                if age.rstrip("岁歲") not in summary:
                    extras.append(age)
        uniq = []
        for e in extras:
            if e not in uniq:
                uniq.append(e)
        if not uniq:
            return summary
        return summary.rstrip("。；;，, ") + "；" + "，".join(uniq)

    def _history_for_prompt(self, system_prompt, user_text):
        """按上下文预算裁剪历史，返回 (要发的历史, 已用token, 预算token, 丢掉的消息数)。

        为什么必须做：History 原来无上限地累积，聊到第 4~5 轮就会超过 4096，
        服务端要么直接 400，要么静默截断开头（连 system prompt 一起丢），
        表现是"越聊越傻"——这是任务「上下文设计」里最容易漏的一项。
        策略：**从最近的往前保留**，装不下就丢更早的；当前这句已单独作为 user 消息传，
        所以历史里只放它之前的内容。
        """
        budget = config.LLM_CONTEXT_TOKENS - config.LLM_RESERVED_OUTPUT_TOKENS - 64
        used = (prompt_builder.estimate_tokens(system_prompt or "")
                + prompt_builder.estimate_tokens(user_text or ""))
        if self._semantic_active:
            # Questions about hospital choice, prices and hypotheses remain in
            # conversation but cannot seed a diagnosis-generation prompt.
            facts = '\n'.join(self.clinical_ledger.texts())
            hist = [{"role": "user", "content": "已核实的患者自述：\n" + facts}] if facts else []
        else:
            hist = list(self.history[:-1])
        kept = []
        for msg in reversed(hist):
            t = prompt_builder.estimate_tokens(str(msg.get("content", ""))) + 4
            if used + t > budget:
                break
            kept.append({"role": msg.get("role", "user"),
                         "content": str(msg.get("content", ""))})
            used += t
        kept.reverse()
        return kept, used, budget, len(hist) - len(kept)

    def _minimal_summary(self):
        """模型两次都没给出可解析结构时的最后一道保底：用规则 + 知识库拼出五字段。

        为什么要有：现在的兜底是"把模型的原文丢给前端降级展示"，前端还是拿不到
        任何字段。而紧急度（规则）、科室（知识库）、摘要（病人原话）后端全都有，
        完全能拼出一份虽然朴素但可用的表——**这才是"结构化率 100%"的真正保障**。
        """
        level, why = self.risk_verdict()
        if level == normalize.URGENCY_EMERGENCY:
            risk = "【高危信号】%s，建议立即急诊或拨打 120。" % why
            urg = normalize.URGENCY_EMERGENCY
        elif level == normalize.URGENCY_SOON:
            risk = "【请注意】%s，建议尽快就医（1~3 天内）。" % why
            urg = normalize.URGENCY_SOON
        else:
            risk = normalize.NO_RISK
            urg = normalize.URGENCY_ROUTINE
        raw = {
            "病情摘要": self._fallback_summary(),
            "风险提示": risk,
            "建议科室": list(self.kb_depts),
            "就诊紧急度": urg,
            "就诊提示": [],
        }
        clean, prov = normalize.normalize_triage(
            raw, kb_depts=self.kb_depts, context=" ".join(self.user_texts),
            risk_level=self.risk_verdict()[0])
        clean["病情摘要"] = self._enrich_summary(clean["病情摘要"])
        # 与主路径同一把尺子：摘要里出现模板句 / 结论句 / 就诊准备项一律剔掉
        _cleaned, _ = clean_summary_text(clean["病情摘要"])
        clean["病情摘要"] = _cleaned or SUMMARY_INSUFFICIENT
        if not _cleaned:
            prov["病情摘要"] = "insufficient"
        clean["病情摘要"], prov["病情摘要"] = normalize.ground_summary(
            clean["病情摘要"], self.user_texts, self._fallback_summary(), source="fallback")
        clean['病情摘要'] = self._retain_summary_facts(clean['病情摘要'], self.user_texts[-1] if self.user_texts else '')
        clean = self._augment_dept_reason(clean)
        return clean, prov

    def _price_hint(self):
        """用户问钱时给一句"去哪儿拿"，避免前端答非所问。

        实测：用户第 5 轮说「想上深圳睇下要幾錢」，小结里对"要几钱"只字未提，
        用户会觉得系统没听懂。价格不能由模型说，但必须告诉用户去哪儿拿。
        """
        text = to_simplified(" ".join(self.user_texts))
        if not _PRICE_ASK.search(text):
            return ""
        return ("\n\n（费用是按医院的收费明细一项一项算的，要等项目定下来才说得准。"
                "把要做的事说细一点更准，比如「拔一颗智齿」「查一下胸闷」。）")

    def _price_lead(self):
        """追问阶段先正面回应「多少钱」这件事，再问缺的信息。

        用户 2026-11-08 反馈：「患者明显提到了症状，就应该先收集更多信息以便进一步诊断，
        最后才能得出价格」。所以「鼻塞、喉咙痛，看病要花多少钱」这类话不该被丢进价格接口，
        而应该在问诊里回一句**针对钱**的话，再接追问——而不是只问「持续多久了」。
        """
        text = to_simplified(self.user_texts[-1] if self.user_texts else "")
        if not _PRICE_ASK.search(text):
            return ""
        return ("你问到了费用。费用要等项目定下来才能按收费明细一项项算，现在给不出准数；"
                "先把情况问清楚，我才好判断大概要查哪几项、往哪个方向花钱。")

    def _force_risk(self, data):
        """后处理：按「规则优先、模型封顶」定紧急度，并把依据写进风险提示。

        ★ 实测推导出这个优先级（out/ab-baseline.md、out/ab-D-errors.txt）：

        1. **规则命中一级** → 立即急诊（规则最权威，模型想降也降不下来）。
           依据：模型自己判紧急度只有 3/10 正确，咳血、孕期腹痛出血都被判成常规或尽快。

        2. **规则命中二级** → 尽快就医，**采纳规则等级、不用模型的**。
           依据：儿童发热三天，规则给「尽快」（对的），模型却给「立即急诊」，
           若取"更严重的那一个"就会被模型带偏。

        3. **规则没命中** → 用模型等级，但**封顶在「尽快就医」**。
           依据：慢病复诊开药、成人反复肚痛，模型一律推「立即急诊」——
           这是过度保守。规则空说明没有任何高危词，最坏也应止于「尽快就医」（仍会就医），
           不必打断用户去看急诊。**这一步有风险，所以只降一级、绝不降到「常规」。**

        真正的兜底原则：宁可让用户白跑一趟门诊，也不能让他漏掉急诊。
        """
        rule_level, why = self.risk_verdict()
        model_level = normalize.normalize_urgency(data.get("就诊紧急度"))

        if rule_level == normalize.URGENCY_EMERGENCY:
            final, decided_by = rule_level, "rule"
        elif rule_level == normalize.URGENCY_SOON:
            final, decided_by = rule_level, "rule"
        elif model_level == normalize.URGENCY_EMERGENCY:
            # 模型说急诊但规则空 → 降一级到「尽快」，不降到常规
            final, decided_by = normalize.URGENCY_SOON, "model_capped"
            why = "模型判断为急诊，但未命中高危信号清单，按『尽快就医』处理"
            # 上面 why 是给日志/排查看的。直接展示给患者会露出内部机制（「未命中高危信号清单」
            # 是工程词），而且牙科问价这类无害问题也弹出来会把人吓着 —— 所以对用户换一种说法，
            # 但保留「仍要去就医 + 什么情况必须立刻急诊」这两个关键信息。
            why_user = "这类情况是否需要紧急处理，单凭目前描述还判断不了，请先按『尽快就医（1~3 天内）』安排"
        elif model_level:
            final, decided_by = model_level, "model"
        else:
            final, decided_by = normalize.URGENCY_ROUTINE, "default"

        data["就诊紧急度"] = final

        old = str(data.get("风险提示") or "").strip()
        if decided_by == "rule":
            core = ("【高危信号】" if final == normalize.URGENCY_EMERGENCY else "【请注意】")
            tail = ("建议立即急诊或拨打 120。" if final == normalize.URGENCY_EMERGENCY
                    else "建议尽快就医（1~3 天内）。")
            prefix = core + why + "，" + tail
            neg = any(s in old for s in ("未发现", "没有明显", "无明显", "无高危", "未见明显"))
            data["风险提示"] = prefix + (("　" + old) if old and not neg else "")
        elif decided_by == "model_capped":
            neg = any(s in old for s in ("未发现", "没有明显", "无明显", "无高危", "未见明显"))
            data["风险提示"] = ("【请注意】" + why_user + "；如出现胸痛、气促、意识改变、"
                                "大汗不止等，请立即急诊或拨打 120。") \
                + (("　" + old) if old and not neg else "")
        elif not old:
            data["风险提示"] = normalize.NO_RISK
        return data

    # ---------- 槽位判断 ----------
    def _ask_line(self):
        """按还缺哪些信息，自己生成一句追问（模型不肯提问时兜底用）。

        为什么不直接放模型的建议：追问阶段的产品目的是**问清情况**，
        实测模型经常不提问、直接给一大段健康建议（「建议您尽快就医并注意休息」），
        用户既没被问到关键信息，下一轮也照样出不了高质量小结。
        """
        _, got = self.info_score()
        if not got.get("症状"):
            # 同一个问题逐字重复会让人觉得"没在听我说话"（实测连说三句含糊主诉，
            # 回复一模一样）。问到第二次就换成更好回答的问法，并给出可选的说明方式。
            n = getattr(self, "_ask_sym_count", 0)
            self._ask_sym_count = n + 1
            if n == 0:
                self._mark_asked("症状")
                return "请问主要是哪里不舒服？"
            if n == 1:
                self._mark_asked("症状")
                return ("没关系，换个说法也行：是身体哪个部位难受？"
                        "或者直接说是什么感觉（比如疼、闷、没力气、睡不好、肚子不舒服）。")
            # ★ 2026-11-08（第三次修同一族毛病）：
            # 根因：原来的第 3 档之后**没有任何出口**，用户不答就永远回同一句
            # 「我先按现在已经说的整理也行，请再补一句：具体是哪里不舒服、大概多久了」。
            # 判断标准（必须写进每个追问分支）：用户不答这句，它会重复几次？
            # 所以第 3 档改成「先念回原话 + 给具体的部位选项 + 顺带问时长」，
            # 第 4 档起不再问部位，只问时长 / 年龄。
            said = self._said_verbatim()
            rest = []
            if not got.get("时间"):
                rest.append("大概多久了")
            if not got.get("年龄"):
                rest.append("今年多大年龄")
            if n >= 3:
                # 第 4 次还认不出症状：先按用户原话记着，只问还缺的时长 / 年龄。
                # 但**不能**把「症状」记成已收到——2026-11-07 定的硬规则是
                # 「一句话都没说到症状就不出结论」，这里放宽会直接把那条规则架空
                # （实测 check_guard_unrelated 的「5 轮无症状必须收口」用例当场变红）。
                # 宁可问不到，也不能凭空出结论。
                self._mark_asked(*[s for s, ok in (("时间", got.get("时间")),
                                                   ("年龄", got.get("年龄"))) if not ok])
                if said and rest:
                    return ("我暂时没能把你说的对上具体症状，先按你的原话「%s」记着。"
                            "还差：%s。" % (said, "、".join(rest)))
                if said:
                    return "我暂时没能把你说的对上具体症状，先按你的原话「%s」记着。" % said
                if rest:
                    return "请再补一句：%s。" % "、".join(rest)
                return "请再说一句具体是哪里不舒服。"
            self._mark_asked(*[s for s, ok in (("时间", got.get("时间")),
                                               ("年龄", got.get("年龄"))) if not ok])
            ask_sym = "我想知道的是哪个部位、什么感觉（比如头、肚子、胸口，或者疼、闷、没力气）"
            if said:
                line = "你说的「%s」我记下了。%s。" % (said, ask_sym)
            else:
                line = ask_sym + "。"
            if rest:
                line += "另外，%s。" % "、".join(rest)
            return line
        questions = []
        if not got.get("时间"):
            questions.append("这个情况持续多久了")
        if not got.get("年龄"):
            questions.append("今年多大年龄")
        if not questions:
            questions.append("有没有发烧、呕吐或者别的伴随症状")
        # 2026-11-08：只剩「年龄」一项时会连着问好几轮，**不能逐字重复**——
        # 实测第 2/3/4 轮都是同一句「请问今年多大年龄？这个会影响到判断。」，
        # 看起来像没在听人说话（与「含糊主诉」那一族的毛病同源）。
        # 所以同样做三档递进：先直问 → 给范围选项 → 给替代路径。
        if questions == ["今年多大年龄"]:
            n = getattr(self, "_ask_age_count", 0)
            self._ask_age_count = n + 1
            self._mark_asked("年龄")
            if n == 0:
                return "请问今年多大年龄？这个会影响到判断。"
            if n == 1:
                return ("年龄这一项还是想知道：小朋友、30 岁上下、60 岁以上，"
                        "说个大概范围也行。")
            return ("不方便说具体岁数的话，说个范围也可以（比如「40 多岁」）；"
                    "或者直接到医院的导诊台，护士按您的情况告诉您该挂哪个科。")
        self._mark_asked(*[s for s, q in (("时间", "这个情况持续多久了"),
                                          ("年龄", "今年多大年龄")) if q in questions])
        return "请问" + "，另外".join(questions) + "？"

    def _mark_asked(self, *slots):
        """记下这一轮问了哪些槽位——下一轮用它来判断「短答回答的是哪一问」。"""
        self.last_asked_slots = [s for s in slots if s]

    def _said_verbatim(self, n=18):
        """把用户最近一条有实质内容的原话抽出来念回去（去标点、去开头代词）。"""
        for x in reversed(self.user_texts):
            t = re.sub(r"[\s，。、！？；：（）()【】\"'’‘“”·—…]+", "", str(x or ""))
            t = re.sub(r"^(?:我|本人|那个|就是|其实|反正)+", "", t)
            if len(t) >= 2:
                return t[:n]
        return ""

    def _absorb_short_answer(self, user_text):
        """把「上一轮问了年龄，这一轮答了个纯数字」直接认成年龄。

        用户实测（2026-11-08）：系统问「请问今年多大年龄？」，用户答「19」，
        系统回「还差「今年多大年龄」」——**这一句是整段对话里最伤人的**。
        根因是年龄词表只认「岁 / 歲 / 老人 / 小朋友」这些字，一个纯数字不算。
        而小程序输入框的提示语就写着「说说哪里个舒服、多久了、今年多大」，
        用户照提示答一个数字，是最自然的说法。

        刻意只处理「上一轮**只问了年龄**」这一种情形（`asked == ["年龄"]`）：
        要是同时问了时长和年龄，一个裸数字分不清是哪个，宁可继续问。
        也刻意不写进全局词表——否则用户随口说的任何一个数字都会被当年龄。
        """
        from . import referral
        stated_age = referral.patient_age(user_text)
        if stated_age is not None:
            self.age_value = stated_age
            self.extra_slots.add("年龄")
            return
        if not self.last_asked_slots or self.last_asked_slots != ["年龄"]:
            return
        core = re.sub(r"[\s，。、！？；：（）()【】\"'’‘“”]+", "", str(user_text or ""))
        core = re.sub(r"^(?:我|本人|今年|现在)+", "", core)
        m = re.fullmatch(r"(\d{1,3})\s*(?:周岁|岁|歲|year|岁半)?", core)
        if not m:
            return
        n = int(m.group(1))
        if not (0 < n <= 120):
            return
        self.extra_slots.add("年龄")
        self.age_value = n
        self._absorbed_age = True

    def info_score(self):
        # 必须做繁简归一：粤语/繁体用户写「胸口悶」，词表里是「闷」，
        # 不做归一就识别不出症状槽位（与 scan_risk 踩过的是同一个坑）。
        if self._semantic_active:
            got = self.clinical_ledger.slots()
            return sum(1 for value in got.values() if value), got
        joined = to_simplified(" ".join(self.user_texts))
        got = {}
        for slot, kws in SLOT_KEYWORDS.items():
            if slot == "症状":
                continue
            got[slot] = any(k in joined for k in kws)
        got["症状"] = self._symptom_from_hand(joined)
        # 第二来源：成员3 的症状桥关键词（整词命中）。见 catalog.symptom_keyword_hit。
        if not got["症状"]:
            got["症状"] = self._symptom_from_kb(joined)
        # 第三来源：短答补槽（上一轮问年龄、这一轮答了个数字）。
        for slot in self.extra_slots:
            got[slot] = True
        return sum(1 for v in got.values() if v), got

    def _symptom_from_hand(self, text):
        """手工感觉词表命中，并排掉「单字撞进项目名」这一类误报。

        单字词（酸 / 热 / 麻 / 胀 …）误报率最高：「玻尿酸」的酸、「热玛吉」的热
        都不是症状。但也不能一刀切掉单字——「补牙后有点晕」「洗牙后牙龈疼」里
        那个字就是症状。所以判据是**这个字是不是落在句子里出现的服务词内部**。
        服务词表见 SERVICE_WORDS。
        """
        if trauma.has_trauma(text):
            return True
        for k in SLOT_KEYWORDS["症状"]:
            if k not in text:
                continue
            if len(k) >= 2:
                return True
            if not any((k in s) and (s in text) for s in SERVICE_WORDS):
                return True
        return False

    def _symptom_from_kb(self, text):
        """症状槽位是否被症状桥命中（减掉项目 / 服务类关键词）。

        减法规则要**同时看命中的关键词和句子里真实出现的服务词**：
          「拔智齿」→ 命中 拔智齿（本身是服务）+ 智齿（被 拔智齿 包含）→ 两条都减掉
          「我长智齿了」→ 句子里没有「拔智齿」，智齿保留 → 算说到症状
        """
        try:
            hits = catalog.get().symptom_keyword_hit(text)
        except Exception:
            return False
        for h in hits:
            if h in SERVICE_WORDS:
                continue
            if any((h in s) and (s in text) for s in SERVICE_WORDS):
                continue
            return True
        return False

    def missing_slots(self):
        """还缺哪几类关键信息（顺序固定：症状 → 时长 → 年龄）。"""
        _, got = self.info_score()
        return [s for s in SUMMARY_SLOTS if not got.get(s)]

    def should_summarize(self):
        rounds = len(self.user_texts)
        missing = self.missing_slots()
        # ★ 2026-11-08：三样齐了才出结论。见 SUMMARY_SLOTS 上方注释（用户点名的 E3）。
        if not missing:
            return True, "症状、时长、年龄三类关键信息都已说清"
        # 问够轮次还是凑不齐 → 不出结论（能不能收口由 needs_closing 判，这里只如实说明）。
        if rounds >= MAX_ROUNDS_BEFORE_FORCE:
            return False, "已问 %d 轮仍缺「%s」，不硬出结论" % (
                rounds, "、".join(_SLOT_LABEL[s] for s in missing))
        return False, "信息不足，继续追问（还缺 %s）" % "、".join(
            _SLOT_LABEL[s] for s in missing)

    def needs_closing(self):
        """问够了还是凑不齐关键信息 → 收口（框架 L5），不再追问也不再出小结。

        2026-11-07 的版本只拦「一句症状都没说到」；2026-11-08 扩成「任何关键信息不齐」——
        用户实测 E3：只说了症状和时长就弹出了科室与紧急度，而这几项判断恰恰要靠年龄。
        **信息不齐时的正确动作是说清缺什么，不是替患者把结论补上。**
        """
        return (len(self.user_texts) >= MAX_ROUNDS_BEFORE_FORCE
                and bool(self.missing_slots()))

    def _closing_line(self):
        """L5 收口话术：说清问不出来、给替代路径，绝不硬给一份结论。

        用户实测：没有症状也要出小结，等于替医生下判断。宁可承认判断不了。
        分两种：一句症状都没有 / 有症状但缺时长或年龄。
        """
        missing = self.missing_slots()
        self._closing_count = getattr(self, "_closing_count", 0) + 1
        n = self._closing_count
        if "症状" in missing:
            return """【先说明一下，这样我没法判断】
按目前这几轮说的，我这边还是没听出具体是哪里不舒服，所以给不了科室建议，
也不能写一份初诊结论——硬写出来的结论是不负责任的。

两个办法，选一个就行：
· 直接说一句最难受的地方，例如「头痛三天了，28 岁」「吃完饭胃胀一个多月，35 岁」
· 或者到医院的导诊台，护士看一眼就能告诉您该挂哪个科"""
        lack = "、".join(_SLOT_LABEL[s] for s in missing)
        if n % 3 == 0:
            return "这条补充已经收到。现在仍缺「%s」，因此先保留你已说的情况，不提前给初诊结论。补充缺项后会继续整理；不方便回答时可到医院导诊台咨询。" % lack
        if n % 3 == 1:
            return """【还缺关键信息，先不给结论】
这条我已经收到，现在缺的还是「%s」。它们会影响科室和紧急程度，缺着就不能替你猜结论。

补一句就行，例如「头痛三天了，28 岁」；也可以到医院导诊台，让护士按现场情况告诉你挂哪个科。""" % lack
        return """【信息还没凑齐，暂时不下结论】
你刚才说的我已经记下，现在差的仍是「%s」。补上后我才能按完整信息整理，不能用猜的。

可以直接补「哪里不舒服、多久了、今年多大」里缺的那一项；不方便说就到医院导诊台当场询问。""" % lack

    def _summary_symptom_words(self):
        """返回会话里已出现的症状词，供小结后的具体问题作依据。"""
        text = to_simplified(" ".join(self.user_texts))
        words = []
        for word in SLOT_KEYWORDS["症状"]:
            if word in text and word not in words:
                words.append(word)
        # 词表以单字感觉词为主时，优先保留用户原话中的完整短症状（如「头晕」）。
        for original in self.user_texts:
            raw = str(original or "").strip()
            if raw and any(w in to_simplified(raw) for w in words):
                phrase = re.sub(r"^[我您他她它们]+", "", raw).strip()
                if phrase and phrase not in words:
                    words.insert(0, phrase[:12])
                    break
        words = [w for w in words if not any(w != other and w in other for other in words)]
        return words[:3]

    def _after_summary_direct(self, user_text):
        """资料尚未补齐时先回答具体问题，不把疑问整句当成患者事实。"""
        t = to_simplified(str(user_text or "")).lower()
        price_words = ("多少钱", "费用", "收费", "价格", "带多少钱", "花多少钱", "要多少钱")
        procedure_words = ("会做哪些项目", "做哪些项目", "哪些检查", "做什么检查", "会不会做ct", "会做ct")
        dept_words = ("挂哪个科", "挂什么科", "哪个科室", "什么科室", "看哪个科")
        flow_words = ("先去哪", "先去哪里", "怎么挂号", "如何挂号", "先挂号", "先检查")
        kind = ("price" if any(w in t for w in price_words) else
                "procedure" if any(w in t for w in procedure_words) else
                "department" if any(w in t for w in dept_words) else
                "flow" if any(w in t for w in flow_words) else "")
        if not kind:
            return None
        # 咨询问题仅进入对话历史，不参与症状与年龄槽位。
        self.history.append({"role": "user", "content": user_text})
        symptoms = self._summary_symptom_words()
        symptom = "、".join(symptoms) or "你前面说过的不舒服"
        if kind == "price":
            from .price import GENERIC_PRICE_REPLY
            reply = "你前面提到%s；这次先要交的通常是挂号/诊查等实际项目费用，费用按项目计价，不能凭病名报一个总数。\n\n%s" % (symptom, GENERIC_PRICE_REPLY)
            strategy = "after_summary_price"
        elif kind == "procedure":
            exam_note = "是否做 CT 也要结合面诊决定。" if "ct" in t else ""
            reply = "你前面提到%s；通常先由医生问诊，再根据发作经过、伴随表现和查体结果决定是否需要检查。%s目前不能仅凭这段对话列出必做项目。" % (symptom, exam_note)
            strategy = "after_summary_procedure"
        elif kind == "department":
            routed = self._dept_consult(user_text)
            if routed:
                reply = "你前面提到%s。\n%s" % (symptom, routed["reply"])
            else:
                reply = "你前面提到%s；挂号科室要结合症状和面诊判断，先到导诊台说明情况即可确认。" % symptom
            strategy = "after_summary_department"
        else:
            reply = "你前面提到%s；就诊先到挂号窗口或医院公众号挂号，再按医生开出的项目缴费和检查。" % symptom
            strategy = "after_summary_flow"
        self.history.append({"role": "assistant", "content": reply})
        return {"phase": "ask", "reply": reply, "json": self.summary, "json_ok": True,
                "low_confidence": False, "strategy": strategy, "elapsed_sec": 0.0,
                "attempts": 0, "history_used_tokens": 0,
                "history_budget_tokens": config.LLM_CONTEXT_TOKENS - config.LLM_RESERVED_OUTPUT_TOKENS - 64,
                "history_dropped_msgs": 0, "risk_flags": self.all_risk_flags(),
                "risk_rule": self.risk_verdict()[1], "reason": "小结后具体问题走规则直答"}

    # ---------- 小结之后：这一轮属于哪一类 ----------
    def dept_preference(self, text):
        """识别「想看哪个体系」的偏好。返回 (pref, 命中的原话片段)，pref ∈ west/tcm/""。

        这是「什么时候该充分读上下文」最典型的一处：患者对结论提意见时，
        必须读上一份小结 + 这一轮的偏好词；而判断科室时又**不能**让历史症状
        再决定排序（否则「溃疡」在症状桥里的最高权重永远压过新说的「西医」）。
        """
        t = to_simplified(str(text or ""))
        if not t:
            return "", ""
        m = _DEPT_REJECT_TCM_RE.search(t)
        if m:
            return "west", m.group(0)
        mw, mt = _DEPT_WEST_RE.search(t), _DEPT_TCM_RE.search(t)
        if mw and not mt:
            return "west", mw.group(0)
        if mt:
            return "tcm", mt.group(0)
        return "", ""

    def _apply_dept_preference(self, rows, pref):
        """按偏好改写科室候选。返回 (新 rows, 变更说明列表)。

        west → 中医侧科室换成西医侧对口科室（catalog.DEPT_WESTERN_SIBLING）
        tcm  → 反向
        没有对应科室时**保持原样**，由「没变化就不重出」兜住——
        **不硬编一个科**，那是替患者做医学判断。
        """
        if not pref or not rows:
            return rows, []
        try:
            c = catalog.get()
        except Exception:
            return rows, []
        by = {d["科室名称"]: d for d in c.departments}
        seen, out, changed = set(), [], []
        for r in rows:
            name = r.get("科室名称") or r.get("科室") or ""
            sib = c.western_sibling(name) if pref == "west" else c.tcm_sibling(name)
            d = by.get(sib) if sib else None
            if d is not None:
                if sib not in seen:
                    seen.add(sib)
                    out.append(d)
                changed.append((name, sib))
            elif name and name not in seen:
                seen.add(name)
                out.append(r)
        return (out or rows), changed

    def _classify_after_summary(self, user_text):
        """小结已出之后，这一轮是「修正 / 补充 / 复述」。0 秒、纯规则。"""
        if self._semantic_active:
            if self._semantic_current_facts or self._semantic_fact_change:
                return {"kind": "supplement", "what": "你补充或更正了患者信息"}
            return {"kind": "repeat", "what": ""}
        t = to_simplified(str(user_text or ""))
        pref, _word = self.dept_preference(t)
        if pref:
            return {"kind": "revise",
                    "what": "你想看%s" % ("西医" if pref == "west" else "中医"),
                    "pref": pref}
        prev = to_simplified(" ".join(self.user_texts[:-1]))
        now = [k for k in SLOT_KEYWORDS["症状"] if k in t]
        new = [k for k in now if k not in prev]
        if new:
            return {"kind": "supplement",
                    "what": "你补充了「%s」" % "、".join(sorted(new, key=len, reverse=True)[:2])}
        # 同一症状的持续、加重、缓解同样是临床变化，不能只靠“新关键词”判补充。
        if re.search(r"加重|越来越|比.{0,8}更|还(?:是|很|在)|突然|又开始|好转|缓解|我好了|已经好了|想起来|补充", t):
            return {"kind": "supplement", "what": "你补充了症状的变化"}
        # 「我又不舒服了」尚未说明具体变化，不据此猜测新的科室。
        # 若把它当作任意新段落，会掉进模型重算并重复上一张卡。
        if any(x in t for x in ("不舒服", "好了", "好啦", "没事了")):
            return {"kind": "repeat", "what": ""}
        core = re.sub(r"[\s，。、！？；：（）()【】\"'’‘“”]+", "", t)
        if len(core) >= 6 and core not in prev:
            return {"kind": "supplement", "what": "你补充了一段描述"}
        return {"kind": "repeat", "what": ""}

    def _summary_key(self, clean):
        """小结的「结论指纹」：科室集合 + 紧急度 + 摘要原文。

        只有这三样都没变，才算「小结没有变化」——摘要变了说明用户真的补了东西，
        那就该把新的那份给他看，不能为了少推一张卡把新信息吞掉。
        """
        if not clean:
            return None
        depts = tuple(str(x) for x in (clean.get("建议科室") or []) if str(x or "").strip())
        return (depts, str(clean.get("就诊紧急度") or ""), str(clean.get("病情摘要") or ""))

    def _resummary_note(self):
        """重出一份小结时，开头那句话：说清「按你说的改了什么 / 补了什么」。

        用户 2026-11-08 拍板：「小结之后用户提意见，出一份新的并说明改了什么」——
        让患者看得见自己的话被采纳了，也能追溯。
        """
        if not self._after_kind:
            return ""
        parts = []
        if self._after_note:
            parts.append(self._after_note)
        for old, new in (self._dept_changes or []):
            parts.append("建议科室从「%s」改成了「%s」" % (old, new))
        if not parts:
            return "按你这一轮说的，小结重新整理了一遍。"
        return "按你说的，小结重新整理了一遍：" + "；".join(parts) + "。"

    # ---------- 主流程 ----------
    def _augment_dept_reason(self, clean):
        """先校正科室名，再把命中科室的「主要职能」补进就诊提示。

        两件事都必须做：
        1. **科室名必须是本院目录里真实存在的**。实测 TC02 模型给了「妇产科」，
           本院 16 个科室里没有这个科（只有妇科 / 产科），直接显示出去等于推荐了
           一个不存在的科室。这里做包含匹配 + 知识库回退。
        2. 初诊 Prompt 的五个字段里没有「推荐理由」这个位置，7B 模型基本只会写
           「携带身份证件…」。而判定标准要求「理由与科室职能描述一致」，所以补一条
           **本院原文**（不是模型生成的）。
        """
        clean["病情摘要"] = normalize.display_text(clean.get("病情摘要"))
        clean["风险提示"] = normalize.display_text(clean.get("风险提示"), max_len=500)
        clean["就诊提示"], _ = normalize.normalize_list(clean.get("就诊提示"))
        if not clean["就诊提示"]:
            clean["就诊提示"] = normalize._default_tips([])
        context = to_simplified("\n".join(self.user_texts))
        # Re-apply the deterministic route here after model normalization.  It
        # prevents the old trauma safety branch from turning a known ordinary
        # injury into an unexplained empty department.
        try:
            from . import referral
            routed = referral.match(catalog.get(), context, age=self.age_value)
            if routed and not trauma.danger_signals(context):
                # Keep an established explicit medicine-system preference.
                for raw in reversed(self.user_texts):
                    pref, _ = self.dept_preference(raw)
                    if pref:
                        routed, _ = self._apply_dept_preference(routed, pref)
                        break
                clean["建议科室"] = [r["科室名称"] for r in routed[:3]]
                allowed = set(clean["建议科室"])
                clean["就诊提示"] = [t for t in clean["就诊提示"]
                    if not t.startswith("科室说明·") or any("科室说明·" + n + "：" in t for n in allowed)]
                for row in routed[:2]:
                    tip = "科室说明·%s：%s" % (row["科室名称"], row["职能"])
                    if tip not in clean["就诊提示"]:
                        clean["就诊提示"].append(tip)
                clean = referral.annotate(catalog.get(), clean)
                if not trauma.has_trauma(context):
                    return clean
        except Exception:
            pass
        if trauma.has_trauma(context):
            return normalize.apply_trauma(
                clean, to_simplified("\n".join(self.user_texts)), self.risk_verdict()[0])
        depts = [str(x or "").strip() for x in (clean.get("建议科室") or [])]
        depts = [x for x in depts if x]
        if not depts:
            return clean
        c = catalog.get()
        real = [d["科室名称"] for d in c.routing_departments]
        fixed = []
        for name in depts:
            if name in real:
                fixed.append(name)
                continue
            cand = [r for r in real if name in r or r in name]
            if cand:
                fixed.append(cand[0])
                continue
            # 对不上本院任何科室 → 用知识库检索结果顶上；仍没有就丢弃（不推荐不存在的科室）
            for kd in (self.kb_depts or []):
                if kd in real:
                    fixed.append(kd)
                    break
        seen, uniq = set(), []
        for x in fixed:
            if x not in seen:
                seen.add(x)
                uniq.append(x)
        if uniq != depts:
            clean["建议科室"] = uniq

        # ★ 2026-11-01：本地症状桥命中了科室时，以本地依据为准。
        # 实测「脸上长痘了 想去刷酸」那一轮模型给了「医疗美容、内科」——医疗美容是对的，
        # 内科是它自己加的安全牌。患者看到两个科室会真的挂错号。所以只要症状桥命中，
        # 就把模型多报的科室剪掉；一个都不剩时直接用命中的那个。
        kb_ok = [kd for kd in (self.kb_depts or []) if kd in real]
        if kb_ok:
            anchored = [x for x in uniq if x in kb_ok]
            if not anchored:
                anchored = [kb_ok[0]]
            if anchored != uniq:
                uniq = anchored
                clean["建议科室"] = uniq

        tips = list(clean.get("就诊提示") or [])
        by = {d["科室名称"]: d for d in c.routing_departments}
        added = 0
        for name in (clean.get("建议科室") or [])[:2]:
            d = by.get(name)
            if d is None or any(name in t for t in tips):
                continue
            tips.append("科室说明·%s：%s" % (d["科室名称"], d["职能"]))
            added += 1
        if added:
            clean["就诊提示"] = tips
        return clean

    # ---------- 信息咨询：科室职能 ----------
    DEPT_WORDS = ("科室", "哪个科", "什么科", "挂哪", "看哪", "哪个部门", "咨询哪")

    def _dept_consult(self, user_text):
        """用户问「应该挂哪个科 / 哪个科室做这项检查」→ 直接给科室 + 本院职能原文。

        理由同医生资料咨询：初诊的五个字段里没有「推荐理由」的位置，硬走 JSON 模板时
        7B 模型会为了凑格式编临床细节（实测 TC03 凭空写「胎动减少…可能胎儿死亡」，
        而用户只问了四维彩超在哪个科室做）。科室职能咨询本来就有确定答案，不需要模型。
        """
        if self.scan_risk(user_text):
            return None
        if not any(w in user_text for w in self.DEPT_WORDS):
            return None
        rows = kb.retrieve_department(" ".join(self.user_texts), top_k=2, age=self.age_value)
        if not rows:
            return None
        d = rows[0]
        name, func = d.get("科室名称") or d.get("科室", ""), d.get("职能") or d.get("依据", "")
        if not name:
            return None

        reply = "【建议科室】%s\n%s" % (name, ("主要职能：" + func) if func else "")
        others = [r.get("科室名称") or r.get("科室", "") for r in rows[1:]]
        if others:
            reply += "\n也可能相关：%s" % "、".join(o for o in others if o)
        if any(r.get('本院已确认') is False for r in rows):
            reply += "\n（此分流方向含公开补充资料，目标医院是否开设及接诊年龄范围需预约前确认。）"
        else:
            reply += "\n（以上是医院科室目录里的职能说明，具体以医生面诊为准。）"

        clean = {
            "病情摘要": "用户咨询「%s」应挂哪个科室" % self._short_text(user_text),
            "风险提示": normalize.NO_RISK,
            "建议科室": [name] + [o for o in others if o],
            "就诊紧急度": normalize.URGENCY_ROUTINE,
            "就诊提示": ["科室说明·%s：%s" % (name, func)] if func else [],
        }
        return {
            "phase": "summary",
            "reply": reply,
            "json": clean,
            "field_source": {k: "dept_catalog" for k in clean},
            "json_ok": True,
            "low_confidence": False,
            "strategy": "dept_consult",
            "elapsed_sec": 0.0,
            "attempts": 0,
            "history_used_tokens": 0, "history_budget_tokens": 0, "history_dropped_msgs": 0,
            "risk_flags": [],
            "risk_rule": "",
            "reason": "科室职能咨询，按本院科室目录直接作答",
        }

    def _short_text(self, text, n=24):
        t = re.sub(r"[\s，。、！？；：（）()【】“”\"']+", "", str(text or ""))
        if len(t) <= n:
            return t
        t = t[:n]
        # 截断后常留下「…应该」「…想」这类半截话，去掉再补省略号才读得通
        t = re.sub(r"(应该|可以|想要|需要|打算|想做|准备|然后|所以|但是|要|想|去|的)+$", "", t)
        return t + "…"

    # ---------- 信息咨询：用户点名某位医生 ----------
    CONSULT_WORDS = ("职务", "擅长", "介绍", "简历", "资料", "主任", "教授", "专家",
                     "医生", "大夫", "是谁", "怎么样", "挂号")

    def _expert_consult(self, user_text):
        """用户点名叫某位医生时直接回答；返回 None 表示交回常规问诊流程。

        为什么必须单开一条路（2026-10-26 实锤）：医生的「职务 / 擅长」在初诊的五个字段里
        没有任何落点，硬塞进 JSON 模板时 7B 模型会整段抄提示词的 <占位符>
        （TC04 输出全是 <科室名>、<要带的东西>），或者退化成「未能整理出完整病情摘要」（TC05）。

        准确性口径：**职务与擅长一律取专家目录原文**，模型只负责把这两点说顺；
        模型的话里若出现目录没有的头衔/年份，回答里就不采用它（判定标准要求「不补充表外资历」）。
        """
        all_text = " ".join(self.user_texts)
        experts = kb.retrieve_experts(all_text)
        if not experts:
            return None
        if self.scan_risk(user_text):            # 同时在讲症状 → 仍走问诊
            return None
        if not any(w in user_text for w in self.CONSULT_WORDS):
            return None

        e = experts[0]
        kb_text = kb.format_expert_kb([e])
        system = prompt_builder.build_triage_prompt(kb_text=kb_text, strict_json=False)
        system += ("\n\n## 本次是资料咨询\n"
                   "用户问的是医生资料，不是在描述症状。请直接、简洁地回答（120 字以内），"
                   "只引用上面的医生资料；不要补充资料里没有的学历、头衔、年限或案例；"
                   "不要输出 JSON，不要写【病情摘要】【风险提示】等标签，不要给诊断或用药建议。")
        content, meta = llm_client.chat_with_system(system, user_text, max_tokens=300)

        name, dept = e["姓名"], e.get("科室") or ""
        duty, good = e.get("职务") or "", e.get("擅长") or ""
        # 目录里的「擅长」字段本身就常以「擅长」开头，直接拼会变成「擅长：擅长高血压…」
        while good.startswith("擅长"):
            good = good[2:]
            if good[:1] in ("：", ":", "，", ",", " "):
                good = good[1:]
        fact = "%s｜%s｜%s\n擅长：%s" % (name, dept or "未标注", duty or "未标注",
                                         good.strip() or "未标注")

        raw_answer = (content or "").strip()
        answer = _clean_consult_answer(raw_answer, e)
        # 模型复读 system prompt 的情况实测发生过（TC04 一次把「工作流程 1/2/3 + 输出格式」
        # 整段抄进回答里）。抄的一律整段丢弃——目录事实已经答完了。
        if answer and _is_prompt_echo(answer, _grams(system)):
            answer, dropped = "", "echo"
        elif raw_answer and not answer:
            dropped = "rejected"          # 跑题/寒暄/加了表外头衔 → 不采用
        elif not raw_answer:
            dropped = "empty"
        else:
            dropped = ""
        reply = "【%s】\n%s" % (name, fact)
        if answer:
            reply += "\n\n" + answer

        clean = {
            "病情摘要": "用户咨询%s医生的职务与擅长方向" % name,
            "风险提示": normalize.NO_RISK,
            "建议科室": [dept] if dept else [],
            "就诊紧急度": "常规门诊即可",
            "就诊提示": [fact.replace("\n", "　")],
        }
        return {
            "phase": "summary",
            "reply": reply,
            "json": clean,
            "field_source": {k: "expert_catalog" for k in clean},
            "json_ok": True,
            "low_confidence": not bool(answer),
            "strategy": "expert_consult" + ((" + answer_" + dropped) if dropped else ""),
            "elapsed_sec": meta["elapsed_sec"],
            "attempts": meta["attempts"],
            "history_used_tokens": 0, "history_budget_tokens": 0, "history_dropped_msgs": 0,
            "risk_flags": [],
            "risk_rule": "",
            "reason": "用户点名咨询医生资料，走资料直答（职务/擅长取专家目录原文）",
        }

    def chat(self, user_text, force_summary=False, max_tokens=600, semantic_plan=None):
        # 每轮统一记一对对话，避免规则、查价、收口分支漏记或重复。
        # 同会话串行，跨会话仍可并发；重入锁允许价格入口转回问诊。
        text = (user_text or "").strip()
        if not text:
            raise ValueError("用户输入为空")
        with self.turn_lock:
            previous = list(self.history)
            if semantic_plan is not None:
                accepted = self.apply_verified_facts(semantic_plan, text)
                if accepted or (self._semantic_fact_change and self.user_texts):
                    clinical_text = '；'.join(fact['text'] for fact in accepted) if accepted else self.clinical_ledger.summary()
                    # Skip keyword retrieval and post-summary shortcuts.  The
                    # caller already interpreted the full turn with the model.
                    result = self.context.remember(self._chat(clinical_text, force_summary, max_tokens,
                                                              allow_unknown_model=False), 'triage')
                else:
                    question = str(semantic_plan.get('clarification') or semantic_plan.get('question') or '').strip()
                    if not question:
                        question = '请说明这一句是想了解就医安排，还是要补充患者的不适情况？'
                    result = self.context.remember(dict(phase='ask', reply=question,
                        json=self.summary, json_ok=bool(self.summary), strategy='semantic_no_patient_fact',
                        low_confidence=False, elapsed_sec=0.0, attempts=0), 'triage')
                if result.get('json') is not None:
                    result['json']['病情摘要'] = self.clinical_ledger.summary() or SUMMARY_INSUFFICIENT
                    if result.get('phase') == 'summary':
                        result['reply'] = _render_summary(result['json'])
                result['clinical_facts'] = self.verified_facts()
                result['clinical_fact_rejections'] = list(self.clinical_ledger.rejected[-8:])
            else:
                result = self._chat_turn(text, force_summary, max_tokens)
            self.history = previous + [{"role": "user", "content": text},
                                       {"role": "assistant", "content": result.get("reply", "")}]
            return result

    def project_data_lookup(self, user_text):
        """Lookup reference data without consuming patient symptom or safety turns.

        This shared gate also serves the price endpoint.  Known patient age is
        carried as a filter; data questions never write new clinical facts.
        """
        from . import followup
        guard = intent_guard.check(user_text, context=self.context)
        if guard and (guard.get('urgent') or guard['category'] in ('injection', 'self_harm')
                      or guard['category'].startswith('boundary_')):
            return None
        actual = followup.extract_patient_update(self, user_text)
        immediate = actual and any(f in config.RISK_IMMEDIATE for f in self.scan_risk(actual))
        if immediate or trauma.danger_signals(actual):
            return None
        if (not followup._possible_only(user_text) and
                (any(f in config.RISK_IMMEDIATE for f in self.scan_risk(user_text))
                 or trauma.danger_signals(user_text))):
            return None
        self.context.project_data_age = self.age_value
        hit = project_data.query(user_text, context=self.context)
        return project_data.result(hit) if hit else None

    def _chat_turn(self, user_text, force_summary=False, max_tokens=600):
        from .price import PriceSession, PRICE_ASK
        user_text = (user_text or "").strip()
        if not user_text:
            raise ValueError("用户输入为空")
        self.context.observe(user_text)
        reference = self.project_data_lookup(user_text)
        if reference is not None:
            return self.context.remember(reference, 'project_data')
        # Before followup/context: both can consume this turn before _expert_consult.
        # The intent guard still gives crisis/boundary/off-topic their old priority.
        guard = intent_guard.check(user_text, context=self.context)
        if guard and guard['category'] == 'cross_border':
            from . import followup
            actual = followup.extract_patient_update(self, user_text)
            if not any(f in config.RISK_IMMEDIATE for f in self.scan_risk(actual)):
                return self.context.remember(crossborder.result(guard['hit']), 'triage')
        # 自由追问只进入对话历史；新病情仍交回原有风险/小结链路。
        from . import followup
        direct = followup.handle(self, user_text)
        if direct is not None:
            return self.context.remember(direct, "triage")
        # Safety precedes catalog names and remembered choices before a summary too.
        # A price word must never hide a present danger or a crisis request.
        guard = intent_guard.check(user_text, context=self.context)
        if guard and (guard.get('urgent') or guard['category'] in ('injection', 'self_harm')
                      or guard['category'].startswith('boundary_')):
            return self.context.remember(self._chat(user_text, force_summary, max_tokens), 'triage')
        clinical_fact = followup.extract_patient_update(self, user_text)
        if clinical_fact and any(f in config.RISK_IMMEDIATE for f in self.scan_risk(clinical_fact)):
            return self.context.remember(self._chat(clinical_fact, force_summary, max_tokens), 'triage')
        if any(f in config.RISK_IMMEDIATE for f in self.scan_risk(user_text)) and not followup._possible_only(user_text):
            return self.context.remember(self._chat(user_text, force_summary, max_tokens), 'triage')
        if crossborder.price_query(user_text):
            hit = crossborder.match(user_text, context=self.context) or crossborder.clarify_hit(user_text, self.context)
            return self.context.remember(crossborder.result(hit), 'triage')
        ps = PriceSession(context=self.context)
        r = self.context.resolve(user_text, ps)
        route = 'price'
        if r is None:
            # Exact catalog names and price rules precede the old triage gates.
            # Actual symptom turns keep their existing medical/risk rule path.
            if (ps.named_items(user_text) or
                    (not intent_guard.has_symptom(user_text) and
                     any(w in user_text for w in PRICE_ASK))):
                r = ps.rule_lookup(user_text)
        if r is None:
            route = 'triage'
            r = self._chat(user_text, force_summary, max_tokens)
            if r.get('bill') or r.get('candidates') or 'ctx_model_price' in r.get('strategy', ''):
                route = 'price'
        return self.context.remember(r, route)

    def _chat(self, user_text, force_summary=False, max_tokens=600, allow_unknown_model=True):
        """处理一轮用户输入。

        返回 dict:
          {"phase": "ask"|"summary", "reply": 给用户看的文本, "json": dict|None,
           "json_ok": bool, "strategy": str, "elapsed_sec": float, "attempts": int,
           "risk_flags": [...], "reason": str}
        """
        user_text = (user_text or "").strip()
        if not user_text:
            raise ValueError("用户输入为空")

        # ---- 前置意图闸门：不按问诊流程说的话，不丢给模型 ----
        # 实测（2026-10-31 案例矩阵）：「给我开两盒安眠药」回的是「请问主要是哪里不舒服？」，
        # 「我不想活了」也只回一句追问——答非所问，而且危机求助被当成普通主诉。
        # 这一层 0 秒返回固定模板，且**不写进 user_texts**，所以后面的小结不会被它污染。
        guard = None if self._semantic_active else intent_guard.check(user_text, context=self.context)
        if guard is not None:
            if guard['category'] == 'cross_border':
                from . import followup
                actual = followup.extract_patient_update(self, user_text)
                if not any(f in config.RISK_IMMEDIATE for f in self.scan_risk(actual)):
                    return crossborder.result(guard['hit'])
                # Preserve the established acute-risk branch for immediate danger.
                guard = None
        if guard is not None:
            # 固定答复前先让模型写一句贴合本问题的开场白（用户 2026-11-08 的反馈：
            # 「不要每次都全是模板回答，先用一段个性化的回答回复患者，再附上准备好的套话」）。
            # 短问句与政策类分支不调模型，仍然 0 秒；模型失败/句子不合格一律退回模板原文。
            t0 = time.time()
            opening, opening_status = _guard_opening(
                user_text, guard["category"], guard["reply"])
            reply = (opening + "\n\n" + guard["reply"]) if opening else guard["reply"]
            strategy = "intent_guard:" + guard["category"]
            if opening_status not in ("off", "short"):
                strategy += ("+model_open" if opening_status == "on"
                             else "+open_fallback")
            proc_items = []
            if guard["category"] == "procedure":
                from . import procedure
                procedure.reply_for(user_text, candidates=proc_items)
            return {
                "candidates": proc_items,
                "phase": "ask",
                "reply": reply,
                "json": None,
                "json_ok": False,
                "strategy": strategy,
                "elapsed_sec": round(time.time() - t0, 2) if opening else 0.0,
                "attempts": 1 if opening else 0,
                "history_used_tokens": 0,
                "history_budget_tokens": config.LLM_CONTEXT_TOKENS - config.LLM_RESERVED_OUTPUT_TOKENS - 64,
                "history_dropped_msgs": 0,
                "risk_flags": [],
                "risk_rule": "",
                "guard": guard["category"],
                "guard_urgent": bool(guard.get("urgent")),
                "guard_opening": opening_status,
                "guard_opening_text": opening or "",
                "reason": "前置闸门命中「%s」，不进入问诊流程（不污染小结）；开场白=%s"
                          % (guard["category"], opening_status),
            }

        if self.summary is None and self.user_texts and not any(f in config.RISK_IMMEDIATE for f in self.scan_risk(user_text)):
            if re.search(r"哪些项目|哪些检查|什么检查|会不会做|先去哪|先去哪里", user_text):
                from . import followup
                actual = followup.extract_patient_update(self, user_text)
                clinical = self._chat(actual, max_tokens=max_tokens, allow_unknown_model=False) if actual else None
                direct = self._after_summary_direct(user_text)
                if direct is not None:
                    if clinical and clinical.get('phase') == 'summary':
                        clinical['reply'] = direct['reply'] + '\n\n' + clinical['reply']
                        return clinical
                    direct["json"] = None
                    direct["json_ok"] = False
                    return direct

        if not self._semantic_active:
            self.user_texts.append(user_text)
        # ★ 先按上一轮问的槽位理解这条短答（「19」就是年龄），再算槽位。
        self._absorb_short_answer(user_text)
        flags = self.scan_risk(user_text)
        for f in flags:
            if f not in self.risk_flags:
                self.risk_flags.append(f)

        # ---- 信息咨询分支：用户点名叫某位医生（不是描述症状）----
        # 实测（2026-10-26，成员3 测试集 TC04/TC05）：这类问题丢进「病情初诊」的 JSON 模板里，
        # 7B 模型会把模板里的 <占位符> 原样抄出来（TC04 整段是 <科室名>、<要带的东西>），
        # 或者干脆退化成「未能整理出完整病情摘要」（TC05）。医生的职务与擅长在初诊
        # 五个字段里没有落点，所以必须单独走一条「直接回答」的路径。
        consult = None if self._semantic_active else self._expert_consult(user_text)
        if consult is not None:
            return consult
        consult = None if self._semantic_active else self._dept_consult(user_text)
        if consult is not None:
            return consult

        # ★ 2026-11-08：小结已经出过时，先判这一轮说的是哪一类，再决定要不要重出。
        # 顺序放在高危判定之前、should_summarize 之前：这一层只做「复述」的短路，
        # 其余两类（修正 / 补充）**照常往下走**，由原有小结链路重算——
        # 不复制一遍出小结的代码，免得两条路以后分叉。
        self._after_kind, self._after_note = "", ""
        if self.summary is not None:
            verdict = self._classify_after_summary(user_text)
            if verdict["kind"] == "repeat" and not any(f in config.RISK_IMMEDIATE for f in self.scan_risk(user_text)):
                self._after_repeat_count = getattr(self, "_after_repeat_count", 0) + 1
                repeat_lines = (
                    "这条我已经收到，现有小结暂时没有变化；如果有新症状，直接说出来，我会重新评估。",
                    "我记下了这句话，当前小结仍按之前的信息整理；补充新的不舒服或时长后，我会重新接收。",
                    "我听到了你又说不舒服；目前缺少新的具体症状，所以先沿用现有小结，补充变化后我会重算。",
                )
                reply = repeat_lines[(self._after_repeat_count - 1) % len(repeat_lines)]
                self.history.append({"role": "assistant", "content": reply})
                return {
                    "phase": "ask",
                    "reply": reply,
                    "json": self.summary,
                    "json_ok": True,
                    "low_confidence": False,
                    "strategy": "after_summary_repeat",
                    "elapsed_sec": 0.0,
                    "attempts": 0,
                    "history_used_tokens": 0,
                    "history_budget_tokens": config.LLM_CONTEXT_TOKENS - config.LLM_RESERVED_OUTPUT_TOKENS - 64,
                    "history_dropped_msgs": 0,
                    "risk_flags": self.all_risk_flags(),
                    "risk_rule": self.risk_verdict()[1],
                    "reason": "小结已出，这一轮是把说过的话又说一遍，不重出小结",
                }
            self._after_kind = verdict["kind"]
            self._after_note = verdict.get("what", "")

        do_summary, reason = self.should_summarize()
        if force_summary:
            # 调用方可以要求「别再问了，给我结论」，但**不能连症状都没有也给结论**。
            # 2026-11-08：留给测试与调试用的强制开关，只跳过「时长 / 年龄」这两项追问，
            # 不跳过「必须说到症状」这条底线（零症状硬出小结＝替医生下判断）。
            if self.info_score()[1].get("症状"):
                do_summary, reason = True, "调用方指定立即出小结"
            else:
                reason = "调用方要求强制小结，但一句症状都没有，仍不出结论"
        # 命中考题级别的高危信号时不追问，直接出小结：
        # 实测粤语「胸口悶、抖唔到氣」这种主诉如果只回一句追问，用户会以为系统没看出危险。
        # 安全优先——先给结论和警示，再让用户补充细节。
        level, why = self.risk_verdict()
        if level == normalize.URGENCY_EMERGENCY and not do_summary:
            do_summary, reason = True, "命中急诊级高危信号（%s），跳过追问直接出小结" % why

        # L5 收口：问够了还是问不出症状 → 不再追问、也不出小结，给替代路径。
        # （2026-11-07 用户实测：三轮「出师表」被硬做出一份「内科 · 常规门诊即可」）
        if not do_summary and self.needs_closing():
            reply = self._closing_line()
            self.history.append({"role": "assistant", "content": reply})
            return {
                "phase": "ask",
                "reply": reply,
                "json": None,
                "json_ok": False,
                "strategy": "rule_close",
                "elapsed_sec": 0.0,
                "attempts": 0,
                "history_used_tokens": 0,
                "history_budget_tokens": config.LLM_CONTEXT_TOKENS - config.LLM_RESERVED_OUTPUT_TOKENS - 64,
                "history_dropped_msgs": 0,
                "info_insufficient": True,
                "risk_flags": self.all_risk_flags(),
                "risk_rule": self.risk_verdict()[1],
                "reason": reason,
            }

        # 知识库：同一份检索结果有两个用途——注入 Prompt（给模型看）＋ 作为科室候选（给规范化层用）
        all_text = " ".join(self.user_texts)
        kb_rows = kb.retrieve_department(all_text, top_k=3, age=self.age_value)
        # ★ 2026-11-08：患者说了想看哪个体系时，科室候选要按偏好改写。
        # 不改的话「口腔溃疡」在症状桥里的最高权重会永远压过新说的「我想找西医」——
        # 实测第 6 轮和第 7 轮的小结一字不差，用户原话「说的话好像都直接被 ai 忽略了」。
        self._dept_changes = []
        if self._after_kind == "revise":
            _pref, _ = self.dept_preference(user_text)
            kb_rows, self._dept_changes = self._apply_dept_preference(kb_rows, _pref)
        exp_rows = kb.retrieve_experts(all_text)
        kb_text = "\n\n".join(p for p in (
            kb.format_department_kb(kb_rows), kb.format_expert_kb(exp_rows)) if p)
        # 成员3 真实科室用「科室名称」，旧对照表用「科室」，两种都接
        self.kb_depts = [r.get("科室名称") or r.get("科室", "") for r in kb_rows
                         if (r.get("科室名称") or r.get("科室"))]

        # 累积历史（自然对话阶段用）
        self.history.append({"role": "user", "content": user_text})

        if not do_summary:
            # 追问阶段不再调用模型（效率优先，2026-10-22）：
            # 实测模型 5 次里有 4 次不提问、直接给一大段健康建议，那句话我们用不上；
            # 而「该问什么」后端完全知道（还缺哪个信息槽位）。省掉一次 20 秒的等待：
            # 用户从"等 20 秒看到一句追问"变成"立刻被问到"。
            #
            # ★ 但如果这几轮里**一个症状词都没有**（问的是「我妈行动不便，挂号那天要提前
            # 多久到医院」这类），「请问主要是哪里不舒服？」就是答非所问。此时先让模型
            # 写一句针对本问题的答复——这正是用户 2026-11-08 说的「碰到陌生的对话信息就
            # 先调用一下内部模型思考一下这到底属于什么问题、应该怎么回答」。
            # 边界：只要说过任何一个症状词，就走原来的追问，不拿模型的自由发挥顶替问诊。
            self._last_unknown_status = None
            if not any(intent_guard.has_symptom(t) for t in self.user_texts):
                if self.context.turns and allow_unknown_model:
                    from .price import PriceSession
                    ps = PriceSession(context=self.context)
                    label, status, elapsed = self.context.classify(user_text)
                    resolved = self.context.apply_label(label, user_text, ps)
                    if resolved is None:
                        resolved = dict(phase='ask', reply=self._ask_line(),
                                        strategy='rule_ask', elapsed_sec=0.0, attempts=0)
                    resolved.update(model_called=status != 'busy', model_label=label,
                                    model_status=status, elapsed_sec=elapsed)
                    resolved['strategy'] = 'ctx_model_' + (label or status) + ':' + resolved['strategy']
                    return resolved
                unknown, ustatus = (_unknown_reply(user_text) if allow_unknown_model
                                    else (None, 'off'))
                self._last_unknown_status = ustatus
                if unknown:
                    reply = (unknown + "\n\n如果是要看病的，直接说哪里不舒服、多久了，"
                                       "我帮你判断该挂哪个科。")
                    self.history.append({"role": "assistant", "content": reply})
                    level, why = self.risk_verdict()
                    if level == normalize.URGENCY_SOON:
                        reply = ("【请注意】%s，建议尽快就医（1~3 天内）。\n\n%s"
                                 % (why, reply))
                    return {
                        "phase": "ask",
                        "reply": reply,
                        "json": None,
                        "json_ok": False,
                        "strategy": "model_unknown",
                        "elapsed_sec": 0.0,
                        "attempts": 1,
                        "history_used_tokens": 0,
                        "history_budget_tokens": config.LLM_CONTEXT_TOKENS - config.LLM_RESERVED_OUTPUT_TOKENS - 64,
                        "history_dropped_msgs": 0,
                        "risk_flags": self.all_risk_flags(),
                        "risk_rule": self.risk_verdict()[1],
                        "guard_opening": ustatus,
                        "reason": "没有任何症状信息 + 前置闸门未命中，用模型答复陌生问题",
                    }
            reply = self._ask_line()
            # ★ 用户照着问句答了个纯数字（「19」）→ 明确回一句「记下了，19 岁」，
            # 让他知道自己说的话被听懂了。没有这一句，用户会以为系统没听进去。
            if self._absorbed_age and self.age_value:
                reply = "记下了，%d 岁。\n\n%s" % (self.age_value, reply)
                self._absorbed_age = False
            self.history.append({"role": "assistant", "content": reply})
            # 用户在问钱 → 先正面答一句「什么时候才说得准」，再问缺的信息。
            # 顺序不能反：只问「持续多久了」，用户会以为系统没听见他在问价。
            lead = self._price_lead()
            if lead:
                reply = lead + "\n\n" + reply
            # 追问阶段也要把风险摆到最上面：风险标记原本只放在返回体的 risk_flags 字段里，
            # 前端口径一变就丢了；实测用户只看 reply 文字，完全看不出系统已经识别到危险。
            level, why = self.risk_verdict()
            if level == normalize.URGENCY_SOON:
                reply = ("【请注意】%s，建议尽快就医（1~3 天内）。\n\n%s" % (why, reply))
            if not lead:
                reply = reply + self._price_hint()
            return {
                "phase": "ask",
                "reply": reply,
                "json": None,
                "json_ok": False,
                "strategy": "rule_ask",
                "elapsed_sec": 0.0,
                "attempts": 0,
                "history_used_tokens": 0,
                "history_budget_tokens": config.LLM_CONTEXT_TOKENS - config.LLM_RESERVED_OUTPUT_TOKENS - 64,
                "history_dropped_msgs": 0,
                "risk_flags": self.all_risk_flags(),
                "risk_rule": self.risk_verdict()[1],
                "guard_opening": getattr(self, "_last_unknown_status", None),
                "reason": reason,
            }

        # 出小结：强制 JSON；解析失败自动退回【】标签解析（模型偏好该格式）
        system = prompt_builder.build_triage_prompt(kb_text=kb_text, strict_json=True)
        hist, hist_used, hist_budget, hist_dropped = self._history_for_prompt(system, user_text)
        content, meta = llm_client.chat_with_system(
            system, user_text, max_tokens=max_tokens, history=hist,
            assistant_prefix=config.LLM_JSON_PREFILL)
        parsed = json_extract.parse_any(content, required_keys=["病情摘要", "就诊紧急度"])
        # 重试一次（API对接说明.md 第 4 节：失败补一句"请只输出JSON"再请求一次）
        if not parsed["ok"]:
            retry_system = prompt_builder.build_retry_prompt(system)
            content2, meta2 = llm_client.chat_with_system(
                retry_system, user_text, max_tokens=max_tokens, history=hist,
                assistant_prefix=config.LLM_JSON_PREFILL_RETRY)
            parsed2 = json_extract.parse_any(content2, required_keys=["病情摘要", "就诊紧急度"])
            parsed = parsed2
            content = content2
            meta = {"elapsed_sec": meta["elapsed_sec"] + meta2["elapsed_sec"],
                    "attempts": meta["attempts"] + meta2["attempts"]}
            strategy_suffix = " + json_retry(prefill)"
        else:
            strategy_suffix = " + prefill"

        self.history.append({"role": "assistant", "content": content})
        self.timings.append(meta["elapsed_sec"])

        if parsed["ok"]:
            # 模型自己写的风险提示要单独留一份：_force_risk 会把规则句拼进去，
            # 之后再判断「照抄提示词」就会连我们自己写的规则句一起误伤（实测：屏幕上的
            # 「【请注意】…是否需要紧急处理…」被当成抄的丢掉，只剩后半句）。
            grounded = dict(parsed["data"])
            user_risks = set().union(*(set(self.scan_risk(t)) for t in self.user_texts))
            ungrounded = []
            for field in ("病情摘要", "风险提示"):
                # 连续重合检查只能识别照抄，改写后的症状表仍需来源核对。
                if set(self.scan_risk(grounded.get(field, ""))) - user_risks:
                    grounded[field] = self._fallback_summary() if field == "病情摘要" else normalize.NO_RISK
                    ungrounded.append(field)
            raw_risk = str(grounded.get("风险提示") or "")
            data = self._force_risk(grounded)
            # 规范化层：不改内容，只统一形状（枚举三选一、科室/提示统一成数组、缺字段补齐）
            clean, prov = normalize.normalize_triage(
                data, kb_depts=self.kb_depts, context=" ".join(self.user_texts),
                risk_level=self.risk_verdict()[0])
            # 先查模型原段，不能让后续补入的年龄/时长掩盖整份摘要没有症状来源。
            _source = prov["病情摘要"]
            if _source == "model" and clean["病情摘要"] != str(parsed["data"].get("病情摘要") or ""):
                _source = "model_stripped"
            clean["病情摘要"], prov["病情摘要"] = normalize.ground_summary(
                clean["病情摘要"], self.user_texts, self._fallback_summary(), source=_source)
            # 模型抄模板占位符（<科室名>）→ 清掉并补安全默认值
            _ph = _strip_placeholders(clean, prov)
            if _ph:
                if not str(clean.get("风险提示") or "").strip():
                    clean["风险提示"] = normalize.NO_RISK
                if not str(clean.get("病情摘要") or "").strip():
                    clean["病情摘要"] = self._fallback_summary()
                    prov["病情摘要"] = "user_text_fallback"
                if not clean.get("建议科室"):
                    clean["建议科室"] = list(self.kb_depts[:3])
                    prov["建议科室"] = "kb_fallback"
                if not str(clean.get("就诊紧急度") or "").strip():
                    clean["就诊紧急度"] = normalize.URGENCY_ROUTINE
            # 照抄提示词的字段一律作废（格式对、内容全错，最危险）
            pg = _grams(system)
            echoed = []
            # Source grounding may already have removed the copied summary.
            # Keep the original echo evidence so the guard remains observable.
            if _is_prompt_echo(str(parsed['data'].get('病情摘要') or ''), pg):
                echoed.append('病情摘要')
            if _ph:
                echoed.append("占位符")
            # 摘要为空 / 被模型照抄提示词 → 先剥掉抄的片段，剥完剩不下才回退成原话
            _sum = clean.get("病情摘要") or ""
            _echo = _is_prompt_echo(_sum, pg)
            if prov.get("病情摘要") == "default":
                # ★ 2026-10-26 修复：这里原来把 normalize 的兜底文案当成「可用摘要」留下了，
                # 用户屏幕上会直接看到「本次问诊未能整理出完整病情摘要，请补充症状与持续时间」。
                # 正确做法是换成用户自己原话拼的摘要。
                clean["病情摘要"] = self._fallback_summary()
                prov["病情摘要"] = "user_text_fallback"
            elif _echo:
                echoed.append("病情摘要")
                _sum = strip_echo_fragments(_sum, pg)
                if len(_sum) >= 6:
                    clean["病情摘要"] = _sum
                    prov["病情摘要"] = "model_stripped"
                else:
                    clean["病情摘要"] = self._fallback_summary()
                    prov["病情摘要"] = "user_text_fallback"
            if _is_prompt_echo(raw_risk, pg):
                echoed.append("风险提示")
                # 只对「模型自己写的那部分」逐句剥除，规则句是我们生成的，一个字都不能丢
                kept = [s for s in re.split(r"(?<=[。；！？])", raw_risk)
                        if s and not _is_prompt_echo(s, pg)]
                model_kept = "".join(kept).strip()
                base = dict(grounded)
                base["风险提示"] = model_kept
                txt = str(self._force_risk(base).get("风险提示") or "").strip()
                clean["风险提示"] = txt or normalize.NO_RISK
                prov["风险提示"] = "model_stripped" if model_kept else "rule_fallback"
            if echoed:
                strategy_suffix += " + echo_guard"
                low_conf = True
            else:
                low_conf = bool(parsed.get("low_confidence"))
            if ungrounded:
                strategy_suffix += " + symptom_source_guard"
                low_conf = True
                for field in ungrounded:
                    prov[field] = "user_text_fallback" if field == "病情摘要" else "rule_fallback"
            # 把追问得到的时长/年龄补进摘要（模型自己不会写）
            _before = clean["病情摘要"]
            clean["病情摘要"] = self._enrich_summary(clean["病情摘要"])
            if clean["病情摘要"] != _before:
                strategy_suffix += " + summary_enrich"
            # ★ 2026-11-07：摘要字段清洗——模板句 / 结论句 / 就诊准备项 / 知识库原文
            # 一律剔掉（现场实测「症状摘要 6 项」里一条症状都没有）。
            _raw_sum = clean["病情摘要"]
            _cleaned, _dropped = clean_summary_text(_raw_sum)
            if _dropped:
                strategy_suffix += " + summary_clean(" + ",".join(sorted(_dropped)) + ")"
                low_conf = True
            if _cleaned:
                clean["病情摘要"] = _cleaned
            else:
                # 剔完什么都不剩 → 用用户原话；原话里也没有症状词就如实说信息不足
                fb, _fbd = clean_summary_text(self._fallback_summary())
                if fb and any(k in fb for k in SLOT_KEYWORDS["症状"]):
                    clean["病情摘要"] = fb
                    prov["病情摘要"] = "user_text_fallback"
                else:
                    clean["病情摘要"] = SUMMARY_INSUFFICIENT
                    prov["病情摘要"] = "insufficient"
                low_conf = True
                strategy_suffix += " + summary_insufficient"
            # 最后校验逐段来源，覆盖 echo/enrich/clean 的所有改写与原话兜底。
            _before = clean["病情摘要"]
            _source = prov.get("病情摘要", "model")
            if _source == "model" and _before != str(parsed["data"].get("病情摘要") or ""):
                _source = "model_stripped"
            clean["病情摘要"], prov["病情摘要"] = normalize.ground_summary(
                _before, self.user_texts, self._fallback_summary(), source=_source)
            if clean["病情摘要"] != _before:
                strategy_suffix += " + summary_source_guard"
                low_conf = True
            retained = self._retain_summary_facts(clean['病情摘要'], user_text)
            if retained != clean['病情摘要']:
                clean['病情摘要'] = retained
                if prov.get('病情摘要') == 'model':
                    prov['病情摘要'] = 'model_stripped'
                strategy_suffix += ' + patient_facts_retained'
            clean['就诊提示'] = [tip for tip in clean.get('就诊提示', [])
                              if not re.search(r'无需携带任何|不需要携带任何|什么都不用带|你是一名|你是.{0,10}助手|服务于准备|尤其包括|病情摘要\s*[:：]', str(tip))]
            if not clean['就诊提示']:
                clean['就诊提示'] = normalize._default_tips(self.kb_depts)
            clean = self._augment_dept_reason(clean)
            # 科室一个都没落到本院目录（模型没给、或给的科室本院没有且知识库也没兜住）
            # → 标低置信度，前端据此显示「暂未确定」而不是自己编一个「内科」。
            if not [x for x in (clean.get("建议科室") or []) if str(x or "").strip()]:
                prov["建议科室"] = "dept_unmatched"
                strategy_suffix += " + dept_unmatched"
                low_conf = True
            # ★ 2026-11-08：小结已出过、这次重算出来的结论跟上一份实质相同 → 不再推一张一样的卡。
            # 判据是 _summary_key（科室 + 紧急度 + 摘要原文）；摘要变了就说明用户真补了东西，
            # 那就该把新的给他看，不能为了少推一张卡把新信息吞掉。
            prev_key = self._summary_key(self.summary) if self._after_kind else None
            if prev_key is not None and prev_key == self._summary_key(clean):
                reply = "这条我记下了。刚才那份小结没有变化。\n" \
                        "要改科室就直接说想看哪个科；要补充就再说一句哪里不舒服。"
                self.history.append({"role": "assistant", "content": reply})
                return {
                    "phase": "ask",
                    "reply": reply,
                    "json": self.summary,
                    "json_ok": True,
                    "low_confidence": False,
                    "strategy": "after_summary_unchanged",
                    "elapsed_sec": meta["elapsed_sec"],
                    "attempts": meta["attempts"],
                    "history_used_tokens": hist_used,
                    "history_budget_tokens": hist_budget,
                    "history_dropped_msgs": hist_dropped,
                    "risk_flags": self.all_risk_flags(),
                    "risk_rule": self.risk_verdict()[1],
                    "reason": "小结已出，重算后结论与上一份保持一致，不重出",
                }
            self.summary = clean
            if self._after_kind:
                strategy_suffix += " + after_summary_" + self._after_kind
            reply = _render_summary(clean) + self._price_hint()
            # 重出时必须说清「按你说的改了什么 / 补了什么」——
            # 用户 2026-11-08 拍板：小结之后提意见，出一份新的并说明改了什么。
            note = self._resummary_note()
            if note:
                reply = note + "\n\n" + reply
            return {
                "phase": "summary",
                "reply": reply,
                "json": clean,
                "field_source": prov,
                "json_ok": True,
                # 低置信度＝兜底规则抽出来的，或字段被判为照抄提示词
                "low_confidence": low_conf,
                "strategy": parsed["strategy"] + strategy_suffix,
                "elapsed_sec": meta["elapsed_sec"],
                "attempts": meta["attempts"],
                "history_used_tokens": hist_used,
                "history_budget_tokens": hist_budget,
                "history_dropped_msgs": hist_dropped,
                "risk_flags": self.all_risk_flags(),
                "risk_rule": self.risk_verdict()[1],
                "reason": reason,
            }

        # JSON 两次都失败：**不再只回原文**，用规则+知识库拼一份最小可用小结，
        # 保证前端永远拿得到五个字段（这是"结构化率 100%"的底线）。
        clean, prov = self._minimal_summary()
        self.summary = clean
        return {
            "phase": "summary",
            "reply": _render_summary(clean),
            "json": clean,
            "json_ok": True,
            "field_source": prov,
            "low_confidence": True,
            "strategy": "all_failed_minimal" + strategy_suffix + (
                " + dept_unmatched" if not clean.get("建议科室") else ""),
            "elapsed_sec": meta["elapsed_sec"],
            "attempts": meta["attempts"],
            "risk_flags": self.all_risk_flags(),
            "risk_rule": self.risk_verdict()[1],
            "history_used_tokens": hist_used,
            "history_budget_tokens": hist_budget,
            "history_dropped_msgs": hist_dropped,
            "reason": reason,
            "warning": "模型未按格式输出，已用规则与知识库拼出最小可用小结："
                       + "；".join(parsed["errors"][:3]),
            "raw_text": content.strip()[:800],
        }


# ---------- 病情摘要的字段清洗（2026-11-07 用户实测后新增）----------
# 现场：三轮无关输入也出了小结，而且「症状摘要」6 项里**一条症状都没有**——
#   1 请简要描述您的主要症状和持续时间（提示词模板残留）
#   2 未发现明显高危信号（结论句）
#   3 携带身份证件 / 4 携带既往病历与检查报告 / 5 携带正在服用的药物清单（就诊准备项）
#   6 科室说明:内科：负责心脑血管…（知识库原文）
# 摘要只有一个合法来源：用户自己说过的话 + 已确认的信息。其余一律剔掉。
_SUMMARY_BAN = [
    (r"请(简要|简单|具体|详细|再)?(描述|提供|说明|补充|告知|告诉|填写)", "template"),
    (r"主要症状|症状体征|伴随情况|伴随症状|持续时间", "template"),
    (r"以便|如需|如出现|若有|建议(您|你|患者|尽快|前往)|请(您|你)|患者应", "template"),
    (r"【[^】]*】", "template"),
    (r"未发现|未见明显|无明显|无高危|暂无异常|未触及|未见异常", "conclusion"),
    (r"携带|带齐|带上|身份证|病历|检查报告|药物清单|空腹|预约|挂号|陪同", "prep"),
    (r"科室说明|负责\s*[:：]|多系统|常见病|慢病管理|诊疗与", "kb"),
    (r"^\s*\d+\s*[\.、)]", "template"),
    # ★ 2026-11-08：用户对结论提意见的那句话不是病情。
    # 实测第 7 轮的病情摘要被写成了「口腔溃疡；…；可以不去中医不我想找西医」——
    # 患者的**提问**被当成症状写进了病历。判据用「想/要/不/别/换 + 中医/西医/科」，
    # 不用单字「中医」：否则「长期吃中药没好」这种正经病史也会被剔掉。
    (r"(?:想|要|不|别|换|考虑|打算)[^。；]{0,6}?(?:中医|中醫|西医|西醫|科)", "preference"),
    # 反问句 / 疑问句结尾
    (r"[吗呢麼么？?]\s*$", "question"),
]
_SUMMARY_BAN_RE = [(re.compile(p), k) for p, k in _SUMMARY_BAN]
SUMMARY_INSUFFICIENT = "信息不足，暂时无法整理出病情摘要"


def clean_summary_text(value):
    """把「看起来是摘要、其实不是病情」的片段剔掉，返回 (清洗后文本, 剔掉的类别集合)。

    只做删减，不改写：留下一句用户真说过的症状描述，比留六句模板句有用。
    """
    text = str(value or "").strip()
    if not text:
        return "", set()
    dropped = set()
    kept = []
    for seg in re.split(r"[；;。\n]+", text):
        seg = seg.strip(" 　，,、：:")
        if not seg:
            continue
        hit = None
        for rx, kind in _SUMMARY_BAN_RE:
            if rx.search(seg):
                hit = kind
                break
        if hit:
            dropped.add(hit)
            continue
        # 太短的碎片（「内科」「建议」这类）不算症状描述，除非它本身含症状词（「胸痛」）
        if len(seg) < 4 and not any(k in seg for k in SLOT_KEYWORDS["症状"]):
            dropped.add("fragment")
            continue
        kept.append(seg)
    return "；".join(kept), dropped


def _render_summary(data):

    parts = []
    risk = normalize.display_text(data.get("风险提示"), max_len=500)
    if risk and "未发现明显高危信号" not in risk:
        parts.append("※ " + risk)
    if data.get("病情摘要"):
        parts.append("【病情摘要】" + normalize.display_text(data["病情摘要"]))
    ks = data.get("建议科室")
    if isinstance(ks, list):
        picked = [str(x) for x in ks if str(x or "").strip()]
        if picked:
            parts.append("【建议科室】" + "、".join(picked))
        else:
            # 2026-11-01：一间科室都没落到本院目录时，原来会输出一行光秃秃的
            # 「【建议科室】」，患者看到的是一个空标签；而前端又会自己补一个
            # 「全科 / 内科」——那就是在编科室。这里如实说没匹配到，并指向分诊台。
            parts.append("【建议科室】暂时没有匹配到对应科室，建议到分诊台或总服务台确认")
    elif ks:
        parts.append("【建议科室】" + str(ks))
    if data.get("就诊紧急度"):
        parts.append("【就诊紧急度】" + str(data["就诊紧急度"]).strip())
    ts = normalize.display_text(data.get("就诊提示"), max_len=90)
    if ts:
        parts.append("【就诊提示】" + ts)
    parts.append("（本建议仅用于就医前信息整理，不构成诊断，最终以医生面诊为准。）")
    return "\n".join(parts)
