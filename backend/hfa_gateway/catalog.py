# -*- coding: utf-8 -*-
"""成员3 真实数据目录的统一访问层。

数据文件（由 scripts/import_member3.py 从 xlsx 导入）：
    knowledge/member3/fee_items.json    4,092 条收费项目（唯一键=编码）
    knowledge/member3/drugs.json        3,361 条药品（编码有 858 条重复，须组合键）
    knowledge/member3/departments.json  16 条科室
    knowledge/member3/experts.json      33 条专家
    knowledge/member3/testcases.json    10 条模型测试用例

口径（来自前端交接文档《数据导入规则》）：
  * 收费项目用「价格」，下限=上限；不使用「最低价/最高价」（两列 97% 以上为 0）
  * 药品用「单价」，单位是最小计价单位（元/片、元/粒…），不是整盒价
  * 价格为 0 的标「待确认」，绝不显示成免费
  * 分类为「待整理」的 2,016 条不用于科室路由
  * 目录价 ≠ 医院当日结算价，对外一律说「目录价 / 估算 / 参考」
"""
import json
import os
import re
import threading

from . import config

_LOCK = threading.Lock()
_CACHE = {}

# 中文 2-gram 抽取用的停用字
_STOP = set("的了是我你他有在和就都也不很还去想要么个这那请问一下帮我查看看多少钱价格目录")


def _load_json(name):
    p = os.path.join(config.KB_DIR, "member3", name)
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f)


# 召回时不算作「相关线索」的泛词片段：它们在任何费用项目里都频繁出现，
# 只看它们会把「清宫费（自费）」「睾丸固定术（自费）」这类条目塞进「补牙」的候选里，
# 反而误导模型去选错项目名。
_GENERIC_GRAMS = set("""
自费 费用 收费 价格 检查 检验 治疗 手术 医院 深圳 多少 大概 准备 知道 需要 资料
普通 常规 项目 次数 单位 一次 每次 以上 以下 包括 相关 服务 综合
""".split())

# ★ 中医侧科室 → 西医侧对应科室（2026-11-08 用户拍板）
# 用途：患者说「我想找西医 / 不去中医」时，把中医那一科换成西医侧的对口科室。
# 依据是两个科室「职能」原文覆盖同一部位，只是诊疗思路不同：
#   中医（口腔黏膜）＝运用中医药特色疗法辨证治疗复发性口腔溃疡、扁平苔藓等口腔黏膜疾病
#   口腔科＝牙齿种植、口腔正畸、牙体牙髓病治疗、各类义齿修复、牙齿美容及儿童齿科服务
#   中医科＝中医内科方药调理、针灸推拿，干预颈腰椎疾病、慢性病及亚健康状态
#   内科＝心脑血管、呼吸、消化、内分泌等多系统常见病、多发病的系统化诊疗与长期慢病管理
# 只收这两条：别的科没有「同一个部位、两个体系」的关系，硬映射就是替患者做医学判断。
DEPT_WESTERN_SIBLING = {
    "中医（口腔黏膜）": "口腔科",
    "中医科": "内科",
}
# 反向表：问「我想看中医」时，从西医侧科室找回中医侧对应科室。
DEPT_TCM_SIBLING = dict((v, k) for k, v in DEPT_WESTERN_SIBLING.items())


def _grams(text):
    """中文 2-gram 集合，用于候选召回。"""
    text = re.sub(r"[\s，。、！？；：（）()【】\[\]0-9A-Za-z%\-]+", " ", str(text or ""))
    out = set()
    for seg in text.split(" "):
        seg = seg.strip()
        if not seg:
            continue
        if len(seg) == 1:
            out.add(seg)
            continue
        for i in range(len(seg) - 1):
            g = seg[i:i + 2]
            if g[0] in _STOP and g[1] in _STOP:
                continue
            out.add(g)
    return out


