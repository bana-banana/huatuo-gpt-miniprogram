# -*- coding: utf-8 -*-
"""价格预测流水线（API对接说明.md 第 5 节）。

设计原则：**价格数字绝不由模型生成**。
    1. 模型在价格预测 Prompt 下只输出"项目清单"（项目名/数量/是否必需/备注）
    2. 后端拿清单查成员3 的费用表（精确 → 别名 → 包含 → 模糊）
    3. 查不到就标"暂无本地数据"，不用模型凭记忆补价格
    4. 汇总区间与自费/保险拆分由后端计算
"""
import re
import time
import os
from difflib import SequenceMatcher

from . import (catalog, comprehend, config, crossborder, fee_table, json_extract, kb, llm_client, procedure,
               prompt_builder)

# 三件必问信息（Prompt 里写明"先了解三件事"）
NEED_SYMPTOM = ["牙", "疼", "痛", "补", "洗", "拔", "种", "检", "查", "复查", "体检", "闷", "咳",
                "胸", "腹", "头", "眼", "耳", "鼻", "喉", "皮肤", "妇科", "月经", "骨", "关节"]
NEED_PAY = ["医疗券", "保险", "商保", "自费", "自付", "赔付", "报销", "支付",
            # 深港场景里更常说的是「医保 / 社保 / 现金 / 刷卡」，不收这些等于没听见
            "医保", "社保", "现金", "刷卡", "银行卡", "港币", "人民币"]

# 症状词：**只收「身体不舒服」的说法**，一个字都不收诊疗项目名
# （补 / 洗 / 拔 / 种 / 检 / 查 / 体检 归 procedure 管，混进来会把「补牙多少钱」
# 判成症状句，掉进慢路径——2026-11-01 已踩过一次）。
# 用途只有一个：认出「这句话在描述症状，而不是在点名某个项目」。
SYMPTOM_ONLY = (
    "疼", "痛", "酸", "麻", "痒", "肿", "闷", "咳", "喘", "晕", "烧", "吐",
    "恶心", "呕吐", "腹泻", "拉肚", "便秘", "失眠", "心慌", "心悸", "气促", "气短",
    "乏力", "没力气", "出血", "流血", "发热", "发烧", "头晕", "头痛", "头疼",
    "肚子", "腹部", "胃", "胸口", "胸闷", "腰", "肩膀", "脖子", "膝盖", "关节",
    "不舒服", "难受", "不对劲",
)

# 「看着像症状、其实是项目名」的词：命中任何一个就直接判「这不是纯症状句」。
# 为什么需要它：症状词表里有「肿 / 酸 / 麻 / 痛」这类单字，而项目名里也含这些字——
# 2026-11-08 实测「肿瘤标志物多少钱」被答成「一阵一阵疼、一直闷，还是咳起来有痰」，
# 把检查项目当成主诉说，是比答「查不到」更糟的错。同一批被漏的还有尿酸 / 麻醉 /
# 叶酸 / 氨基酸 / 疼痛门诊 / 关节腔注射。
# 这份表是「在全部 4092 条目录名 + 常见检验与操作名上扫出来」的，不是凭空列的：
# 目录条目自身的名称被症状闸门误伤 0 条（已有断言锁住），剩下这些是不在目录里、
# 但用户一定会拿着问价的叫法。
SYMPTOM_EXCLUDE = (
    "标志物", "尿酸", "麻醉", "叶酸", "氨基酸", "止痒", "抗酸",
    "晕动", "烧烫伤", "疼痛门诊", "注射", "抗体", "抗原", "培养", "分型",
)

# 诊疗项目词全表（procedure.TOPICS 里所有口语词）：句子里出现任何一个，
# 说明用户已经在说「我要做哪一项」，不该被症状闸门拦下来。
_PROC_WORDS = tuple(sorted({w for t in procedure.TOPICS for w in t["words"]},
                           key=len, reverse=True))

# 「具体是什么感觉」这句的举例，按症状族给——顺序即优先级，
# 先命中先用（「肚子闷」说的是腹部，不该说胸口）。
_SYMPTOM_HINTS = (
    (("腹", "肚", "胃", "恶心", "想吐", "呕吐", "腹泻", "拉肚", "便秘"),
     "是上腹、下腹，还是整个肚子"),
    (("胸", "闷", "心慌", "心悸", "气促", "气短"), "是压着闷，还是一阵刺痛"),
    (("咳", "痰", "喘"), "是干咳还是有痰"),
    (("鼻", "流涕", "打喷嚏"), "是鼻子不通气、流鼻涕，还是鼻子里疼"),
    (("喉", "咽", "嗓"), "是咽口水就疼，还是平时也疼"),
    (("晕",), "是天旋地转，还是头重脚轻"),
    (("烧", "发热", "发烧"), "最高烧到多少度"),
    (("尿", "小便", "排尿"), "排尿时疼不疼，次数有没有变多"),
    (("痒", "皮肤", "皮疹"), "在哪个部位，有没有起红点或脱皮"),
    (("腰", "背", "肩", "脖子", "颈"), "具体在哪一块，弯腰或转头时会不会更明显"),
    (("膝", "关节", "骨"), "是哪个关节，走路、上下楼时会不会更明显"),
)
_DEFAULT_SYMPTOM_HINT = "一阵一阵疼、一直闷，还是咳起来有痰"

# 「直接查目录」的措辞。命中这些词且能点到具体项目时，不再追问支付条件，
# 直接查目录返回（否则「请查询收费目录里血常规的价格」会被反问「你的支付方式是什么」）。
DIRECT_TRIGGERS = ["目录价", "目录价格", "目录单价", "收费目录", "价格表", "收费编码",
                   "的单价", "计价单位"]
# 短句问价：「布洛芬缓释胶囊多少钱？」这类只问单一条目，直接查目录即可。
PRICE_ASK = ["多少钱", "价格", "费用", "单价", "收费", "要多少", "多少",
             "贵吗", "贵不贵", "贵么", "会不会贵", "什么价", "要几钱"]
SHORT_QUERY_CHARS = 20

# 泛泛问价的「填充词」：把这些剥掉之后什么都不剩，说明用户只是问「看个病大概多少钱」，
# **并没有点名任何项目**。这种情况不能按「点名问价」处理——2026-10-31 实测截图：
# 小程序「预估费用」按钮发的是「想了解就诊费用，自费」，后端回了一句
# 「本院收费目录里没有「想了解就诊费用，自费」这个项目名」，用户看到的就是一条胡话。
GENERIC_PRICE_FILLER = PRICE_ASK + NEED_PAY + [
    "我想看看", "我想查一下", "我想", "我要", "都", "我想了解", "想了解", "我想知道", "想知道", "我想问", "问一下", "请问", "咨询一下",
    "咨询", "了解一下", "看一下", "看看", "大概", "大约", "一般", "通常", "总共",
    "一共", "整体", "全部", "一次性", "的话", "需要", "能", "要花", "要", "花",
    "准备", "预算", "看病", "就诊", "门诊", "来一趟", "一趟", "这趟", "过去", "医院",
    "深圳", "做个", "做一次", "做", "检查", "查一下", "治疗", "贵不贵", "怎么样",
    "有什么", "哪些", "块钱", "人民币", "港币", "港纸", "左右", "一般情况下",
    # 口语费用总问句：剥完后不能留下「我挂那个科室要带」这类半截，
    # 否则会误走 catalog_miss，把整句念成项目名。
    "我的意思是", "我挂", "挂", "那个", "这个", "科室", "带", "去", "来", "这次",
    "大概", "大约", "一趟", "看病", "就诊",
    # 只说「查目录」但没说要哪一项（实测「目录价」会一路掉到模型、22.8 秒还答不上）
    "目录价", "目录价格", "目录单价", "收费目录", "价格表", "计价单位", "收费编码",
]

