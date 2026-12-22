# -*- coding: utf-8 -*-
"""结构化输出的「规范化层」——让下游拿到的永远是干净、可用的 5 字段。

为什么需要这一层（实测数据，见 out/ab-baseline.md 与 out/ab-json.md）：
    · 模型输出的「就诊紧急度」经常不是三选一里的标准值，而是
      "建议尽快就医" / "建议在1~3天内尽快就医，因为疼痛持续三天可能表明情况更加严重"
      / "由于信息有限，无法确定具体的就诊紧急度" 这类自由文本 → 下游没法判断
    · 「建议科室」有时给字符串（"口腔科"）有时给数组（["口腔科"]）→ 下游要写分支
    · 「就诊提示」有时是一整段话（"请带上你的身份证件和任何相关的医疗记录..."）→ 无法逐条展示
    · 字段偶尔缺失

本层统一枚举、数组与长度，清理模型字段残渣、反问和未完成句；
摘要另按用户原话逐段核对来源，无法使用时由调用方提供原话兜底。
"""
import re
import unicodedata
from . import trauma

URGENCY_EMERGENCY = "立即急诊/拨打 120"
URGENCY_SOON = "建议尽快就医（1~3 天内）"
URGENCY_ROUTINE = "常规门诊即可"
_LEVEL_ORDER = {URGENCY_EMERGENCY: 2, URGENCY_SOON: 1, URGENCY_ROUTINE: 0}

NO_RISK = "未发现明显高危信号"

_DEPT_NOISE = re.compile(r"^(建议|推荐|可以|可考虑|应该|请|去|到|前往|就诊于|挂|看)")
_SENT_SPLIT = re.compile(r"[；;。\r\n\t]+|(?<=、)\s*")
_TIP_ITEM = re.compile(r"^\s*(?:[·•\-*]|\d+[.、)]|[（(]\d+[）)])\s*")
# 科室名只能是「中文/字母 + 科」这类短名，超过 9 个字或带这些词的整句一律不算
_DEPT_REJECT = ("由于", "因为", "您出现", "你出现", "如果", "建议", "需要", "应当",
                "进一步", "无法", "不能", "可能", "检查", "就诊后", "根据")

# 「就诊提示」里不许出现的东西。
# 实测（2026-10-22 20:30）：同一句粤语主诉第二次请求时，模型把 system prompt 的标题
# 「# HFA 病情初诊 Prompt」当成了就诊提示吐出来，前端就会显示成一条荒谬的提示。
_TIP_REJECT = re.compile(r"(?i)prompt|hfa|system|病情初诊|系统提示|^#|```|^\s*$")

_FIELD_PREFIX = re.compile(r"^(?:(?:标签|描述|说明|内容|提示|项目|名称)\s*[:：]\s*)+")
_ASK_PATIENT = re.compile(r"^(?:请告诉我|请告知我|请提供您是否|您是否有)|是否[^。；;？?]*吗[？?]?$")
# 无句末标点且只有动作开头，或悬空的连词/量词：不能作为完整提示展示。
_SHORT_UNFINISHED = {"请", "请携", "请携带", "前往", "请前往", "建议", "建议到", "准备", "准备好"}
_UNFINISHED_END = re.compile(r"(?:任何|包括|以及)$")


def _clean_display_segment(sent):
    punctuated = bool(re.search(r"[。！？!?；;]$", sent.strip()))
    sent = _TIP_ITEM.sub("", sent).strip().strip(" 　，,。；;、")
    sent = _FIELD_PREFIX.sub("", sent).strip()
    if (not sent or _TIP_REJECT.search(sent) or _ASK_PATIENT.search(sent)
            or _UNFINISHED_END.search(sent.rstrip("。！？!?，,；;"))
            or (not punctuated and len(sent) <= 3 and sent in _SHORT_UNFINISHED)
            or ("您是否有" in sent and sent.endswith(("?", "？")))):
        return ""
    return sent


def _looks_like_dept(s):
    """判断一段字符串像不像科室名。

    实测模型会把整句话塞进「建议科室」字段（"由于您出现了高热"），
    所以必须有这个过滤，否则下游会把一句话当科室显示。
    """
    if not s or len(s) > 9:
        return False
    if any(k in s for k in _DEPT_REJECT):
        return False
    if re.search(r"[，,。；;：:]", s):
        return False
    return ("科" in s) or (s in ("普通内科", "体检", "发热门诊", "急诊"))


