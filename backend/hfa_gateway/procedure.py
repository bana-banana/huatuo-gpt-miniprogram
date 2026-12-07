# -*- coding: utf-8 -*-
"""诊疗项目（检查 / 治疗 / 手术）的口语名 → 科室 + 目录候选。

为什么要有这个模块（2026-11-07，用户反馈原话）：
    「在我输入飞秒之后它直接给我当成症状描述评估了」
    「在问到信息库里没有的数据时应该换一个专业的回答方式 这样显得太不完善了」

    实测复现：
      · 单独发「飞秒」→ 初诊链路回「请问主要是哪里不舒服？」（用户截图里更糟，
        因为前端第 3 轮起会强制出小结，于是变成「常规门诊即可 / 内科」）；
      · 发「我想做飞秒要多少钱」→ 价格链路把整句塞进引号，回
        「收费目录里没有直接叫「我想做飞秒要」的项目」——一句残句。

这里做三件克制的事：
    1. 认出「这句话说的是某一类诊疗项目」，而不是在描述症状；
    2. 收费目录里**真的登记了这几个字**的条目就列出来（登记名称 + 价格；
       **不印项目编码**——那是医院内部物价编号，患者看挂号单也用不上）；
    3. 列不出来就说清是哪一步没有——这个科在不在医院的科室目录里、收费目录里有没有
       相关条目——并给一条走得通的路，而不是把用户原话原样念一遍。

候选只认「整词包含」，不认单字。这是 2026-11-07 实测定下的规矩：
    第一版按价格升序取前三条 → 问「拔牙」列的是牙胶尖 / 一次性口腔器械盒 / 新冠核酸试剂盒；
    第二版按「关键词命中」取 → 问「双眼皮」列的是射频电疗 / 激光疗法 / 美容义齿。
    两版都让系统显得很随便。现在改成：候选名称必须包含用户说法里一段足够长的字
    （两个字就够的「拔牙」按两字算，「近视手术」这种四字词就要求三字），
    再从命中的条目里挑最像的三条。
"""
import re

# 每个主题：label 给用户看的科别；hint 补充说明；depts 是科室目录里可能出现的写法；
# words 是用户会打的口语词（小写，匹配时长词优先）。
TOPICS = (
    {
        "key": "ophthalmology",
        "label": "眼科",
        "hints": {"飞秒": "（近视矫正手术）", "半飞秒": "（近视矫正手术）",
                  "全飞秒": "（近视矫正手术）", "准分子": "（近视矫正手术）",
                  "近视手术": "（近视矫正手术）", "激光近视": "（近视矫正手术）",
                  "激光矫正": "（近视矫正手术）", "近视眼手术": "（近视矫正手术）",
                  "icl": "（近视矫正手术）", "近视矫正": "（近视矫正手术）"},
        "depts": ("眼科", "眼科中心", "眼视光科"),
        "words": ("飞秒", "半飞秒", "全飞秒", "准分子", "近视手术", "激光近视", "激光矫正",
                  "近视眼手术", "icl", "白内障", "青光眼", "眼底", "验光", "配镜",
                  "角膜", "斜视", "弱视", "视网膜", "近视矫正"),
    },
    {
        "key": "endoscopy",
        "label": "消化内科",
        "depts": ("内科", "消化内科", "内镜中心"),
        "words": ("胃镜", "肠镜", "胃肠镜", "结肠镜", "胶囊内镜", "胃镜检查", "肠镜检查",
                  "无痛胃镜", "无痛肠镜"),
    },
    {
        "key": "imaging",
        "label": "医学影像",
        "depts": ("放射科", "医学影像科", "超声科（四维彩超）", "超声科"),
        "words": ("ct", "核磁", "磁共振", "b超", "彩超", "dr", "拍片", "x光", "胸片",
                  "ct检查", "四维彩超", "影像检查"),
    },
    {
        "key": "dental",
        "label": "口腔科",
        "depts": ("口腔科", "口腔"),
        "words": ("拔牙", "补牙", "洗牙", "种植牙", "种牙", "镶牙", "正畸", "牙套",
                  "根管", "根管治疗", "烤瓷牙", "全瓷牙", "智齿", "蛀牙", "窝沟封闭",
                  "牙冠"),
    },
    {
        "key": "aesthetic",
        "label": "医疗美容",
        "depts": ("医疗美容", "医美科", "整形外科"),
        "words": ("双眼皮", "隆鼻", "祛斑", "点阵", "热玛吉", "水光针", "玻尿酸",
                  "光子嫩肤", "埋线", "瘦脸", "抽脂", "隆胸", "祛痣", "纹眉", "抗衰"),
    },
    {
        "key": "tcm",
        "label": "中医科",
        "depts": ("中医科", "中医"),
        "words": ("针灸", "推拿", "拔罐", "艾灸", "正骨", "刮痧", "中药", "理疗"),
    },
    {
        "key": "obstetrics",
        "label": "妇产科",
        "depts": ("产科", "妇科", "妇产科"),
        "words": ("人流", "无痛人流", "剖腹产", "剖宫产", "顺产", "产检", "引产",
                  "上环", "取环", "四维"),
    },
    {
        "key": "ent",
        "label": "耳鼻喉科",
        "depts": ("耳鼻喉科", "耳鼻咽喉科"),
        "words": ("喉镜", "鼻内镜", "耳内镜", "鼻窦镜", "听力检查", "纯音测听",
                  "扁桃体", "腺样体", "鼻息肉"),
    },
    {
        "key": "checkup",
        "label": "体检科",
        "depts": ("体检科", "健康管理中心"),
        "words": ("体检", "入职体检", "健康证", "两癌筛查", "全身检查"),
    },
)