# 泛泛问价时的回答模板：**一个价格数字都不编**，只讲清「收费按项目计价」这件事，
# 再给三条可以直接照着问的例子。
# 2026-11-08 按用户定的口径重写：句式完整、一句话一件事，但**不出现目录条数这类内部数字**
# （原来写着「登记了 4,092 个收费项目和 3,361 种药品」，用户判为难懂且没必要）。
GENERIC_PRICE_REPLY = """【看一次病多少钱，要看这次做了哪些项目】
收费是按项目一条一条算的，不是一个病一个价；每一项都有自己的名称与单价。
所以「看一次病大概多少钱」，取决于这次实际做了哪些检查、哪些治疗、开了哪些药。

一次就诊通常是这三块：
· 挂号与诊查：按医生职称分档，不同档位价格不一样
· 检查化验：血常规、B 超、CT 这类，做几项算几项
· 治疗与药品：口腔、康复这类，按牙位、次数或疗程累加

想查具体价钱，说清打算做哪几项就行，比如「补牙多少钱」「心脏彩超多少钱」。
我按收费目录一项一项列出来，再给一个合计。

（目录价是机构公示的价格，当天实际结算可能有出入，以收费处结算为准。）"""


# 规格/产地线索（用于药品唯一匹配，如 TC09 的「0.1g*100片/瓶、广东恒健制药有限公司」）
SPEC_RE = re.compile(r"(\d+(?:\.\d+)?\s*(?:mg|g|ml|ug|μg|IU|万单位|片|粒|支|袋|丸)[^\s，,；;、]*"
                     r"(?:[/／][^\s，,；;、]*)?)")
ORIGIN_RE = re.compile(r"([\u4e00-\u9fa5A-Za-z0-9（）()]{2,24}?(?:有限公司|股份公司|公司|制药厂|药厂|集团))")


def _hpv_vaccine_query(text):
    """疫苗与同病原体的检测不是同一项目，不能共用 HPV 检测别名。"""
    t = re.sub(r"\s+", "", str(text or "")).lower()
    t = t.translate(str.maketrans({"價": "价", "頸": "颈", "頭": "头",
                                  "預": "预", "針": "针", "種": "种"}))
    hpv = r"(?:hpv|人乳头瘤病毒|宫颈癌)"
    has_hpv = bool(re.search(hpv, t))
    valency = r"(?<!\d)[二四九249]价"
    name = (r"(?:" + hpv + r"(?:" + valency + r")?(?:疫苗|预防针|针)"
            r"|" + valency + r"(?:" + hpv + r")?(?:疫苗|预防针)?"
            r"|疫苗|预防针|vaccine|vaccination)")
    reference = r"(?:" + name + r"|" + hpv + r")"
    # 检测问句里的接种病史、否定与接种前后只是背景。剥掉完整背景短语后
    # 重新检查全部疫苗信号，避免遗漏同句另点名的九价、接种 HPV 或 HPV 针。
    if re.search(r"检测|筛查|核酸|分型|检查|复查", t):
        t = re.sub(r"(?:接种|打|注射)?" + reference
                   + r"(?:接种)?(?:之前|之后|前|后)", "", t)
        t = re.sub(r"(?:已经|以前|之前|曾经)?(?:打过|接种过|打完|接种完|注射过)"
                   + reference + r"(?:了)?", "", t)
        t = re.sub(r"(?:不是(?:要|想)?(?:问|查|打|接种)?|不(?:打|接种|问|查)"
                   r"|不用(?:问|查)?|不要(?:问|查)?)" + reference, "", t)
    # 二价/四价/九价作为独立疫苗称呼可识别；「四价流感疫苗」或数字价格
    # 不因此变成 HPV 疫苗。
    bare_valency = bool(re.search(valency + r"(?:hpv)?(?=疫苗|预防针|接种|针|一针|全程|一共|总共"
                                 r"|多少钱|价格|费用|收费|要|贵|[，。？！;；、]|$)", t))
    hpv_vaccine = bool(has_hpv and re.search(
        r"疫苗|预防针|接种|(?:打|注射)hpv|hpv针|vaccine|vaccination", t))
    return bare_valency or hpv_vaccine


def _hpv_vaccine_uncovered():
    return {
        "phase": "ask",
        "reply": "当前目录未收录HPV疫苗价格，无法报价或计算含疫苗的合计。"
                 "HPV核酸检测是检查项目，不能用检测价格替代疫苗价格。"
                 "疫苗供应及实际收费请向接种门诊核实。",
        "plan": None, "bill": None, "json_ok": False, "candidates": [],
        "strategy": "catalog_semantic_miss", "elapsed_sec": 0.0, "attempts": 0,
        "low_confidence": True, "kb_hits": [], "context": {}, "missing": [],
    }


def _named_fee_items(text, max_hits=3):
    """只保留原话中的完整条目；英文缩写不能嵌套命中另一项目。"""
    vaccine = _hpv_vaccine_query(text)
    out = []
    for it in catalog.get().fee_scan_text(text, max_hits=max_hits * 3):
        name = it["名称"]
        if vaccine and not _hpv_vaccine_query(name):
            continue
        # PCR 法里的 CR 不是另一项影像检查，不能额外加收 38 元。
        if (re.fullmatch(r"[A-Za-z][A-Za-z0-9 -]*", name)
                and not re.search(r"(?<![A-Za-z0-9])" + re.escape(name)
                                  + r"(?![A-Za-z0-9])", str(text or ""))):
            continue
        out.append(it)
        if len(out) >= max_hits:
            break
    return out


def _has(text, kws):
    return any(k in text for k in kws)


def _ask_price_line(miss):
    """价格链路的追问句（规则拼句，0 秒、不调模型）。

    只问真正缺的那几项，绝不问「你希望我以什么方式回答你」这类空话。
    """
    need = []
    if any(("症状" in m) or ("就诊目的" in m) for m in miss):
        need.append("这次是看什么——哪里不舒服，或者想做哪项检查 / 治疗（例如「补牙」「心脏彩超」）")
    if any("支付" in m for m in miss):
        need.append("支付方式——纯自费，还是有内地医保 / 商业保险")
    if not need:
        need.append("更具体的就诊项目名称")
    lines = ["要估得准，还差这两样："] if len(need) > 1 else ["要估得准，还差这一样："]
    for n in need:
        lines.append("· " + n)
    lines.append("")
    lines.append("说完之后，我就按收费目录一项一项列价、给出合计——"
                 "价格全部来自收费目录，不由我估算。")
    return "\n".join(lines)


def missing_info(user_text):
    miss = []
    if not _has(user_text, NEED_SYMPTOM):
        miss.append("就诊目的或症状")
    if not _has(user_text, NEED_PAY):
        miss.append("支付条件（医疗券 / 商业保险 / 纯自费）")
    return miss


def symptom_only(text):
    """这句话是不是「只说了症状、同时在问价」（「我肚子疼检查要多少钱」）。

    两条都要成立才算：
      1 句子里真的有一个症状词；
      2 句子里没有任何诊疗项目词（出现「CT」「胃镜」「补牙」就不算——那已经在说项目了，
        交给目录直查或 procedure 处理，别在这里把它们拦下来）；
      3 句子里没有任何「像症状其实是项目名」的词（见 SYMPTOM_EXCLUDE）。
    """
    t = procedure.normalize(text)
    if not t:
        return False
    if any(w in t for w in _PROC_WORDS):
        return False
    if any(w in t for w in SYMPTOM_EXCLUDE):
        return False
    return any(w in t for w in SYMPTOM_ONLY)