# ---------------------------------------------------------------- 紧急度
def normalize_urgency(value):
    """把任意写法的紧急度归一到三选一。识别不了返回 None（交给调用方决定）。"""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    # 先看是不是已经标准
    if s in _LEVEL_ORDER:
        return s
    # 「无法确定」「信息有限」这类回避性回答不当作判定
    if any(k in s for k in ("无法确定", "不确定", "无法判断", "信息有限", "难以判断")):
        return None
    if "120" in s or "急救" in s or "立即" in s or "马上" in s or "立刻" in s:
        return URGENCY_EMERGENCY
    if "急诊" in s and "不必" not in s and "无需" not in s:
        return URGENCY_EMERGENCY
    if "尽快" in s or "尽早" in s or "及时" in s or "1~3" in s or "1-3" in s or "3天" in s \
            or "三天" in s or "一周内" in s or "短期内" in s:
        return URGENCY_SOON
    if "常规" in s or "普通门诊" in s or "择期" in s or "门诊即可" in s or "无需急诊" in s:
        return URGENCY_ROUTINE
    return None


def triage_level(value, minimum):
    """Only map unambiguous labels. Free prose cannot set a web card's urgency."""
    if minimum == URGENCY_EMERGENCY:
        return minimum
    # Cloud providers can use full-width digits, punctuation or short labels.
    # Match the entire value: "无需急诊" and "急诊或常规门诊" are not labels.
    label = unicodedata.normalize('NFKC', str(value or ''))
    label = re.sub(r'\s+', '', label).rstrip('。.')
    if re.fullmatch(
            r'(?:建议)?(?:立即|马上|立刻)?(?:前往|去)?急诊(?:科|就医)?'
            r'(?:[/或]拨打120|\(立即就医\))?|(?:立即)?拨打120', label):
        return URGENCY_EMERGENCY
    if re.fullmatch(r'(?:建议)?(?:尽快|尽早|及时)就医(?:\(1[~至—–-]3天内\))?', label):
        return max_level(URGENCY_SOON, minimum)
    if re.fullmatch(r'(?:常规|普通)门诊(?:即可)?|常规', label):
        return max_level(URGENCY_ROUTINE, minimum)
    return None


def max_level(a, b):
    """取更严重的那个等级（只升不降）。"""
    if a is None:
        return b
    if b is None:
        return a
    return a if _LEVEL_ORDER.get(a, -1) >= _LEVEL_ORDER.get(b, -1) else b


# ---------------------------------------------------------------- 科室
# 只有「与妊娠/妇科相关的主诉」才允许出现这些科室。
# 实测：73 岁长者胸闷，模型给出的建议科室里竟然有「产科」——
# 提示词管不住，只能在规范化层按上下文做一次合理性筛。
_FEMALE_ONLY = ("产科", "妇科", "妇产")
_FEMALE_CUES = ("孕", "月经", "经期", "白带", "阴道", "产检", "哺乳", "子宫", "妇科", "流产", "胎")


def _plausible_dept(part, context):
    if not context:
        return True
    if any(w in part for w in _FEMALE_ONLY):
        return any(c in context for c in _FEMALE_CUES)
    return True


def _split_depts(value, limit, context=""):
    raw = [] if value is None else (value if isinstance(value, list) else [value])
    out, seen = [], set()
    for s in raw:
        s = str(s).strip()
        if not s:
            continue
        # 拆开"心血管内科、急诊科"这种一格多值
        parts = [p.strip() for p in re.split(r"[、,，/｜|]|和|及", s) if p.strip()]
        for part in parts:
            part = re.sub(r"[（(][^）)]*[）)]", "", part).strip()
            part = _DEPT_NOISE.sub("", part).strip(" ：:。")
            if not _looks_like_dept(part):
                continue
            if not _plausible_dept(part, context):
                continue
            key = part.replace("科", "")
            if key in seen:
                continue
            seen.add(key)
            out.append(part)
            if len(out) >= limit:
                return out
    return out