# 「说得再具体些」的填充词：剥掉之后如果只剩下项目词，说明这句话就是在问这个项目。
_FILLERS = (
    "请问", "請問", "麻烦", "麻煩", "帮我", "幫我", "帮忙", "幫忙", "我想了解", "想了解",
    "我想问", "我想問", "我想知道", "想知道", "我想", "我要", "打算", "准备", "準備",
    "了解", "咨询", "諮詢", "问一下", "問一下", "问", "問", "查一下", "查查", "查",
    "做个", "做一次", "做", "测", "測", "看", "大概", "大约", "一般", "通常", "的价格",
    "的价钱", "多少钱", "多少錢", "要多少", "几钱", "什么价", "價格", "价格",
    "价钱", "價錢", "费用", "費用", "收费", "收費", "单价", "單價", "花多少", "贵不贵",
    "貴不貴", "贵吗", "貴嗎", "一项", "一次", "的话", "的话呢",
    # 「要」放最后：前面的长词先命中，剩下的光杆「要」（「…要多少钱」剥完的残尾）再剥掉。
    # 后面几个单字是程度副词/语气词——「挂号很贵吗」剥掉「贵吗」会剩「挂号很」，
    # 不把「很」「挺」「太」剥掉，界面上就会出现「没有登记叫「挂号很」的项目」这种残句。
    "要", "很", "挺", "太", "好", "也", "都", "就", "还",
    "吧", "呢", "啊", "吗", "嘛", "呀", "哦", "呐", "欸",
)

# 出现这些词，说明用户在问「要不要紧 / 该怎么办 / 在哪 / 痛不痛」，
# 不是单纯问这个项目本身：不拦，交给问诊或正常对话。
_NOT_A_QUERY = ("怎么办", "怎麼辦", "怎么了", "為什麼", "为什么", "能不能", "可不可以",
                "要不要紧", "严重", "嚴重", "要紧吗", "安全吗", "安全嗎", "有用吗",
                "有效吗", "会不会", "會不會", "担心", "擔心", "适合", "適合",
                "在哪", "哪里", "哪裡", "地址", "怎么走", "怎麼走", "几点", "幾點",
                "电话", "電話", "预约", "預約", "挂号", "掛號",
                "痛不痛", "疼不疼", "痛吗", "疼吗", "多久")

# 耗材 / 试剂 / 小件：它们是实体的东西，不是「做一项什么」。
_MATERIAL_HINTS = ("一次性", "试剂", "针头", "针管", "注射器", "注射针", "纱布", "棉",
                   "手套", "口罩", "耗材", "胶片", "试纸", "消毒", "酒精", "碘伏",
                   "敷料", "缝线", "吸唾", "牙胶", "器械", "包布", "纸巾", "记号笔",
                   "贴膜", "导管", "导丝", "电极", "采样", "护垫")

_PUNCT = re.compile(r"[\s\.,!?;:'\"`~@#$%^&*()\[\]{}<>/\\|\-_+=，。、！？；：（）【】《》…·—"
                    r"\"'“”‘’]+")
_ASCII_WORD = re.compile(r"^[a-z0-9]+$")


def normalize(text):
    """去标点空白、大小写归一（繁简归一交给调用方，避免与 triage 循环依赖）。"""
    return _PUNCT.sub("", str(text or "")).lower()