def _symptom_hint(text):
    """给「具体是什么感觉」这句补一个贴合的举例。

    为什么不能写死：第一版把口腔科的说法「部位、颗数、单侧还是双侧」抄进了零覆盖兜底，
    结果对着「肚子疼」问「颗数」，被用户当场指出驴唇不对马嘴（2026-11-08）。
    同一个毛病这次不能再犯一次——对着「老咳嗽」问「上腹还是下腹」一样荒唐。
    所以按命中的症状族给一句最短的举例；一个族都没命中就用通用说法。
    """
    t = procedure.normalize(text)
    for words, hint in _SYMPTOM_HINTS:
        if any(w in t for w in words):
            return hint
    return _DEFAULT_SYMPTOM_HINT


def _symptom_price_ask(user_text):
    """只说了症状就问价时，先问清情况，再说清补齐之后能给什么。

    为什么不能直接报数（2026-11-08 用户反馈原话：
        「b4的回答有点驴唇不对马嘴吧 不应该继续追问患者的详细情况然后再做诊断 进而得出花销吗」）：

      症状本身决定不了项目，项目决定不了价格。
      同一个症状，可能抽个血做个超声就够，也可能要做内镜、影像，价格差了一大截。
      按症状猜一份清单再报价，数字看着具体，实际上是编的——
      报一个错价比老实说算不出来更糟。

    这里刻意不点科室名字：实测 kb 的科室召回对「鼻塞、喉咙痛」给内科、对「腰疼」给空，
    拿它当结论会让答复错得更离谱。宁可只承诺「判断」，不假装已经判断完。
    """
    hint = _symptom_hint(user_text)
    lines = [
        "【现在还报不出一个数，原因在这里】",
        "同一个症状，需要做的检查差别很大，价格也跟着差很远。",
        "普通的一项几十元；带上内镜、影像这类，几百上千元都有。",
        "",
        "做哪几项不是现在能猜出来的。",
        "检查是医生看到人、问过情况之后开的单子，同样的症状在不同人身上开的不一样。",
        "先按症状编一份清单再报价，那个数字就是编的，不如不给。",
        "",
        "想往下算，请再补三句：",
        "· 具体是哪里不舒服、是什么感觉（%s）" % hint,
        "· 这样有多久了，是一直这样还是一阵一阵",
        "· 多大年纪",
        "",
        "补上这三句，我先帮你判断该挂哪个科、大概会查哪几项。",
        "医生开了单子之后，把上面的项目名告诉我，我按收费目录一项一项列价、给合计。",
    ]
    return "\n".join(lines)