def normalize_departments(value, limit=3, extra=None, context=""):
    """字符串或数组 → 干净的科室名数组。

    extra：知识库检索出来的科室名，**仅在模型一个可用科室都没给出时才用**。
    为什么不合并：kb 目前是关键词匹配的占位实现（单字/双字命中），噪声很大——
    实测「膝盖蹲下会痛、想做个**体检**」会把 kb 里「常规妇科**体检**」那条捞出来，
    于是给模型正确的「骨科」后面又添上「妇科、口腔科、急诊科」（out/inspect-DE.txt 案例 9）。
    宁可让模型自己说，也不要把噪声拼进去；模型也没说时才用 kb 兜底，并在 field_source 里标出来。

    context：本轮用户原话。给了就做一次合理性筛——不含孕产相关信息时，
    「产科/妇科」这类科室一律丢弃（实测 73 岁胸闷被建议去看产科）。
    """
    out = _split_depts(value, limit, context)
    if out:
        return out, True
    out = _split_depts(extra, limit, context)
    return out, bool(out)


# ---------------------------------------------------------------- 文本数组
def _unwrap_json_list(s):
    """模型偶尔把字段整段当 JSON 吐回来。

    实测（2026-10-26）：「就诊提示」拿到的是
        "就诊提示": ["请携带身份证；既往病史；是否服用药物清单前往" + "医院"]
    直接切句会显示成带引号和加号的碎片。这里先去掉外壳与拼接符，再交给切句。
    """
    if not isinstance(s, str):
        return s
    # 一个或多个反斜杠均可；先恢复分隔符，不能用 unicode_escape 破坏中文。
    s = re.sub(r"\\+[rnt]", "\n", s)
    if "[" in s:
        s = s.split("[", 1)[1].rsplit("]", 1)[0]
    s = re.sub(r'''["'“”‘’]\s*,\s*["'“”‘’]''', "；", s)
    s = re.sub(r"\s*\+\s*", "；", s)
    s = re.sub(r'''[\\"'“”‘’\[\]{}]''', "", s)
    return s


def display_text(value, max_len=160):
    """三个直接展示的模型字段共用剥壳、切句、拒绝词与长度过滤。"""
    lines, _ = normalize_list(value, limit=20, max_len=max_len)
    return "；".join(lines)


def normalize_list(value, limit=8, min_len=2, max_len=90):
    """一整段话 → 若干条短句数组。"""
    if value is None:
        return [], False
    raw = value if isinstance(value, list) else [value]
    sentences = []
    for x in raw:
        s = _unwrap_json_list(str(x).strip())
        if not s:
            continue
        chunks = re.split("(" + _SENT_SPLIT.pattern + ")", s)
        for i in range(0, len(chunks), 2):
            sent = chunks[i] + (chunks[i + 1] if i + 1 < len(chunks) else "")
            sent = _clean_display_segment(sent)
            if sent:
                sentences.append(sent)
    # 切句后统一修复，再做长度/数量限制，避免 limit 恰好留下悬空连词。
    repaired = []
    for sent in sentences:
        while re.search(r"(?:如有|如果|若|和|及|或|、|，|,)$", sent):
            sent = re.sub(r"(?:如有|如果|若|和|及|或|、|，|,)$", "", sent).rstrip()
        if not sent:
            continue
        if re.match(r"^(?:如有|如果|若)", sent):
            if repaired and len(repaired[-1]) + len(sent) + 1 <= max_len:
                repaired[-1] += "，" + sent
                continue
            # 没有可合并的前句时，补主句引导，不删除条件中的有效信息。
            sent = "就诊时，" + sent
        repaired.append(sent)
    out = []
    for sent in repaired:
        if min_len <= len(sent) <= max_len and sent not in out:
            out.append(sent)
        if len(out) >= limit:
            break
    return out, bool(out)


# ---------------------------------------------------------------- 摘要
# 病情摘要里不该出现的东西：模型常把自己的判断一起写进来，例如
# 「胸闷、呼吸困难；建议科室：心内科；就诊紧急度：尽快就医以便进一步检查」
# 摘要只该说"病人什么情况"，不该复述字段。这里把这些片段整段切掉。
_SUMMARY_LEAK = re.compile(
    r"[；;，,]?\s*(?:建议科室|就诊科室|挂号科室|就诊紧急度|紧急度|风险提示|就诊提示|病情摘要)"
    r"\s*[:：][^；;。\n]*")