# ---------------- 按专长筛医生（2026-11-08）----------------
# 起因：用户问「为什么不能检索擅长某某技能的医生，难道数据库里没有吗」。
# 查证结论是**数据有、检索没有**——33 位专家的「擅长」字段都写了具体内容
# （示例医生写的就是「擅长高血压、冠心病、心肌病、心律失常…」），缺的是按专长反查
# 这一步：match_experts 只认姓名，所以「有没有擅长高血压的医生」永远返回空。
#
# 口语里的专长词和简介里的用词经常一个字都不重（「正畸」vs「矫正」、
# 「甲亢」vs「甲状腺」），纯 2-gram 必漏，这类同义词只能列表化。
# 值可以是「简介里会出现的词」，也可以是科室名。
SKILL_ALIASES = {
    "正畸": ["矫正", "错颌"],
    "整牙": ["矫正"],
    "牙套": ["矫正"],
    "种牙": ["种植牙"],
    "蛀牙": ["龋齿", "龋病"],
    "补牙": ["龋病", "修复"],
    "洗牙": ["牙周"],
    "甲亢": ["甲状腺"],
    "甲减": ["甲状腺"],
    "打呼噜": ["打鼾"],
    "打呼": ["打鼾"],
    "试管": ["试管婴儿"],
    "不育": ["不孕"],
    "怀不上": ["不孕"],
    "看牙": ["口腔科"],
    "祛痘": ["皮肤色素", "光电"],
    "痘印": ["皮肤色素", "光电"],
    "色斑": ["皮肤色素"],
    "祛斑": ["皮肤色素", "光电"],
    "拉皮": ["面部轮廓"],
    "瘦腿": ["注射塑形", "吸脂"],
    "颈椎病": ["颈肩腰腿痛"],
    "腰腿痛": ["颈肩腰腿痛"],
    "落枕": ["颈肩腰腿痛"],
    "推拿": ["针灸", "推拿"],
    "产检": ["产前筛查", "围产期保健", "产前诊断"],
    "顺产": ["顺产接生", "接生"],
    "剖腹产": ["剖宫产"],
    "月子": ["月子中心"],
    "漏尿": ["盆底肌", "尿失禁"],
}

# 「有没有擅长 X 的医生」里的问句成分，剥掉才能剩下真正的专长词。
# 按长度降序删，避免「擅长」先被删掉、「擅长治」留下「治」。
_SKILL_NOISE = sorted([
    "有没有什么", "有没有擅长", "有没有", "哪些医生", "哪个医生", "哪位医生",
    "擅长治", "看的好", "做得好", "有吗", "有么", "哪个", "哪位", "哪些",
    "找一个", "找个", "找位", "帮我找", "帮我", "请问", "想问", "问一下",
    "想找", "想找位", "你们", "咱们", "这里", "平台", "医院", "推荐", "介绍",
    "擅长", "会做", "专长", "专门", "专门做", "做个", "做", "治",
    "医生", "大夫", "专家", "主任", "教授", "医师", "我", "你", "的",
], key=len, reverse=True)


def _strip_skill_words(text):
    """从「有没有擅长 X 的医生」里剥出 X。"""
    out = str(text or "").strip()
    for w in _SKILL_NOISE:
        out = out.replace(w, " ")
    out = re.sub(r"[\s，。、！？；：（）()【】\[\]~·—\"'“”‘’]+", "", out)
    out = re.sub(r"(的|了|吗|呢|呀|啊|吧|嘛|是|在|有)+$", "", out)
    return out.strip()


def _skill_body(skill):
    """简介原文去掉「擅长」前缀与【】装饰，只留可读的专长描述。"""
    s = str(skill or "").strip()
    s = s.replace("【", "").replace("】", "")
    s = re.sub(r"^(擅长|专长于|专长)[：:，、]?", "", s)
    s = re.sub(r"^(擅长|专长于|专长)[：:，、]?", "", s)
    return s.strip()