def strip_fillers(text):
    """把「我想做飞秒要多少钱」剥成「飞秒」。剥完为空就返回空串。

    每次只剥「剥完还剩至少 2 个字」的那一刀：否则「检查一下多少钱」会被
    「查一下」剥成光棍一个「检」，界面上就成了一句残话。
    """
    t = normalize(text)
    changed = True
    while changed and len(t) > 2:
        changed = False
        for f in _FILLERS:
            if t.startswith(f) and len(t) - len(f) >= 2:
                t = t[len(f):]
                changed = True
                break
            if t.endswith(f) and len(t) - len(f) >= 2:
                t = t[:-len(f)]
                changed = True
                break
    return t


def match(text):
    """认出「这句话在说某一类诊疗项目」。返回 (命中的词, 主题dict) 或 None。

    刻意只认短句：整句超过 14 个字、或剥掉填充词后超过 10 个字，
    说明用户在讲一件事（「今天去医院拍了个片子顺便问下」），那不该被当成问项目。
    """
    raw = normalize(text)
    if not raw or len(raw) > 14:
        return None
    if any(b in raw for b in _NOT_A_QUERY):
        return None
    core = strip_fillers(raw)
    if not core or len(core) > 10:
        return None
    # 全局长词优先：「四维彩超」不能先被「彩超」截走
    pairs = [(w, topic) for topic in TOPICS for w in topic["words"]]
    for w, topic in sorted(pairs, key=lambda x: len(x[0]), reverse=True):
        if w in core:
            return (w, topic)
    return None


def _need_len(word):
    """候选名称至少要和用户说法共享几个字。

    两个字的口语词（拔牙）要求共享 2 个字；三个字（双眼皮）要求 2 个；
    四个字以上（近视手术）要求 3 个——否则「手术」两个字会把全院所有手术项目捞上来。
    纯英文/数字词（ct、dr）要求整词出现。
    """
    if _ASCII_WORD.match(word):
        return len(word)
    return 2 if len(word) <= 3 else max(2, len(word) - 1)


def _fragments(word):
    n = _need_len(word)
    if n >= len(word):
        return [word]
    return sorted({word[i:i + n] for i in range(len(word) - n + 1)})


def scan_catalog(cat, matched_word, max_items=3):
    """在收费目录里找**名称包含用户说法里一段够长的字**、且有明确价格的条目。"""
    word = (matched_word or "").lower()
    if len(word) < 2:
        return []
    frags = _fragments(word)
    hits = []
    seen = set()
    for it in cat.fees:
        name = it.get("名称") or ""
        if not name or name in seen:
            continue
        low = name.lower()
        if not any(f in low for f in frags):
            continue
        if any(m in low for m in _MATERIAL_HINTS):
            continue
        try:
            price = float(it.get("价格") or 0)
        except (TypeError, ValueError):
            price = 0.0
        if price <= 0:            # 0 元 = 待确认，不能当价格给用户看
            continue
        seen.add(name)
        score = 5.0 if word in low else 0.0
        score += 3.0 if low.startswith(frags[0]) else 0.0
        score -= len(name) * 0.05
        hits.append((score, price, name, it))
    hits.sort(key=lambda x: (-x[0], x[1], x[2]))
    return [it for _s, _p, _n, it in hits[:max_items]]


def _near_items(cat, word, max_items=3):
    """目录里名字最接近的几条（模糊匹配），剔除耗材与 0 元项。"""
    try:
        rows = cat.fee_candidates_loose(word, top_k=max_items * 3)
    except Exception:
        return []
    out = []
    for it in rows:
        name = it.get("名称") or ""
        if not name or any(m in name for m in _MATERIAL_HINTS):
            continue
        try:
            price = float(it.get("价格") or 0)
        except (TypeError, ValueError):
            price = 0.0
        if price <= 0:
            continue
        out.append(it)
        if len(out) >= max_items:
            break
    return out


def department_of(cat, names):
    """科室目录里真实存在的那科（整行）；没有就返回 None。"""
    target = set(names)
    for d in getattr(cat, "departments", []) or []:
        nm = (d.get("科室名称") or "").strip()
        if not nm:
            continue
        if nm in target:
            return d
        for t in names:
            if len(t) >= 2 and nm.startswith(t):
                return d
    return None