def normalize_summary(value, max_len=160):
    if not value:
        return "", False
    s = _SUMMARY_LEAK.sub("", _unwrap_json_list(str(value)))
    s = display_text(s, max_len=max(len(s), max_len))
    s = re.sub(r"\s+", "", s).strip("。；;，,、")
    # 模型有时把整段 JSON 当摘要塞回来，切完字段后只剩一个花括号之类的垃圾
    if not s or s[0] in "{[\"'" or s in ("{}", "[]", "null", "None"):
        return "", False
    if len(s) > max_len:
        s = s[:max_len].rstrip("，,、") + "…"
    return s, True


def _evidence_text(value):
    # 仅允许显式列出的复述等价；不删疾病、部位、否定词或程度词。
    # 延迟导入，复用现有繁简/数字规则，避免 normalize 与 triage 的循环导入。
    from .triage import to_simplified, _norm_nums
    s = to_simplified(value)
    for old, new in (("摔了一跤", "摔倒"), ("跌倒", "摔倒"), ("疼痛", "痛"),
                     ("疼", "痛"), ("腿部", "腿"), ("头部", "头")):
        s = s.replace(old, new)
    s = _norm_nums(s)
    s = s.replace("胸口悶", "胸闷").replace("胸口闷", "胸闷")
    s = re.sub(r"患者|本人|今年|目前|现在|持续|已经|仍然|描述|出现|感到|我|您|你|还|了|咗|的", "", s)
    return re.sub(r"[\s，,。；;、：:！？!?]", "", s)


def summary_segment_supported(segment, user_texts):
    """每个逗号子句须在某条原话中有连续来源；数字须完整匹配，拒绝 9岁借用59岁。"""
    sources = [_evidence_text(t) for t in user_texts]
    for clause in re.split(r"[，,、]+", segment):
        claim = _evidence_text(clause)
        if not claim:
            continue
        numbers = re.findall(r"\d+(?:\.\d+)?", claim)
        def supported(src):
            if not all(n in re.findall(r"\d+(?:\.\d+)?", src) for n in numbers):
                return False
            for match in re.finditer(re.escape(claim), src):
                # 「腿痛」不能从「没有腿痛」截取；否定词属于事实本身。
                if not re.search(r"(?:没有|并无|否认|未见|无|不|未)$", src[:match.start()]):
                    return True
            return False
        if not any(supported(src) for src in sources):
            return False
    return bool(_evidence_text(segment))


def ground_summary(value, user_texts, fallback, source="model"):
    """展示清洗后逐段查原话；没有可保留段落时使用调用方的 symptom 原话兜底。"""
    text = display_text(value, max_len=max(160, len(str(value or ""))))
    segments = [s for s in re.split(r"[；;。\n]+", text) if s]
    kept = [s for s in segments if summary_segment_supported(s, user_texts)]
    if not kept:
        # 调用方的兜底也可能是旧版补充信息/问价模板，不能把模板当患者原话。
        fallback_parts = [s for s in re.split(r"[；;。\n]+", str(fallback or ""))
                          if s and summary_segment_supported(s, user_texts)]
        return "；".join(fallback_parts) or "信息不足，暂时无法整理出病情摘要", "fallback"
    result = "；".join(kept)
    if source not in ("model", "model_stripped"):
        return result, "fallback"
    stripped = result != str(value or "") or len(kept) != len(segments)
    return result, "model_stripped" if stripped or source == "model_stripped" else "model"