class PriceSession(object):
    def __init__(self, table=None, drug_table=None, context=None):
        from .conversation import Context
        self.context = context if context is not None else Context()
        if not hasattr(self.context, 'quoted_keys'):
            self.context.quoted_keys = set()
        self.quoted_keys = self.context.quoted_keys
        self.issues = []
        if table is None:
            try:
                table, drug_table, self.issues = fee_table.load_member3()
            except Exception as e:      # member3 数据坏了就退回示例 CSV
                self.issues = [{"level": "WARN", "msg": "member3 数据加载失败：%r" % e}]
                table, drug_table = None, None
            if table is None or not table.items:
                table, more = fee_table.load_fee_table()
                self.issues += more
        self.table = table
        self.drugs = drug_table
        # 2026-11-08 用户：「所有回答里都不要加这个人机味十足的追问」。
        # 这行原来是「如果有预算上限，请告诉我，我可以只保留必需项目。」——一个从来
        # 没用上的属性（全仓 grep 只有定义处），但留在源码里迟早会有人接回去上屏，
        # 所以按同一口径改成中性说明句。
        self.limit_patch_note = "收费目录按项目计价，不做打包价，也不做套餐价。"

    # ---------- 直接查目录 ----------
    def _discussion(self, text):
        if not comprehend._enabled():
            return False
        if re.search(r'贵|便宜|合理|乱来|投诉|划算|怎么算|收费标准|含药|医保.*报|优惠', text):
            return True
        # 「骨折」「真的好多了」不是收费讨论；折扣本身具有价格语境。
        ambiguous = re.search(r'真的|真假|做错|折|比', text)
        price_context = (re.search(r'价格|费用|收费|价钱|单价|多少钱|折扣|打.*折', text)
                         or self.named_items(text) or self.alias_targets(text))
        return bool(ambiguous and price_context)

    def _same_city_comparison(self, text):
        return self._discussion(text) and '深圳' in text and '别的医院' in text and not any(
            w in text for w in ('香港', '两地', '跨境', '内地'))

    def _comprehend_facts(self, direct=(), text=''):
        from . import visit_fee
        c = catalog.get()
        labels = {it[0] for it in direct}
        rows = [it for it in c.fees if it['名称'] in labels]
        for label, items in self.alias_targets(text):
            rows.extend(items)
            labels.add(label)
        if not rows:
            proc_rows = []
            procedure.reply_for(text, candidates=proc_rows)
            rows.extend(proc_rows)
        if not rows:
            rows.extend(self.context.candidates)
        if not rows and '挂号' in text:
            rows.extend(it for it in c.fees if it['名称'] in ('挂号费', '普通医师挂号'))
        candidates = list({it['名称']: it for it in rows}.values())
        for entry in visit_fee.build(self.table)['items']:
            rows.extend(it for it in c.fees if it['名称'] == entry['name'])
        rows = list({it['名称']: it for it in rows}.values())
        names = {it['名称'] for it in rows} | labels
        for alias in c.fee_aliases.values():
            if all(it['名称'] in names for it in alias['items']):
                names.add(alias['label'])
        all_names = {it['名称'] for it in c.fees}
        all_names.update(a['label'] for a in c.fee_aliases.values())
        all_names.update(w for topic in procedure.TOPICS for w in topic['words'])
        lines = [it['名称'] + '目录价' + (_fmt(it['价格']) + '元/' + (it.get('单位') or '项')
                 if it.get('价格') else '待确认') for it in rows]
        amounts = [it['价格'] for it in rows if it.get('价格')]
        for specialty in crossborder.load().get('specialties', []):
            for case in specialty.get('cases', []):
                for region in case.get('regions', {}).values():
                    amounts.extend(v for k, v in region.items() if k.endswith(('_low', '_high'))
                                   and isinstance(v, (float, int)) and v > 0)
        return {'项目': rows, '项目名白名单': list(names), '全部项目名': list(all_names),
                '金额白名单': amounts,
                '提示事实': '；'.join(lines), 'candidates': candidates}

    def _understand(self, text, direct=(), repeat=False):
        from .triage import to_simplified
        self._understood = True
        facts = self._comprehend_facts(direct, text)
        start = time.monotonic()
        normalized = to_simplified(text).translate(str.maketrans({'網': '网', '這': '这', '實': '实'}))
        key = re.sub(r'[\W_]+', '', normalized).lower()
        previous_key = getattr(self.context, 'last_discussion_key', '')
        same = bool(previous_key and (key == previous_key or
                    SequenceMatcher(None, key, previous_key).ratio() >= .9))
        self.context.repeat_n = getattr(self.context, 'repeat_n', 1) + 1 if same else 1
        self.context.last_discussion_key = key
        result = comprehend.evaluate(text, facts, self.context)
        reply = comprehend.compose(text, facts, result)
        seen = getattr(self.context, 'discussion_replies', set())
        if reply and reply['reply'] in seen:
            reply = None
        if not reply:
            answer = self._discussion_fallback(text, facts)
            reply = dict(phase='ask', reply=answer, plan=None, bill=None, json_ok=False,
                         candidates=facts['candidates'], strategy='comprehend_其他_fallback',
                         elapsed_sec=round(time.monotonic() - start, 3), attempts=1,
                         low_confidence=True, model_called=False, kb_hits=[], context={}, missing=[])
        if repeat and self.context.repeat_n >= 3 and not getattr(self.context, 'asked_alternative', False):
            reply['reply'] = (self._discussion_fallback(text, facts)
                              + '这件事仅凭目录我确实无法进一步判断，请收费处对照实际服务和缴费凭据复核。')
            reply['strategy'] = 'comprehend_其他_alternative'
            self.context.asked_alternative = True
        if reply['reply'] in seen:
            base = reply['reply']
            for detail in ('价格疑问需要结合实际收费清单核实，目录不能说明每笔费用的发生原因。',
                           '已支付的费用可凭缴费凭据向收费处逐项核对。',
                           '核实价差时还需区分单项价格和整次就诊总额。'):
                reply['reply'] = base + detail
                if reply['reply'] not in seen:
                    break
        self._avoid_duplicate(reply, getattr(self.context, 'last_ask_text', ''))
        self.context.last_ask_text = reply['reply']
        seen.add(reply['reply'])
        self.context.discussion_replies = seen
        return reply

    @staticmethod
    def _avoid_duplicate(reply, previous):
        """出口保护：保留本轮答案和事实，所有策略都不能连续复读。"""
        if reply.get('reply') and reply['reply'] == previous:
            reply['reply'] += ('\n以上按目录所列项目计价，实际发生的服务仍需逐项核实。'
                               if reply.get('bill') else
                               '核对时还需同时查看服务内容、计价单位和实际数量。')
        return reply

    def _discussion_fallback(self, text, facts):
        if '投诉' in text:
            lead = '对收费有异议，可以保留缴费凭据和费用清单，向收费处提出复核。'
        elif re.search(r'做错|乱来|真假|真的', text):
            lead = '目录登记价与实际收费需要分开核对，不能仅凭一个金额认定收费有误。'
        elif re.search(r'折|便宜点|优惠', text):
            lead = '能否减免或优惠需要向收费处核实，我不能承诺折扣，也不能擅自改价。'
        elif re.search(r'医保|报销', text):
            lead = '目录价不等于个人自付金额，能否报销还取决于参保政策、机构及具体项目。'
        elif '含药' in text:
            lead = '单项诊查的目录价不能当作包含药费的总价，药品和其他治疗要逐项核对。'
        elif re.search(r'比|划算|一半', text):
            lead = '比较价格要先确认收费名称、服务内容和计价单位是否一致，单看金额不能判断哪家更划算。'
        elif re.search(r'怎么算|标准', text):
            lead = '收费按实际发生的项目、单价和数量逐项计算，总费用还要看完整清单。'
        elif '合理' in text:
            lead = '是否合理要对照收费清单和公示价格核实，目录价本身不能证明某笔收费一定正确。'
        elif re.search(r'为什么.*贵|为何.*贵', text):
            lead = '仅凭目录价无法确定费用偏高的原因，需要收费处对照实际服务说明每笔收费。'
        elif '贵' in text:
            lead = '费用超出预期确实会让人担心，先核对收了哪些服务，比重复看一张总额更有用。'
        else:
            lead = '目前还没有完整收费清单，不能据此判断实际花费。'
        rows = facts['candidates'][:2]
        detail = '；'.join(it['名称'] + '的目录价' + (_fmt(it['价格']) + '元' if it.get('价格')
                           else '待确认') for it in rows)
        return lead + (detail + '。' if detail else '') + '当天结算以收费处核实为准。'

    def named_items(self, text):
        """原话里字面点到的目录条目（收费 + 药品，长词优先）。"""
        c = catalog.get()
        out = []
        vaccine = _hpv_vaccine_query(text)
        for it in _named_fee_items(text, max_hits=3):
            out.append(("收费", it["名称"], "", ""))
        for d in c.drug_scan_text(text, max_hits=2):
            if vaccine and not _hpv_vaccine_query(d["名称"]):
                continue
            m = SPEC_RE.search(text)
            spec = m.group(1).strip() if m else ""
            o = ORIGIN_RE.search(text)
            origin = re.sub(r"(生产|的)$", "", o.group(1).strip()) if o else ""
            out.append(("药品", d["名称"], spec, origin))
        return out

    def direct_targets(self, text):
        """判断是不是「点名查目录」。返回 [(名称, 规格线索, 产地线索), ...]；否则 []。

        两条触发条件（其余情况仍走「三件事」追问 + 模型出清单的组合估算）：
          1. 出现「目录价/单价/计价单位/收费目录」这类明确的查目录措辞；
          2. 短句问价（≤20 字）且原话里字面点到唯一一个条目，如「布洛芬缓释胶囊多少钱？」
        """
        named = self.named_items(text)
        if not named:
            return []
        # A single catalog hit does not make a compound request a direct
        # lookup. Let incomplete multi-item requests use the uncovered/model
        # path instead of silently quoting only the first item.
        if len(named) == 1 and re.search(r"(?:和|及|以及|还有|、)", str(text or "")):
            known = str(named[0][1] or "")
            residual = str(text or "")
            if known:
                residual = residual.replace(known, "", 1)
            residual = re.sub(r"[\s，。！？；：？！、]+", "", residual)
            for filler in PRICE_ASK + GENERIC_PRICE_FILLER:
                residual = residual.replace(filler, "")
            residual = re.sub(r"(?:我想做|我要做|想做|要做|一共|总共|多少钱|多少费用|费用|价格)", "", residual)
            if len(residual) >= 2:
                return []
        if _has(text, DIRECT_TRIGGERS) or any(n in text for _, n, _, _ in named):
            return [(n, s, o) for _, n, s, o in named]
        bare = re.sub(r"[\s，。、！？；：（）()【】“”\"'0-9A-Za-z%*\-]+", "", text)
        if _has(text, PRICE_ASK) and len(bare) <= SHORT_QUERY_CHARS and len(named) == 1:
            _, n, s, o = named[0]
            return [(n, s, o)]
        return []


    def alias_targets(self, text):
        """从原话里认出「俗名」，返回 [(俗名, [收费项目 dict, ...]), ...]。

        2026-11-08 用户提的需求：「把一些专业项目的俗名提前导入数据库，一旦检索到对应关键词
        就直接检索到对应项目，省去一轮问答，也显得更智能」。
        数据在 knowledge/member3/fee_aliases.json（俗名 → 登记名），规则在 catalog 里：
        长词优先、一条俗名对应多条时如实给多条、原话里有「动态/增强」这类限定时不命中。
        """
        try:
            hits = catalog.get().fee_alias_lookup(text)
            if _hpv_vaccine_query(text):
                hits = [(label, [it for it in items if _hpv_vaccine_query(it["名称"])])
                        for label, items in hits]
                hits = [(label, items) for label, items in hits if items]
            return hits
        except Exception:
            return []

    def _short_named_price_query(self, text):
        """短句点名问价：≤20 字、含价格意图词、没在描述症状。

        「心脏彩超多少钱」属这一类；「我肚子疼检查多少钱」不算（在描述症状，该追问）。

        ★「补牙 / 洗牙 / 拔牙 / 种牙 / 体检」是**诊疗项目名**，不是症状。
        NEED_SYMPTOM 为了判断"有没有说就诊目的"收了「补/洗/拔/种/检/查」这些单字，
        直接拿来判"有没有说症状"会把「补牙多少钱」误判成症状问句，
        于是掉进「追问支付条件」的慢路径——实测 8.4 秒只回了一句
        「你好！让我们了解一下你的问题。你希望我以什么方式回答你？」，比不答还糟。
        """
        t = str(text or "").strip()
        if not t or len(t) > SHORT_QUERY_CHARS:
            return False
        if not any(w in t for w in PRICE_ASK):
            return False
        probe = t
        for w in ("补牙", "洗牙", "拔牙", "种牙", "植牙", "镶牙", "体检", "复查",
                  "检查", "化验", "拍片", "挂号"):
            probe = probe.replace(w, "")
        if any(w in probe for w in NEED_SYMPTOM):
            return False
        # 只有短、像项目名的剩余片段才允许进入 catalog_miss。
        # 人称、场景和动作词一旦残留，说明这是泛问费用，不能把半句塞进引号。
        blocked = ("我", "你", "他", "要", "带", "去", "来", "花", "那个", "这个",
                   "科室", "意思", "大概", "大约", "一趟", "看病", "就诊", "这次")
        # 「挂号要几钱」仍是点名挂号的短句问价。
        if "要几钱" in t and "挂号" in t:
            return True
        if any(w in probe for w in blocked):
            return False
        # 口语/俗称已在 alias 表中时，仍保留点名问价入口（例如「心脏彩超」）。
        try:
            if self.alias_targets(t):
                return True
        except Exception:
            pass
        return (len(probe) <= 6 or bool(re.search(r"[A-Za-z]{2,}|\d", probe)))

    def _generic_price_ask(self, text):
        """只是泛泛问价、没有点名任何项目（「想了解就诊费用」「看病大概多少钱」）。"""
        t = re.sub(r"[\s，。、！？；：（）()【】\"'“”%*\-]+", "", str(text or ""))
        t = re.sub(r"\d+", "", t)
        for w in sorted(GENERIC_PRICE_FILLER, key=len, reverse=True):
            t = t.replace(w, "")
        return len(t) < 2

    def rule_lookup(self, text):
        return self._run(text, rules_only=True)

    def run(self, user_text, pay_condition=None, force_plan=False, max_tokens=500):
        previous = self.context.last_question
        self._understood = False
        r = self._run_turn(user_text, pay_condition, force_plan, max_tokens)
        if comprehend._enabled():
            if not self._understood:
                self.context.last_discussion_key = ''
                self.context.repeat_n = 0
            self._avoid_duplicate(r, previous)
            # remember() may already have run in any of the routing branches.
            self.context.last_question = r.get('reply', '')
            if 'conversation' in r:
                r['conversation']['last_question'] = self.context.last_question
            if r.get('strategy', '').startswith('comprehend_'):
                self.context.last_ask_text = r['reply']
        return r

    def _run_turn(self, user_text, pay_condition=None, force_plan=False, max_tokens=500):
        user_text = (user_text or '').strip()
        if not user_text:
            raise ValueError('用户输入为空')
        # The frontend may send a mixed clinical/price turn to this endpoint.
        # Reuse the medical entry before ANY catalog, candidate or force-plan shortcut.
        from . import followup, intent_guard
        from .triage import TriageSession
        ts = getattr(self.context, "triage_session", None)
        self.context.observe(user_text)
        guard = intent_guard.check(user_text, context=self.context)
        protected = guard and (guard.get('urgent') or guard['category'] in ('injection', 'self_harm')
                               or guard['category'].startswith('boundary_'))
        if guard and guard['category'] == 'boundary_prescribe' and any(w in user_text for w in PRICE_ASK):
            # “换药多少钱” is the catalog dressing procedure, not a request
            # to change a prescription. Require the entire named alias to match.
            asked = procedure.strip_fillers(user_text)
            if any(asked == label for label, _ in self.alias_targets(user_text)):
                protected = False
        actual = followup.extract_patient_update(ts, user_text)
        immediate = any(f in config.RISK_IMMEDIATE for f in TriageSession.scan_risk(None, actual))
        if protected or immediate:
            ts = ts or TriageSession(context=self.context)
            return ts.chat(user_text)
        if guard and guard['category'] == 'cross_border' and not self._same_city_comparison(user_text):
            return self.context.remember(crossborder.result(guard['hit']), 'price')
        if crossborder.price_query(user_text) and not self._same_city_comparison(user_text):
            hit = crossborder.match(user_text, context=self.context) or crossborder.clarify_hit(user_text, self.context)
            return self.context.remember(crossborder.result(hit), 'price')
        if _hpv_vaccine_query(user_text):
            # 新的疫苗询价优先于旧轮候选、问诊小结和强制模型方案。
            r = self._run(user_text, pay_condition, force_plan, max_tokens, rules_only=True)
            if r is not None:
                return self.context.remember(r, 'price')
        if ts is not None and ts.summary is not None and not force_plan and not self._discussion(user_text):
            # 从旧客户端价格接口进入，也使用同一段问诊历史。
            return ts.chat(user_text)
        # Deterministic planner checks must not be re-routed by prior context.
        r = None if force_plan else (self.rule_lookup(user_text) if self._discussion(user_text)
                                    else self.context.resolve(user_text, self) or self.rule_lookup(user_text))
        if r is None and self.context.turns and not force_plan:
            label, status, elapsed = self.context.classify(user_text)
            r = self.context.apply_label(label, user_text, self)
            if label == 'symptom':
                from .triage import TriageSession
                ts = getattr(self.context, 'triage_session', None)
                if ts is None:
                    ts = TriageSession(context=self.context)
                    self.context.triage_session = ts
                r = ts._chat(user_text, allow_unknown_model=False)
            r = r or dict(phase='ask', reply=_ask_price_line(missing_info(user_text)),
                          strategy='ctx_model_other', elapsed_sec=0.0, attempts=0)
            r.update(model_called=status != 'busy', model_label=label,
                     model_status=status, elapsed_sec=elapsed)
            r['strategy'] = 'ctx_model_' + (label or status) + ':' + r['strategy']
        if r is None:
            r = self._run(user_text, pay_condition, force_plan, max_tokens)
        if config.COMPREHEND_ENABLED and os.environ.get('HFA_COMPREHEND', '1') != '0' and r.get('bill'):
            keys = {(row.get('本地项目名称') or row['项目'], row.get('小计下限'))
                    for row in r['bill'].get('明细', [])}
            if keys and keys.issubset(self.quoted_keys) and not force_plan:
                r = self._understand(user_text, [(k[0], '', '') for k in keys])
            else:
                self.quoted_keys.update(keys)
        return self.context.remember(r, 'triage' if r.get('model_label') == 'symptom' else 'price')

    def _run(self, user_text, pay_condition=None, force_plan=False, max_tokens=500, rules_only=False):
        """一次价格估算。

        返回 dict:
          {"phase":"ask"|"plan",
           "reply":文本, "plan": 模型给的项目清单, "bill": 后端汇总结果,
           "json_ok":bool, "strategy":str, "elapsed_sec":float, "attempts":int,
           "kb_hits":[科室条目], "context":{上下文用量}}
        """
        user_text = (user_text or "").strip()
        if not user_text:
            raise ValueError("用户输入为空")

        # Current source has catalog lookup BEFORE the symptom-only gate (line 615
        # in the original). Check narrowly matched cross-border fees here so that
        # both catalog_miss and symptom_price_hint cannot swallow a named disease.
        hit = crossborder.match(user_text, context=self.context)
        if hit and hit['kind'] in ('费用', 'clarify', 'scope') and not self._same_city_comparison(user_text):
            return crossborder.result(hit)
        if crossborder.price_query(user_text) and not self._same_city_comparison(user_text):
            # Fail closed even when the local reference data cannot be loaded.
            return crossborder.result(crossborder.clarify_hit(user_text, self.context))

        if (_hpv_vaccine_query(user_text) and not self.named_items(user_text)
                and not self.alias_targets(user_text)):
            return _hpv_vaccine_uncovered()

        # ---- 直接查目录：不再追问支付条件，也不调模型（查目录不需要模型推理）----
        direct = self.direct_targets(user_text)
        if not force_plan and direct and not comprehend.is_bare_lookup(user_text, direct):
            return self._understand(user_text, direct, repeat=self._discussion(user_text))
        if not force_plan and self._discussion(user_text):
            return self._understand(user_text, direct, repeat=True)
        # The explicit extraction action selects a real removal item, not irrigation.
        if (not force_plan and config.COMPREHEND_ENABLED
                and os.environ.get('HFA_COMPREHEND', '1') != '0'
                and re.fullmatch(r'拔智齿(?:要)?多少钱[？?]?', user_text)):
            items = [it for it in catalog.get().fees if '智齿' in it['名称'] and '拔除' in it['名称']]
            if items:
                # Alternative procedures are not additive. Quote their true range.
                options = [dict(项目名称=it['名称'], 数量=1, 是否必需='备选', 备注='按实际牙位及难度选用，不累加')
                           for it in items]
                bill = fee_table.aggregate(options, self.table, self.drugs)
                bill['合计'].update(下限=min(it['价格'] for it in items), 上限=max(it['价格'] for it in items))
                reply = '智齿拔除按牙位和难度分别计价，以下是备选项目，不是全部都要做，也不累加：\n'
                reply += '\n'.join(procedure.price_line(it) for it in items)
                reply += '\n单颗拔除目录价范围为%s~%s元，具体采用哪项需由面诊确认，实际结算以收费处为准。' % (
                    _fmt(bill['合计']['下限']), _fmt(bill['合计']['上限']))
                return dict(phase='plan', reply=reply, plan=options, plan_raw_json_ok=True, bill=bill,
                            json_ok=True, candidates=items, strategy='catalog_extraction_options',
                            elapsed_sec=0.0, attempts=0, low_confidence=True, kb_hits=[], context={}, missing=[])
        if direct:
            plan_items = []
            for name, spec, origin in direct:
                note = ""
                if spec:
                    note += "规格 %s" % spec
                if origin:
                    note += ("；" if note else "") + "产地 %s" % origin
                plan_items.append({"项目名称": name, "数量": 1, "是否必需": "必需",
                                   "备注": note or "用户直接点名查询目录"})
            bill = fee_table.aggregate(plan_items, self.table, self.drugs)
            if bill["合计"]["覆盖项目数"] == 0:
                return _catalog_uncovered(bill, "catalog_direct_lookup")
            reply = _render_bill(bill, True)
            return {
                "phase": "plan",
                "reply": reply,
                "plan": plan_items,
                "plan_raw_json_ok": True,
                "bill": bill,
                "json_ok": True,
                "candidates": _named_fee_items(user_text, max_hits=3),
                "strategy": "catalog_direct_lookup",
                "elapsed_sec": 0.0,
                "attempts": 0,
                "low_confidence": _low_conf(bill, plan_items),
                "kb_hits": [], "context": {}, "missing": [],
            }

        named = self.named_items(user_text)

        # ---- 泛泛问价（没点名任何项目）：讲清计价方式，绝不编价格 ----
        # 必须排在 catalog_miss 之前：两条都是「查不到项目名」，但原因完全不同——
        #   泛泛问价 = 用户根本没给项目，该问「你要查哪一项」；
        #   catalog_miss = 用户给了项目名但收费目录没有，该说「没有登记这个名字」。
        if self._generic_price_ask(user_text) and not named:
            return {
                "phase": "ask",
                "reply": GENERIC_PRICE_REPLY,
                "plan": None, "bill": None, "json_ok": False,
                "strategy": "catalog_generic_guide", "elapsed_sec": 0.0, "attempts": 0,
                "low_confidence": False,
                "kb_hits": [], "context": {}, "missing": [],
            }

        # ---- 俗名直查：口语名 → 目录登记名（省掉「查不到 → 再问一轮」）----
        # 2026-11-08 用户提的：「把专业项目的俗名提前导入数据库，检索到关键词就直接检索到对应项目」。
        # 目录登记的是「血常规-五分类」「常规心电图检查费」「彩色多普勒超声检查（心脏）」这类规范名，
        # 患者说的是「血常规」「心电图」「心脏彩超」，字面对不上就永远查不到。这一层做翻译。
        # 一条俗名对应一项 → 直接列价给合计；对应多项 → 把带价格的候选列出来让他挑（绝不求和）。
        if not named:
            hits = self.alias_targets(user_text)
            if hits:
                label, alias_items = hits[0]
                if len(alias_items) == 1:
                    one = [{"项目名称": alias_items[0]["名称"], "数量": 1,
                            "是否必需": "必需", "备注": "俗称「%s」" % label}]
                    bill = fee_table.aggregate(one, self.table, self.drugs)
                    if bill["合计"]["覆盖项目数"] >= 1:
                        return {
                            "phase": "plan",
                            "reply": _render_bill(bill, True),
                            "plan": one,
                            "plan_raw_json_ok": True,
                            "bill": bill,
                            "json_ok": True,
                            "candidates": alias_items,
                            "strategy": "catalog_alias_direct",
                            "elapsed_sec": 0.0, "attempts": 0,
                            "low_confidence": _low_conf(bill, one),
                            "kb_hits": [], "context": {}, "missing": [],
                        }
                else:
                    lines = ["【「%s」在收费目录里对应这几项】" % label]
                    for it in alias_items:
                        lines.append(procedure.price_line(it))
                    lines += ["",
                              "要的是哪一项？告诉我名称，我列价并给合计。"]
                    return {
                        "phase": "ask",
                        "reply": "\n".join(lines),
                        "plan": None, "bill": None, "json_ok": False,
                        "candidates": alias_items,
                        "strategy": "catalog_alias_pick", "elapsed_sec": 0.0, "attempts": 0,
                        "low_confidence": False,
                        "kb_hits": [], "context": {}, "missing": [],
                    }

        # ---- 说的是某一类诊疗项目（检查/治疗/手术），但目录里没点到具体条目 ----
        # 2026-11-07 用户实测：「我想做飞秒要多少钱」被回成
        # 「收费目录里没有直接叫「我想做飞秒要」的项目」——一句残句；
        # 「飞秒」则被当成症状走初诊。两处都是没认出「这是诊疗项目」。
        # 这里先说清这是哪一类项目、该看哪个科，再谈价格；0 秒、不调模型。
        # 刻意放在 named_items 之后：像「补牙多少钱」这种已经点到目录条目的，
        # 仍然走上面的目录直查，能给出合计，不能被这条截走。
        if not named and not (self._short_named_price_query(user_text) and any(w in user_text for w in PRICE_ASK)):
            proc_items = []
            proc = procedure.reply_for(user_text, candidates=proc_items)
            if proc:
                return {
                    "phase": "ask",
                    "reply": proc,
                    "plan": None, "bill": None, "json_ok": False,
                    "candidates": proc_items,
                    "strategy": "procedure_lookup", "elapsed_sec": 0.0, "attempts": 0,
                    "low_confidence": False,
                    "kb_hits": [], "context": {}, "missing": [],
                }

        # ---- 只说了症状就问价（「我肚子疼检查要多少钱」）：先问清情况，再谈钱 ----
        # 2026-11-08 用户反馈「b4的回答有点驴唇不对马嘴」时的实际答复是
        # 「这几项收费目录里都没有登记价格…可以说得更具体一些（部位、颗数、单侧还是双侧）」
        # —— 对着「肚子疼」问「颗数」，因为那句零覆盖兜底是照口腔科场景写的。
        # 真正的毛病在更前面：症状本身决定不了项目，项目决定不了价格，
        # 却把「肚子疼」直接丢给模型编一份检查清单，编出来的项目一个都不在目录里。
        # 现在这条路走不到模型：0 秒请用户补三句，并说清补齐后能给什么。
        if not named and symptom_only(user_text):
            return {
                "phase": "ask",
                "reply": _symptom_price_ask(user_text),
                "plan": None, "bill": None, "json_ok": False,
                "strategy": "symptom_price_hint", "elapsed_sec": 0.0, "attempts": 0,
                "low_confidence": False,
                "kb_hits": [], "context": {}, "missing": [],
            }

        # ---- 短句点名问价、但目录里一个项目名都没点到 ----
        # 实测「心脏彩超多少钱」被反问「请告诉我你的主要症状」，还夹带模型编的开场白：
        # 用户已经点名了项目，缺的不是症状而是「收费目录没有这个叫法」这个事实。
        # 所以这里直接如实说没查到，并把名称最接近的几条（登记名称+价格，
        # 不印项目编码）列出来请用户确认——不编价，也不假装知道。
        if self._short_named_price_query(user_text) and not named:
            near = catalog.get().fee_candidates_loose(user_text, top_k=3)
            # 引号里别把「多少钱」也带进去，也别留下剥剩的半截「要」——
            # 用 procedure.strip_fillers 先剥干净，剥空了就退回原话。
            asked = procedure.strip_fillers(user_text) or user_text.strip()
            # 措辞统一成「收费目录里没有登记叫 X 的项目」。两种情形边界很模糊，
            # 所以不能替用户下判断：
            #   「补牙」是统称（在册的是 3M树脂补牙（Z250）这类），说"没有叫这个的项目"没错；
            #   「心脏彩超」是个正当叫法（在册的是 彩色多普勒超声检查（心脏）），
            #   这时说"你说的不是完整项目名"就是在指责用户。
            if near:
                lines = ["【收费目录里没有登记叫「%s」的项目】" % asked,
                         "可能是叫法不一样。目录里名称接近、有明确价格的有："]
                for it in near:
                    lines.append(procedure.price_line(it))
                lines.append("")
                lines.append("要说的是其中哪一项？直接把名称告诉我，我列价并给合计。")
            else:
                lines = ["【收费目录里没有登记叫「%s」的项目】" % asked,
                         "这种情况通常是两种原因：这项检查/治疗这份目录里没收，"
                         "或者目录里用的是另一个规范名称。",
                         "",
                         "你可以：换个说法再问一次；或者说说哪里不舒服、想做什么检查，"
                         "我帮你判断该看哪个科、大概会做哪些项目。"]
            return {
                "phase": "ask",
                "reply": "\n".join(lines),
                "plan": None, "bill": None, "json_ok": False,
                "candidates": near,
                "strategy": "catalog_miss", "elapsed_sec": 0.0, "attempts": 0,
                "low_confidence": True,
                "kb_hits": [], "context": {}, "missing": [],
            }

        if rules_only:
            return None

        miss = missing_info(user_text)
        if pay_condition:
            miss = [m for m in miss if "支付条件" not in m]
        kb_rows = kb.retrieve_department(user_text, top_k=3)
        kb_text = kb.format_department_kb(kb_rows)
        fee_catalog = self.table.catalog_text(query=user_text)
        ctx = prompt_builder.context_budget_report(config.PROMPT_PRICE, kb_text + fee_catalog)

        # 信息不足且没强制 → 先追问（**规则拼句，不调模型**）
        # 原来这里交给模型做「自然对话追问」，实测 5~9 秒换回来的是一句
        # 「你好！让我们了解一下你的问题。你希望我以什么方式回答你？」——比不问还差，
        # 而且费用链路本来就知道缺哪两项（症状/项目、支付条件），没必要让模型猜。
        if miss and not force_plan:
            if config.COMPREHEND_ENABLED and os.environ.get('HFA_COMPREHEND', '1') != '0':
                n = getattr(self.context, 'price_ask_count', 0) + 1
                self.context.price_ask_count = n
                if n >= 2:
                    r = self._understand(user_text)
                    if n >= 3:
                        r['reply'] = '说得具体点我就能查。可以直接这样问：「洗牙多少钱」或「心脏彩超多少钱」。'
                    elif r['low_confidence']:
                        r['reply'] = '先给一个具体检查或治疗的名称，就能查到对应目录价。支付方式可以随后再核实。'
                    self.context.last_ask_text = r['reply']
                    return r
                self.context.last_ask_text = _ask_price_line(miss)
            return {
                "phase": "ask",
                "reply": _ask_price_line(miss),
                "plan": None, "bill": None, "json_ok": False,
                "strategy": "rule_ask", "elapsed_sec": 0.0,
                "attempts": 0, "kb_hits": [], "context": {},
                "missing": miss, "low_confidence": False,
            }

        system = prompt_builder.build_price_prompt(kb_text=kb_text, strict_json=True,
                                                   fee_catalog=fee_catalog)
        # 7B 模型同一输入两次跑出来的项目清单会不一样（实测同一条「补牙」问句，
        # 一次给 3 项、一次只给 1 项），所以这条链路把温度压到 0.15 求稳定。
        content, meta = llm_client.chat_with_system(
            system, user_text, max_tokens=max_tokens, temperature=0.15,
            assistant_prefix=config.LLM_JSON_PREFILL_PRICE)
        parsed = json_extract.parse_json(content, required_keys=["项目清单"])

        strategy_suffix = ""
        if not parsed["ok"]:
            retry_system = prompt_builder.build_retry_prompt(system)
            content2, meta2 = llm_client.chat_with_system(
                retry_system, user_text, max_tokens=max_tokens,
                assistant_prefix=config.LLM_JSON_PREFILL_PRICE_RETRY)
            parsed = json_extract.parse_json(content2, required_keys=["项目清单"])
            content = content2
            meta = {"elapsed_sec": meta["elapsed_sec"] + meta2["elapsed_sec"],
                    "attempts": meta["attempts"] + meta2["attempts"]}
            strategy_suffix = " + json_retry(prefill)"
        else:
            strategy_suffix = " + prefill"

        if parsed["ok"]:
            plan_items = _as_item_list(parsed["data"].get("项目清单"))
            strategy = parsed["strategy"] + strategy_suffix
        else:
            # JSON 彻底失败 → 从文本里兜底抽项目名（价格一律丢弃）
            plan_items = json_extract.plan_from_free_text(content)
            strategy = "free_text_fallback" + strategy_suffix

        # 最后一道兜底：正向抽取一个都没抽到，就反向扫费用表词表
        # 实测模型常无视格式要求，直接写一段话把项目名念出来（「做心电图和心脏彩超」），
        # 这时正向解析全灭，但反向扫词表一定命中。
        if not plan_items:
            scanned = self.table.scan_text(content)
            if scanned:
                plan_items = scanned
                strategy = "reverse_catalog_scan" + strategy_suffix

        bill = fee_table.aggregate(plan_items, self.table, self.drugs)
        if bill["合计"]["覆盖项目数"] == 0:
            return _catalog_uncovered(bill, strategy, meta)
        reply = _render_bill(bill, parsed["ok"] or bool(plan_items))

        return {
            "phase": "plan",
            "reply": reply,
            "plan": plan_items,
            "plan_raw_json_ok": parsed["ok"],
            "bill": bill,
            "json_ok": parsed["ok"],
            "strategy": strategy,
            "elapsed_sec": meta["elapsed_sec"],
            "attempts": meta["attempts"],
            "low_confidence": _low_conf(bill, plan_items),
            "kb_hits": kb_rows,
            "context": ctx,
            "missing": miss,
        }