class Catalog(object):
    """一次加载常驻内存；进程内单例。"""

    def __init__(self):
        self.fees = _load_json("fee_items.json") or []
        self.drugs = _load_json("drugs.json") or []
        self.departments = _load_json("departments.json") or []
        self.experts = _load_json("experts.json") or []
        self._dep_names = set((d.get("科室名称") or "").strip()
                              for d in self.departments if d.get("科室名称"))
        self.testcases = _load_json("testcases.json") or []
        from . import referral
        self.referral_rules, self.routing_departments = referral.load(self)
        self.manifest = _load_json("manifest.json") or {}
        smap = _load_json("symptom_map.json") or {}
        self.symptom_rows = []
        for r in smap.get("rows") or []:
            kws = [k.strip() for k in str(r.get("关键词") or "").split(",") if k.strip()]
            if kws and r.get("科室"):
                self.symptom_rows.append({"关键词": kws, "科室": r["科室"],
                                          "依据": r.get("依据") or ""})

        self._fee_by_raw = {}
        self._fee_by_norm = {}
        for it in self.fees:
            self._fee_by_raw.setdefault(it["名称"], it)
            k = self._norm(it["名称"])
            if k:
                self._fee_by_norm.setdefault(k, []).append(it)
        self._fee_grams = [(_grams(it["名称"]), it) for it in self.fees]

        # 俗名 → 登记名（2026-11-08 用户提的：把专业项目的俗名提前导进来，命中就直查，省一轮问答）。
        # 数据在 knowledge/member3/fee_aliases.json；这里只认「登记名逐字存在」的那些，
        # 写错的会进 self.alias_issues，由 scripts/check_fee_alias.py 在回归里挡。
        self.fee_aliases = {}
        self.alias_issues = []
        raw_alias = _load_json("fee_aliases.json") or {}
        # 限定词：原话里出现这些词时，这条俗名**不许命中**。
        # 例：「动态心电图」不在目录里，若让「心电图」命中就会报出常规心电图的价格——
        # 报一个错价比老实说没有更糟。限定词表在 fee_aliases.json 的 _限定词 里。
        self.alias_blockers = {}
        for alias, words in (raw_alias.get("_限定词") or {}).items():
            self.alias_blockers[self._norm(alias).lower()] = [str(w).lower() for w in words]
        for alias, targets in raw_alias.items():
            if alias.startswith("_") or alias.endswith("_"):
                continue
            if isinstance(targets, str):
                targets = [targets]
            if not isinstance(targets, list):
                self.alias_issues.append({"level": "WARN",
                                          "msg": "别名「%s」的值不是数组，已跳过" % alias})
                continue
            key = self._norm(alias).lower()
            if not key:
                continue
            hits = []
            for name in targets:
                it = self._fee_by_raw.get(str(name).strip())
                if it is None:
                    self.alias_issues.append(
                        {"level": "WARN",
                         "msg": "别名「%s」指向的「%s」在收费目录里不存在，已跳过"
                                % (alias, name)})
                    continue
                if it not in hits:
                    hits.append(it)
            if hits:
                self.fee_aliases[key] = {"label": alias, "items": hits}

        self._drug_by_norm = {}
        for it in self.drugs:
            k = self._norm(it["名称"])
            if k:
                self._drug_by_norm.setdefault(k, []).append(it)
        self._drug_grams = [(_grams(it["名称"]), it) for it in self.drugs]

    # ---------- 归一化 ----------
    @staticmethod
    def _norm(s):
        s = str(s or "").strip()
        s = re.sub(r"\s+", "", s)
        s = re.sub(r"[（(][^）)]*[）)]", "", s)
        return s

    def ready(self):
        return bool(self.fees) and bool(self.drugs)

    # ---------- 收费项目 ----------
    def fee_exact(self, name):
        """精确查收费项目。

        ★ 踩过的坑：目录里同时存在「挂号费」(110100001, 1 元/次) 与
        「挂号费(免费)」(110100001-1, 0 元/次)，归一化去掉括号后两条撞成同一个键，
        用 setdefault 会先撞到 0 元那条 → TC07 直接报 0 元。所以这里必须：
        先按原始名称精确命中，再退回归一化，且多条同名时优先「名称==归一化串」那条。
        """
        n = str(name or "").strip()
        if not n:
            return None
        it = self._fee_by_raw.get(n)
        if it is not None:
            return it
        n2 = n.replace("（", "(").replace("）", ")")
        it = self._fee_by_raw.get(n2)
        if it is not None:
            return it
        key = self._norm(n)
        group = self._fee_by_norm.get(key) or []
        if not group:
            return None
        for g in group:
            if g["名称"] == key:
                return g
        return group[0]

    def fee_name_collisions(self):
        """归一化后撞名的组（用于数据质量报告）。"""
        return {k: [g["名称"] for g in v] for k, v in self._fee_by_norm.items()
                if len(v) > 1}

    def fee_alias_lookup(self, text):
        """从用户原话里认出「俗名」，返回 [(俗名, [收费项目 dict, ...]), ...]。

        规则（2026-11-08 用户提的需求，只为「省一轮问答」）：
          1 长词优先、命中即止：说「心脏彩超」就不要再被「彩超」截走一遍；
          2 一条俗名对应多条登记名时**如实给多条**，不替用户挑一个（求和更是错的：
            「彩超」下面 12 条价格差好几倍，加起来毫无意义）；
          3 归一化后比较（去括号、去空白、转小写），「CT / ct」「B超 / b超」都能认。
        """
        t = self._norm(text).lower()
        if not t or not self.fee_aliases:
            return []
        keys = sorted(self.fee_aliases, key=len, reverse=True)
        out = []
        covered = []
        for k in keys:
            if not k:
                continue
            if any(k in c for c in covered):     # 已被更长的俗名吃掉
                continue
            if k not in t:
                continue
            blockers = self.alias_blockers.get(k) or []
            if any(b in t for b in blockers):
                # 「动态心电图」「增强 CT」这类更长、目录里又没有的说法：宁可不命中
                continue
            hit = self.fee_aliases[k]
            out.append((hit["label"], hit["items"]))
            covered.append(k)
        return out

    def fee_candidates(self, text, top_k=12, min_score=0.30):
        """按 2-gram 重合度召回收费项目候选（4,092 条不能全塞进 Prompt）。"""
        q = _grams(text)
        if not q:
            return []
        scored = []
        for g, it in self._fee_grams:
            if not g:
                continue
            hit = len(q & g)
            if hit < 2:
                continue
            score = hit / (len(g) ** 0.5 + 1e-6)
            scored.append((score, it))
        scored.sort(key=lambda x: -x[0])
        top = [it for s, it in scored[:top_k] if s >= min_score]
        if top:
            return top
        return [it for _, it in scored[:min(3, len(scored))]]

    def fee_candidates_loose(self, text, top_k=12):
        """兜底召回：只共享一个二字词也算。

        「补牙」这种只有两个字的诉求在 2-gram 里只贡献 1 个片段，上面 hit>=2 会把它
        整条过滤掉 —— 真实数据下「想补牙…」的候选块因此是空的，模型拿不到
        官方名称，只能自己编「龋齿充填」「牙科X线片」，反而更难命中。
        """
        q = _grams(text)
        if not q:
            return []
        scored = []
        for g, it in self._fee_grams:
            if not g:
                continue
            shared = (q & g) - _GENERIC_GRAMS
            if not shared:
                continue
            scored.append((len(shared) / (len(g) ** 0.5 + 1e-6), it))
        scored.sort(key=lambda x: -x[0])
        return [it for _, it in scored[:top_k]]

    def fee_scan_text(self, text, max_hits=8):
        """反向扫描：从一段自然语言里反查目录里出现过的项目名（长词优先）。"""
        if not text:
            return []
        names = sorted(self.fees, key=lambda x: -len(x["名称"]))
        hits, used = [], set()
        for it in names:
            nm = it["名称"]
            if len(nm) < 2 or it["编码"] in used:
                continue
            if nm in text:
                hits.append(it)
                used.add(it["编码"])
                if len(hits) >= max_hits:
                    break
        return hits

    # ---------- 药品 ----------
    def drug_scan_text(self, text, max_hits=3):
        """从原话里反查「原样出现」的药名（长词优先）。

        ★ 必须做这一步：2-gram 召回会把「维生素C片」匹配成「维生素B12片 / 维生素B1片」
        （共用「维生/生素」两个 gram），实测 TC09 直接答错药名。字面命中永远优先。
        """
        if not text:
            return []
        names = {}
        for it in self.drugs:
            nm = it["名称"]
            if nm and nm not in names:
                names[nm] = it
        hits = []
        for nm in sorted(names, key=len, reverse=True):
            if len(nm) >= 2 and nm in text:
                hits.append(names[nm])
                if len(hits) >= max_hits:
                    break
        return hits

    def drug_candidates(self, text, top_k=8):
        """按药名召回；返回 [(drug, 该药名下的全部规格)]。"""
        q = _grams(text)
        if not q:
            return []
        scored = []
        seen = set()
        for g, it in self._drug_grams:
            key = self._norm(it["名称"])
            if key in seen or not g:
                continue
            hit = len(q & g)
            if hit < 2:
                continue
            score = hit / (len(g) ** 0.5 + 1e-6)
            scored.append((score, key))
        scored.sort(key=lambda x: -x[0])
        out = []
        for _, key in scored:
            if key in seen:
                continue
            seen.add(key)
            out.append((key, self._drug_by_norm.get(key, [])))
            if len(out) >= top_k:
                break
        return out

    def drugs_by_name(self, name):
        return self._drug_by_norm.get(self._norm(name), [])

    @staticmethod
    def drug_pick(drugs, spec_hint="", origin_hint=""):
        """在同名药品里按规格/产地筛，返回 (命中列表, 是否唯一)。"""
        cand = list(drugs)
        if spec_hint:
            spec_hint = re.sub(r"\s+", "", spec_hint)
            narrow = [d for d in cand if re.sub(r"\s+", "", d["规格"]) == spec_hint]
            if not narrow:
                narrow = [d for d in cand if spec_hint in re.sub(r"\s+", "", d["规格"])]
            if narrow:
                cand = narrow
        if origin_hint:
            o = origin_hint.strip()
            narrow = [d for d in cand if o and (o in d["产地"] or d["产地"] in o)]
            if narrow:
                cand = narrow
        return cand, len(cand) == 1

    # ---------- 科室 / 专家 ----------
    def match_departments(self, text, top_k=3, age=None):
        """科室召回：症状桥命中优先，其次按「科室名称+职能」做 2-gram 召回。"""
        text = str(text or "")
        from . import referral
        routed = referral.match(self, text, top_k=top_k, age=age)
        if routed is not None:
            return routed
        by_name = {d["科室名称"]: d for d in self.departments}
        scored = {}
        # 1) 症状主诉桥：命中的科室给高分（长关键词优先，避免「痛」吃掉「腰痛」）
        for row in self.symptom_rows:
            for kw in sorted(row["关键词"], key=len, reverse=True):
                if kw and kw in text:
                    d = by_name.get(row["科室"])
                    if d is not None:
                        prev = scored.get(d["科室名称"], (0, d))[0]
                        scored[d["科室名称"]] = (max(prev, 100 + len(kw)), d)
                    break
        # 2) 职能描述 2-gram 召回
        q = _grams(text)
        if q:
            for d in self.departments:
                if d["科室名称"] in scored:
                    continue
                g = _grams(d["科室名称"] + " " + d["职能"])
                if not g:
                    continue
                hit = len(q & g)
                if hit < 3:
                    continue
                score = hit / (len(g) ** 0.5 + 1e-6)
                if d["科室名称"] in text:
                    score += 6
                scored[d["科室名称"]] = (score, d)
        out = sorted(scored.values(), key=lambda x: -x[0])
        return [d for _, d in out[:top_k]]

    def symptom_keyword_hit(self, text):
        """症状桥关键词的**整词命中**，返回命中的关键词列表（去重、按长度降序）。

        与 match_departments 第 1 步分开的原因：那一步只关心「落到哪个科室」，
        这一步要回答「这句话是不是在描述身体不适」——给 triage 的症状槽位用。

        ★ 为什么必须在这里做（2026-11-08 用户实测「口腔溃疡」连问三遍哪里不舒服）：
        症状槽位原来只有一张手写的感觉词表（痛/闷/咳/烧/晕/痒/肿…），只收感觉不收病名；
        而成员3 的 symptom_map 里明明有「口腔溃疡 / 白带 / 疣」这些关键词，
        却**只在最后出小结时**才被检索到。结果是系统一边把「口腔溃疡」桥到
        「中医（口腔黏膜）」，一边在追问阶段装作不认识它。同一个事实在两处结论相反，
        用户看到的就是「我明明说清楚了，它还在问我哪里不舒服」。

        刻意**不做 2-gram**：2-gram 会把「腔镜」「口腔内镜」这类撞进来，
        把「做个胃镜」判成症状。整词包含才有意义。
        """
        text = str(text or "")
        if not text:
            return []
        hits = []
        for row in self.symptom_rows:
            for kw in row["关键词"]:
                if kw and kw in text and kw not in hits:
                    hits.append(kw)
        hits.sort(key=len, reverse=True)
        return hits

    def western_sibling(self, dept_name):
        """中医侧科室在西医侧的对应科室名；没有对应返回空串。

        2026-11-08 用户拍板：「我想找西医」时就给口腔科（不要并列中医那一科）。
        依据是两个科室的「职能」原文覆盖同一部位：
          中医（口腔黏膜）＝运用中医药特色疗法辨证治疗复发性口腔溃疡、扁平苔藓等口腔黏膜疾病
          口腔科＝牙齿种植、口腔正畸、牙体牙髓病治疗、各类义齿修复、牙齿美容及儿童齿科服务
        两者诊疗思路不同、部位相同，所以患者换边时存在确定答案，不需要模型猜。
        """
        return DEPT_WESTERN_SIBLING.get(str(dept_name or "").strip(), "")

    def tcm_sibling(self, dept_name):
        """西医侧科室在中医侧的对应科室名（western_sibling 的反向）；没有返回空串。"""
        return DEPT_TCM_SIBLING.get(str(dept_name or "").strip(), "")

    def match_experts(self, text, top_k=3):
        """只有用户点名叫某位医生时才返回（33 条全塞进 4096 上下文不现实）。"""
        out = []
        for e in self.experts:
            nm = e["姓名"]
            if nm and nm in text:
                out.append(e)
        return out[:top_k]

    def match_experts_by_skill(self, text, top_k=3):
        """按「擅长」反查医生。返回 [(专家, 命中依据, 科室是否对口)]，依据取 '擅长' 或 '科室'。

        三层证据，逐层放宽（都是查目录，不调模型）：
          L1 简介的擅长字段里含用户说的词 —— 最强，直接点名
          L2 口语同义词（SKILL_ALIASES）在擅长字段里命中，且科室对得上
          L3 只能桥到科室（症状桥 / 科室名）—— 此时只列该科医生，
             **不能**说这位医生擅长这一项，答复里必须照抄简介原文
        第三项 in_dep 供调用方区分「对口科室的医生」与「只是字面撞上」的
        其他科室医生（例：问「擅长高血压的医生」，产科医生的「妊娠期高血压」
        字面命中但不是用户要找的人）。
        命不中返回空列表，由调用方如实说「没收录到」。

        与 match_experts 分开是刻意的：问诊里的专家咨询仍按姓名走，
        否则「我头痛」会把某位医生的整段资料塞进问诊 Prompt。
        """
        probe = _strip_skill_words(text)
        if not probe or len(probe) > 14:
            return []
        q = _grams(probe)
        if not q:
            return []
        # 短专长词（「打鼾」「正畸」）只有一个 2-gram，门槛必须跟着降，
        # 否则「打鼾」这种精确命中会被 2 个片段的要求挡掉。
        need = 1 if len(q) <= 2 else 2

        alias_grams = {}          # 2-gram -> 权重（先写的同义词权重高）
        alias_deps = set()
        for word, targets in SKILL_ALIASES.items():
            if word not in probe:
                continue
            for rank, t in enumerate(targets):
                if t in self._dep_names:
                    alias_deps.add(t)       # 科室名不当成擅长字段的字面命中
                    continue
                # 「正畸」的第一同义词是「矫正」不是「错颌」：顺序即优先级，
                # 否则「错颌畸形早期干预」会排到「牙齿矫正」前面。
                w = 3 if rank == 0 else 2
                for g in _grams(t):
                    if alias_grams.get(g, 0) < w:
                        alias_grams[g] = w

        # 症状桥：probe 能落到哪个科室（复用 symptom_map，不另建一套映射）
        bridge = set(alias_deps)
        for row in self.symptom_rows:
            for kw in row["关键词"]:
                if kw and (kw in probe or probe in kw):
                    bridge.add(row["科室"])
                    break
        for d in self._dep_names:
            if d and d in probe:
                bridge.add(d)

        scored = []
        for e in self.experts:
            dep = (e.get("科室") or "").strip()
            sg = _grams(_skill_body(e.get("擅长")))
            overlap = len(q & sg)
            alias_hit = sum(w for g, w in alias_grams.items() if g in sg)
            in_dep = dep in bridge
            if overlap >= need:
                scored.append((100 + overlap * 10 + (6 if in_dep else 0), e, "擅长", in_dep))
            elif alias_hit >= 1:
                scored.append(((70 if in_dep else 45) + alias_hit * 6, e, "擅长", in_dep))
            elif in_dep:
                scored.append((20, e, "科室", in_dep))
        if not scored:
            return []
        scored.sort(key=lambda x: (-x[0], x[1].get("姓名") or ""))
        return [(e, why, bool(in_dep)) for _, e, why, in_dep in scored[:top_k]]

    # ---------- Prompt 候选清单 ----------
    def fee_prompt_block(self, text, max_items=12):
        """给价格 Prompt 用的候选清单，只放与本次问诊相关的十几条。"""
        cands = []
        seen = set()
        for it in self.fee_scan_text(text, max_hits=6):
            if it["编码"] not in seen:
                cands.append(("收费", it))
                seen.add(it["编码"])
        for it in self.fee_candidates(text, top_k=max_items):
            if len(cands) >= max_items:
                break
            if it["编码"] not in seen:
                cands.append(("收费", it))
                seen.add(it["编码"])
        if len(cands) < 4:          # 正规召回太少 → 用宽松召回补足，别让模型自己编名字
            for it in self.fee_candidates_loose(text, top_k=4):
                if len(cands) >= max_items:
                    break
                if it["编码"] not in seen:
                    cands.append(("收费", it))
                    seen.add(it["编码"])
        for key, group in self.drug_candidates(text, top_k=3):
            for d in group[:2]:
                cands.append(("药品", d))
        if not cands:
            return ""
        lines = ["（以下是本地收费数据里与本次问题最相关的条目，**填项目清单时请优先用这些名称**；"
                 "收费项目写项目名，药品要带规格与产地）"]
        for kind, it in cands:
            if kind == "收费":
                lines.append("· 收费｜%s｜%s 元/%s｜编码 %s"
                             % (it["名称"], _fmt(it["价格"]), _unit(it["单位"]), it["编码"]))
            else:
                lines.append("· 药品｜%s｜规格 %s｜产地 %s｜%s 元/%s｜编码 %s"
                             % (it["名称"], it["规格"], it["产地"] or "未标注",
                                _fmt(it["单价"]), _unit(it["单位"], "最小计价单位"), it["编码"]))
        return "\n".join(lines)


def _unit(u, default="项"):
    """目录里有一批条目的「单位」写的是「无」，原样拼出来是「30 元/无」。"""
    s = str(u or "").strip()
    if s in ("", "无", "/", "／", "-", "—"):
        return default
    return s


def _fmt(v):
    try:
        v = float(v)
    except Exception:
        return "-"
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    return ("%.4f" % v).rstrip("0").rstrip(".")


def get():
    """进程内单例。"""
    with _LOCK:
        if "c" not in _CACHE:
            _CACHE["c"] = Catalog()
        return _CACHE["c"]


def stats():
    c = get()
    return {
        "fee_items": len(c.fees),
        "drugs": len(c.drugs),
        "departments": len(c.departments),
        "experts": len(c.experts),
        "testcases": len(c.testcases),
        "ready": c.ready(),
    }