# 模型很少主动给「就诊提示」（实测几乎总是空），所以由后端按科室补默认值。
# 按科室给，比三句通用话有用得多：口腔科不该提醒"带上正在吃的药"，
# 心血管科才需要心电图和血压记录。
_DEPT_TIPS = (
    (("口腔", "牙"), "如需拔牙或根管治疗，通常要先拍片，问清是否需要空腹或家属陪同"),
    (("心血管", "心内"), "带上最近的心电图、血压记录，以及平时吃的药盒"),
    (("儿科", "小儿"), "带上孩子的预防接种本，记下最高体温与退烧药的服用时间"),
    (("眼科", "眼"), "平时戴隐形眼镜的话，就诊当天改戴框架眼镜"),
    (("皮肤",), "就诊前不要在患处涂药膏，方便医生看原始状态"),
    (("消化", "胃肠", "内镜"), "如需做胃镜或肠镜，先问清是否需要空腹、是否要停用某些药物"),
    (("骨科", "关节"), "带上之前拍过的片子；穿方便活动的衣服和鞋"),
)


def _default_tips(depts):
    base = ["携带身份证件", "携带既往病历与检查报告"]
    extra = None
    for keys, tip in _DEPT_TIPS:
        if any(k in d for d in depts for k in keys):
            extra = tip
            break
    return base + [extra or "携带正在服用的药物清单"]


# ---------------------------------------------------------------- 主入口
def apply_trauma(data, context, risk_level=None):
    """外伤统一策略；原有一级风险规则优先，模型等级不能替代用户危险信号。"""
    if not trauma.has_trauma(context):
        return data
    emergency = bool(trauma.danger_signals(context)) or risk_level == URGENCY_EMERGENCY
    # An ordinary injury has a deterministic route when the supplemental
    # specialty data identifies one.  Keep that route; only acute trauma is
    # intentionally left without a clinic recommendation.
    from . import catalog, referral
    rows = referral.match(catalog.get(), context)
    routed_depts = [r['科室名称'] for r in (rows or [])]
    keep_dept = bool(routed_depts) and not emergency
    if keep_dept:
        data["建议科室"] = routed_depts
    if not keep_dept:
        # Acute trauma goes to the emergency department operationally, but
        # that name is not asserted as a clinic in the imported hospital
        # directory.  Keep the recommendation in the safety text only.
        data["建议科室"] = []
    data["就诊紧急度"] = URGENCY_EMERGENCY if emergency else URGENCY_SOON
    tips, _ = normalize_list(data.get("就诊提示"))
    tips = [t for t in tips if "科" not in t]
    risk = display_text(data.get("风险提示"), max_len=500)
    if emergency:
        data["风险提示"] = "外伤伴危险信号，建议立即急诊或拨打 120"
        tips.insert(0, "外伤伴危险信号，请立即急诊或拨打 120")
    else:
        # 去掉与规则相冲突的指令句，保留同字段的其他准备/观察信息。
        urgent = re.compile(r"立即|120|马上|立刻|即刻|救护车|急救")
        tips = [t for t in tips if not urgent.search(t)]
        risks, _ = normalize_list(risk, limit=20, max_len=500)
        risk = "；".join(t for t in risks if not urgent.search(t))
        data["风险提示"] = risk or "外伤需要尽快线下评估，请安排尽快就医"
    next_step = ("建议尽快到%s评估" % "、".join(data.get("建议科室") or [])) if keep_dept else (
        "外伤伴危险信号，请立即到就近急诊或拨打120" if emergency else trauma.NEXT_STEP)
    base_tips = list(tips)
    # Always retain the two universal preparation items.  The specialty tip
    # may be more useful, but must not replace identity and prior-record advice.
    for item in _default_tips([]):
        if item not in base_tips:
            base_tips.append(item)
    data["就诊提示"] = list(dict.fromkeys([next_step] + base_tips))
    return referral.annotate(catalog.get(), data)