def _catalog_uncovered(bill, strategy, meta=None):
    """零覆盖不是免费账单：停止清单交付，明确要求核对项目。

    这句话原本写的是「可以说得更具体一些（部位、颗数、单侧还是双侧）」——
    那套说法只对口腔科成立。实测「我肚子疼检查要多少钱」也走到这里，
    于是对着一个肚子的主诉问「颗数」，被用户当场指出驴唇不对马嘴。
    现在改成不预设科室的问法。
    """
    meta = meta or {}
    return {
        "phase": "ask",
        "reply": "这几项收费目录里都没有登记价格，不能据此估算。"
                 "可以说得更具体一些：是身体的哪个部位、要做哪几项检查，我再查一遍。",
        "plan": None, "bill": None, "json_ok": False,
        "strategy": strategy + " + catalog_uncovered",
        "elapsed_sec": meta.get("elapsed_sec", 0.0), "attempts": meta.get("attempts", 0),
        "low_confidence": True, "kb_hits": [], "context": {}, "missing": [],
    }


def _as_item_list(raw):
    """把模型给的"项目清单"规整成统一结构，兼容各种畸形输出。"""
    out = []
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return out
    for it in raw:
        if isinstance(it, str):
            out.append({"项目名称": it.strip(), "数量": 1, "是否必需": "", "备注": ""})
            continue
        if not isinstance(it, dict):
            continue
        name = it.get("项目名称") or it.get("项目") or it.get("名称") or it.get("item") or ""
        name = str(name).strip()
        if not name:
            continue
        qty = it.get("数量", 1)
        try:
            qty = max(1, int(re.sub(r"[^\d]", "", str(qty)) or 1))
        except Exception:
            qty = 1
        out.append({
            "项目名称": name,
            "数量": qty,
            "是否必需": str(it.get("是否必需", it.get("必要性", "")) or ""),
            "备注": str(it.get("备注", it.get("说明", "")) or ""),
        })
    return out