def _fmt(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "?"
    return ("%d" % v) if abs(v - round(v)) < 0.005 else ("%.2f" % v)


def _unit(u):
    u = (u or "").strip()
    return u if u and u not in ("无", "项") else "次"


def price_line(it):
    """一行「· 项目名｜价格」——**不写项目编码**。

    编码（25031005510 这种）是医院内部的物价编号，患者看挂号单也用不上，
    摆进答复只会让它像内部系统（2026-11-08 用户反馈「为什么要把编号展示给用户看」）。
    编码仍保留在接口 JSON 里，供前端或对账使用。
    价格为 0 的写「目录价待确认」，绝不显示成 0 元/免费。
    """
    name = it.get("名称") or ""
    price = it.get("价格")
    try:
        price = float(price or 0)
    except (TypeError, ValueError):
        price = 0
    if price <= 0:
        return "· %s｜目录价待确认" % name
    return "· %s｜%s 元/%s" % (name, _fmt(price), _unit(it.get("单位")))


def reply_for(text, cat=None, max_items=3, candidates=None):
    """给一条「这是诊疗项目」的完整回答；不是项目就返回 None。"""
    m = match(text)
    if not m:
        return None
    kw, topic = m
    if cat is None:
        from . import catalog
        cat = catalog.get()

    label = topic["label"]
    hint = (topic.get("hints") or {}).get(kw, "")
    dept_row = department_of(cat, topic["depts"])
    n_dept = len(getattr(cat, "departments", []) or [])

    # 科室目录里根本没有这个科 —— 一律不给候选。
    # 一家医院没有眼科，目录里却出现「308准分子紫外线治疗」「儿童常见病基因检测-高度近视」，
    # 那不是眼科项目，只是名字里撞了「准分子」「近视」几个字；端给问「飞秒」的人
    # 比老实说查不到更糟（2026-11-07 实测踩过）。
    items = scan_catalog(cat, kw, max_items=max_items) if dept_row else []

    if items:
        if candidates is not None:
            candidates.extend(items)
        lines = ["【「%s」在收费目录里登记的收费项目】" % kw]
        for it in items:
            lines.append(price_line(it))
        lines.append("")
        lines.append("收费是按项目一项一项算的，上面这些就是目录里的登记名称。"
                     "要哪一项，直接把名称告诉我，我列价并给合计。")
        return "\n".join(lines)

    if dept_row:
        duty = (dept_row.get("职能") or "").strip()
        dept_name = dept_row.get("科室名称") or label
        lines = ["【「%s」这项查不到具体价格，原因在这里】" % kw,
                 "「%s」属于%s。医院科室目录里有「%s」，但收费目录里没有登记叫「%s」的项目——"
                 "可能是叫法不一样，也可能这项不在这份目录里。"
                 % (kw, label, dept_name, kw)]
        # 目录里名字最接近的几条还是要给：问「心脏彩超」的人要的就是
        # 彩色多普勒超声检查（心脏），藏起来等于让系统显得不完善。
        # ★ 必须用**用户去掉价格词后的原话**去找，不能用命中的主题词：
        # 命中词是「彩超」，而目录里登记的是「彩色多普勒超声检查（心脏）」，
        # 拿「彩超」去比一条都对不上（2026-11-08 实测：这条分支原来一条候选都没有）。
        probe = strip_fillers(text) or kw
        near = _near_items(cat, probe, max_items=max_items)
        if not near and probe != kw:
            near = _near_items(cat, kw, max_items=max_items)
        if near:
            lines.append("")
            lines.append("目录里名字最接近的是：")
            for it in near:
                lines.append(price_line(it))
        if duty:
            lines.append("")
            lines.append("「%s」负责的是：%s" % (dept_name, duty))
        lines.append("")
        # 原来这句后面还跟着「也可以描述症状，我先帮你判断该看哪个科。」——患者问的是
        # 「这项多少钱」，末尾却顺手推销另一个功能，2026-11-08 按用户口径删掉。
        lines.append("医院的收费是医生开单后按项目结算的，所以具体多少钱要等项目定下来。"
                     "想先有个数，可以说清要做什么（比如部位、颗数、单侧还是双侧）。")
        return "\n".join(lines)

    lines = ["【「%s」这项在这里查不到价格】" % kw,
             "「%s」属于%s%s。医院科室目录的 %d 个科室里没有%s，收费目录里也没有相关项目，"
             "所以这项费用在这里查不到。" % (kw, label, hint, n_dept, label),
             "",
             "如果你问的其实是身体不舒服，把哪里不舒服、多久了告诉我就行，"
             "我帮你判断该看哪个科。"]
    return "\n".join(lines)