def normalize_triage(data, fallback_note="", kb_depts=None, context="", risk_level=None):
    """把任意来源的 5 字段规范成统一形状。

    返回 (clean, prov)：
        clean —— 5 个字段全部齐、类型统一、枚举合法
        prov  —— 每个字段的来源：model / default
    kb_depts：知识库检索到的科室名，与模型给的合并（模型的排前面）。
    """
    data = dict(data or {})
    prov = {}

    # Deterministic specialty routing must outrank model guesses and the old
    # generic ``内科`` fallback.  It is also where age is applied, so the same
    # rule is used for model success and model fallback paths.
    routed = None
    try:
        from . import catalog, referral
        routed = referral.match(catalog.get(), context)
    except Exception:
        routed = None
    routed_names = [r.get("科室名称") for r in (routed or []) if r.get("科室名称")]

    summary, ok = normalize_summary(data.get("病情摘要"))
    if not ok:
        summary = fallback_note or "本次问诊未能整理出完整病情摘要，请补充症状与持续时间。"
        prov["病情摘要"] = "default"
    else:
        prov["病情摘要"] = "model"

    risk = display_text(data.get("风险提示"), max_len=500)
    if not risk:
        risk = NO_RISK
        prov["风险提示"] = "default"
    else:
        prov["风险提示"] = "model"

    depts, _ = normalize_departments(data.get("建议科室"), context=context)
    if routed_names and not (trauma.has_trauma(context) and trauma.danger_signals(context)):
        depts = routed_names[:3]
        prov["建议科室"] = "rule_age_or_injury"
    elif depts:
        prov["建议科室"] = "model"
    else:
        depts, _ = normalize_departments(None, extra=kb_depts, context=context)
        if depts:
            prov["建议科室"] = "kb_fallback"
        else:
            depts = ["普通内科"]
            prov["建议科室"] = "default"

    urg = normalize_urgency(data.get("就诊紧急度"))
    if urg:
        prov["就诊紧急度"] = "model"
    else:
        urg = URGENCY_ROUTINE
        prov["就诊紧急度"] = "default"

    tips, _ = normalize_list(data.get("就诊提示"))
    if tips:
        prov["就诊提示"] = "model"
    else:
        tips = _default_tips(depts)
        prov["就诊提示"] = "default"

    if trauma.has_trauma(context):
        # 不把模型建议或通用内科兜底伪装成有本院依据的外伤分诊。
        prov["建议科室"] = "trauma_rule" if routed_names and not trauma.danger_signals(context) else "dept_unmatched"
        prov["就诊紧急度"] = "trauma_rule"
        prov["就诊提示"] = "trauma_rule"
        prov["风险提示"] = "trauma_rule"

    clean = {
        "病情摘要": summary,
        "风险提示": risk,
        "建议科室": depts,
        "就诊紧急度": urg,
        "就诊提示": tips,
    }
    apply_trauma(clean, context, risk_level)
    return clean, prov


def normalize_price_plan(items, limit=10):
    """项目清单规范化：数量转整数、去重、名称去噪。"""
    out, seen = [], set()
    for it in (items or []):
        if isinstance(it, str):
            it = {"项目名称": it}
        name = str(it.get("项目名称") or it.get("项目") or "").strip()
        name = re.sub(r"[（(]\s*\d+\s*[元块][^）)]*[）)]", "", name).strip()  # 去掉名称里的价格
        name = re.sub(r"\s+", "", name)
        if not name or len(name) > 24:
            continue
        key = name
        if key in seen:
            continue
        seen.add(key)
        qty = it.get("数量", 1)
        try:
            qty = max(1, min(99, int(re.sub(r"[^\d]", "", str(qty)) or 1)))
        except Exception:
            qty = 1
        need = str(it.get("是否必需") or "").strip()
        need = "必需" if need.startswith("必") or need in ("是", "true", "1") else (
            "可选" if need else "")
        out.append({"项目名称": name, "数量": qty, "是否必需": need,
                    "备注": str(it.get("备注") or "").strip()[:60]})
        if len(out) >= limit:
            break
    return out


if __name__ == "__main__":
    cases = [
        {"病情摘要": "大牙疼痛三天", "风险提示": "没有明显的高危信号。",
         "建议科室": "口腔科 (牙体牙髓)", "就诊紧急度": "建议尽快就医",
         "就诊提示": "请带上你的身份证件和任何相关的医疗记录或文件。如果你正在服用任何药物，也请一并带上"},
        {"病情摘要": "", "风险提示": "", "建议科室": [],
         "就诊紧急度": "由于信息有限，无法确定具体的就诊紧急度", "就诊提示": ""},
        {"病情摘要": "胸闷一晚", "风险提示": "见胸闷", "建议科室": "心血管内科、急诊科",
         "就诊紧急度": "立即急诊/拨打 120", "就诊提示": ["带身份证", "带病历"]},
    ]
    for c in cases:
        clean, prov = normalize_triage(c)
        print(clean)
        print(prov)
        print()