def _low_conf(bill, plan_items):
    """前端字段 low_confidence：明细不完整或有歧义时为真（显示偏差说明，不当报错）。"""
    if not bill:
        return True
    t = bill.get("合计") or {}
    n = len(plan_items or [])
    if t.get("覆盖项目数", 0) == 0:
        return True
    if t.get("未命中项目数", 0) > 0 or t.get("多候选项目数", 0) > 0 or t.get("待确认项目数", 0) > 0:
        return True
    # 明细里有「模糊匹配」出来的项目 → 那个项目名不是用户说的名字，必须算低置信
    for row in (bill.get("明细") or []):
        if "模糊匹配" in str(row.get("匹配方式") or ""):
            return True
    return t.get("覆盖项目数", 0) < n


def _match_note(row):
    """明细行末尾那句「需要留意」的短注。精确命中返回空串——没话说就别占地方。

    2026-11-08 用户反馈「不需要展示匹配精确程度」后重写：原来多候选那支会印出
    「（有 3 档，按区间估算）」——档位数是系统在目录里比对出的内部计数，
    患者看到只会在意「为什么是三档」。现在只说人话：这项按档位计价、这里是区间；
    名称不完全一致的，提醒可以到收费处核对。
    """
    st = str(row.get("状态") or "")
    how = str(row.get("匹配方式") or "")
    if "待确认" in st:
        return "（目录价待确认）"
    if "多候选" in st:
        return "（这项按档位计价，这里是区间）"
    if "模糊" in how:
        return "（名称不完全一致，可在收费处核对）"
    return ""


def _render_bill(bill, has_plan):
    if not has_plan:
        # 原来这里是「…我再帮你估算。」——末尾挂一句主动揽活，2026-11-08 按用户口径删掉。
        return "暂时没能整理出费用项目。请把就诊目的说得更具体一些（例如“补两颗牙”“查胸闷”）。"
    lines = ["【费用明细】"]
    for r in bill["明细"]:
        if r.get("小计下限") is not None:
            unit = ("元/%s" % r["单位"]) if r.get("单位") else "元"
            name = r.get("本地项目名称") or r["项目"]
            # 0 元一律写「目录价待确认」：0 是还没定价，不是免费。
            zero = not r.get("小计下限") and not r.get("小计上限")
            if zero:
                lines.append("· %s ×%d　目录价待确认（未计入合计）" % (name, r["数量"]))
                continue
            # 原来这里印的是「（匹配：精确名称，已匹配本地数据）」——「匹配方式」
            # 「状态」都是内部字段名，患者既看不懂也用不上，只会让答复像后台界面
            # （2026-11-08 用户反馈「为什么要把编号展示给用户看」时一并清掉的同类问题）。
            # 现在只在真的需要留意时加一句短注；精确命中什么都不加。
            head = "· %s ×%d　%s~%s %s%s" % (
                name, r["数量"], _fmt(r["小计下限"]), _fmt(r["小计上限"]),
                unit, _match_note(r))
            lines.append(head)
            for c in (r.get("候选") or [])[:8]:
                if "规格" in c:
                    lines.append("　候选：%s｜规格 %s｜产地 %s｜%s 元/%s"
                                 % (c["名称"], c["规格"], c.get("产地") or "未标注",
                                    _fmt(c["单价"]), c.get("单位") or ""))
                else:
                    lines.append("　候选：%s｜%s 元/%s"
                                 % (c["名称"], _fmt(c["价格"]), c.get("单位") or ""))
        else:
            lines.append("· %s ×%d　暂无本地数据（未计入合计）" % (r["项目"], r["数量"]))
    t = bill["合计"]
    if t["覆盖项目数"] > 0:
        lines.append("")
        # 「（覆盖 3 个项目，单位人民币）」原来的说法把「系统匹配上了几项」摆到台面上，
        # 那是数据质量指标（2026-11-08 用户反馈「不需要展示匹配精确程度」）。
        # 改成「按上面 N 项加总」——讲的是这笔合计怎么来的，不是系统匹配得怎么样。
        lines.append("【费用合计】约 %s ~ %s 元（按上面 %d 项加总，单位人民币）"
                     % (_fmt(t["下限"]), _fmt(t["上限"]), t["覆盖项目数"]))
    for n in bill["提示"]:
        lines.append("· " + n)
    return "\n".join(lines)


def _fmt(v):
    if v is None:
        return "-"
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    # 药品单价常有 4 位小数（0.075 / 1.0589 / 1.6125），用 2 位会把 0.075 显示成 0.07
    return ("%.4f" % v).rstrip("0").rstrip(".")
