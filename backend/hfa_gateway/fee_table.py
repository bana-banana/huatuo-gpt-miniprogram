# -*- coding: utf-8 -*-
"""收费目录 / 药品目录的加载、检索与汇总（价格数字绝不由模型生成）。

数据来源有两条，优先级 member3 > 示例 CSV：
  1. knowledge/member3/fee_items.json（4,092 条，成员3 真实收费目录）+ drugs.json（3,361 条药品）
  2. knowledge/fee_items.csv（22 行示例口径，只在 member3 数据缺失时兜底）

口径（前端交接文档《数据导入规则》）：
  * 收费项目用「价格」列，下限=上限；**不用「最低价/最高价」作区间**（两列 97% 以上为 0）
  * 药品用「单价」列，单位是最小计价单位（元/片、元/粒），不是整盒价
  * 价格为 0 的标「待确认」，绝不显示成免费
  * 同一药名有多个规格/厂家 → 必须列候选、给区间，不能只挑一个价

★ 归一化撞名（489 组）：目录里「挂号费」与「挂号费(免费)」、「清创缝合(大/中/小)」这类
名字去掉括号后完全一样。所以匹配必须返回「一组候选」而不是「一条命中」，
单条命中时才算确定性价格。
"""
import csv
import os
import re

from . import catalog, config

FUZZY_THRESHOLD = 0.72


def _norm(s):
    if s is None:
        return ""
    s = str(s).strip()
    s = re.sub(r"\s+", "", s)
    s = re.sub(r"[（(][^）)]*[）)]", "", s)   # 去括号说明
    s = s.replace("检查", "").replace("治疗", "") if len(s) > 6 else s
    return s


def _to_float(v):
    try:
        return float(str(v).strip())
    except Exception:
        return None


# 目录里「单位」列有几十条直接写「无」（如洗牙 30 元 / 单位=无），
# 原样拼出来就是「30~30 元/无」，用户读不懂。统一换成「项」。
_UNIT_EMPTY = ("", "无", "／", "/", "-", "—", "N/A", "na", "null")


def _grams2(s):
    s = str(s or "")
    return set(s[i:i + 2] for i in range(len(s) - 1))


def _shared_bigrams(a, b):
    return len(_grams2(a) & _grams2(b))


def _clean_unit(u, default="项"):
    s = str(u or "").strip()
    return default if s in _UNIT_EMPTY else s


# ======================================================================
#  收费项目
# ======================================================================
class FeeItem(object):
    __slots__ = ("code", "name", "aliases", "low", "high", "unit", "note", "source",
                 "pending", "category", "kind")

    def __init__(self, code, name, aliases, low, high, unit, note, source,
                 pending=False, category="", kind="收费"):
        self.code = code
        self.name = name
        self.aliases = aliases
        self.low = low
        self.high = high
        self.unit = unit
        self.note = note
        self.source = source
        self.pending = pending          # 目录价为 0，待确认
        self.category = category
        self.kind = kind

    def to_dict(self):
        return {
            "项目编号": self.code, "项目名称": self.name, "价格下限": self.low,
            "价格上限": self.high, "单位": self.unit, "说明": self.note,
            "来源": self.source, "待确认": self.pending, "分类": self.category,
        }


class DrugItem(object):
    __slots__ = ("code", "spec_seq", "name", "spec", "form", "origin", "unit",
                 "price", "approval", "source", "pending")

    def __init__(self, code, spec_seq, name, spec, form, origin, unit, price,
                 approval, source, pending=False):
        self.code = code
        self.spec_seq = spec_seq
        self.name = name
        self.spec = spec
        self.form = form
        self.origin = origin
        self.unit = unit
        self.price = price
        self.approval = approval
        self.source = source
        self.pending = pending

    def to_dict(self):
        return {
            "药品编码": self.code, "规格序号": self.spec_seq, "药品名称": self.name,
            "规格": self.spec, "剂型": self.form, "产地": self.origin,
            "单位": self.unit, "单价": self.price, "批准文号": self.approval,
            "待确认": self.pending,
        }


def load_member3():
    """从 knowledge/member3 加载收费项目与药品。返回 (FeeTable, DrugTable, issues)。"""
    c = catalog.get()
    issues = []
    items = []
    for it in c.fees:
        price = float(it.get("价格") or 0.0)
        items.append(FeeItem(
            code=it.get("编码") or "", name=it["名称"], aliases=[],
            low=price, high=price, unit=it.get("单位") or "",
            note=it.get("说明") or "", source=config.DATA_LABEL,
            pending=bool(it.get("待确认")), category=it.get("分类") or ""))
    if not items:
        issues.append({"level": "FATAL", "msg": "member3 收费目录为空"})

    drugs = []
    for it in c.drugs:
        drugs.append(DrugItem(
            code=it.get("编码") or "", spec_seq=it.get("规格序号") or "",
            name=it["名称"], spec=it.get("规格") or "", form=it.get("剂型") or "",
            origin=it.get("产地") or "", unit=it.get("单位") or "",
            price=float(it.get("单价") or 0.0), approval=it.get("批准文号") or "",
            source="成员3 药品目录", pending=bool(it.get("待确认"))))

    man = c.manifest or {}
    for key, label in (("fee_zero_price", "收费项目价格为 0"), ("drug_zero_price", "药品单价为 0"),
                       ("fee_pending_sort", "收费项目分类为待整理")):
        n = man.get(key)
        if n:
            issues.append({"level": "INFO", "msg": "%s %d 条（已标待确认/不用于科室路由）" % (label, n)})
    return FeeTable(items, issues), DrugTable(drugs), issues


def load_fee_table(path=None):
    """读示例口径 CSV。返回 (items, issues)。member3 数据缺失时的兜底。"""
    path = path or config.FEE_TABLE_CSV
    items, issues = [], []
    if not os.path.exists(path):
        return items, [{"level": "FATAL", "msg": "费用表文件不存在：%s" % path}]

    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            return items, [{"level": "FATAL", "msg": "费用表为空"}]
        required = ["项目名称", "价格下限", "价格上限"]
        for col in required:
            if col not in reader.fieldnames:
                issues.append({"level": "FATAL", "msg": "缺少必需列：%s（实际列：%s）"
                               % (col, ",".join(reader.fieldnames))})
        if issues:
            return items, issues

        seen = {}
        for i, row in enumerate(reader, start=2):
            name = (row.get("项目名称") or "").strip()
            if not name:
                issues.append({"level": "WARN", "msg": "第 %d 行项目名称为空，已跳过" % i})
                continue
            low = _to_float(row.get("价格下限"))
            high = _to_float(row.get("价格上限"))
            if low is None or high is None:
                issues.append({"level": "WARN", "msg": "第 %d 行「%s」价格不是数字，已跳过" % (i, name)})
                continue
            if low > high:
                issues.append({"level": "WARN", "msg": "第 %d 行「%s」下限 %.2f > 上限 %.2f，已对调"
                               % (i, name, low, high)})
                low, high = high, low
            if low < 0:
                issues.append({"level": "WARN", "msg": "第 %d 行「%s」价格为负，已跳过" % (i, name)})
                continue
            key = _norm(name)
            if key in seen:
                issues.append({"level": "WARN", "msg": "第 %d 行与第 %d 行项目名重复：「%s」"
                               % (i, seen[key], name)})
            seen[key] = i
            aliases = [a.strip() for a in re.split(r"[|｜/]", (row.get("别名") or "")) if a.strip()]
            items.append(FeeItem(
                (row.get("项目编号") or "").strip(), name, aliases, low, high,
                (row.get("单位") or "").strip(), (row.get("说明") or "").strip(),
                (row.get("来源") or "").strip()))
    return items, issues


class FeeTable(object):
    def __init__(self, items, issues=None):
        self.items = items
        self.issues = issues or []
        self._by_norm = {}
        self._by_raw = {}
        self._by_alias = {}
        for it in items:
            self._by_raw.setdefault(it.name, it)
            k = _norm(it.name)
            if k:
                self._by_norm.setdefault(k, []).append(it)
            for a in it.aliases:
                self._by_alias.setdefault(_norm(a), it)

    # ---- 检索 ----
    def lookup(self, query):
        """返回 {found, items[], ambiguous, strategy, score}。items 可能是多条同档候选。"""
        raw = str(query or "").strip()
        if not raw:
            return {"found": False, "items": [], "ambiguous": False, "strategy": "空查询", "score": 0.0}
        if raw in self._by_raw:
            return {"found": True, "items": [self._by_raw[raw]], "ambiguous": False,
                    "strategy": "精确名称", "score": 1.0}
        raw2 = raw.replace("（", "(").replace("）", ")")
        if raw2 in self._by_raw:
            return {"found": True, "items": [self._by_raw[raw2]], "ambiguous": False,
                    "strategy": "精确名称", "score": 1.0}

        q = _norm(raw)
        if q in self._by_alias:
            return {"found": True, "items": [self._by_alias[q]], "ambiguous": False,
                    "strategy": "精确别名", "score": 1.0}
        group = self._by_norm.get(q)
        if group:
            if len(group) == 1:
                return {"found": True, "items": group, "ambiguous": False,
                        "strategy": "精确名称", "score": 1.0}
            # 多条同名（挂号费 / 挂号费(免费)、清创缝合大中小…）→ 优先名称与归一化串一致的那条
            for g in group:
                if g.name == q:
                    return {"found": True, "items": [g], "ambiguous": False,
                            "strategy": "精确名称", "score": 1.0}
            return {"found": True, "items": group, "ambiguous": True,
                    "strategy": "同名多档", "score": 1.0}

        # 包含关系（"补牙（树脂）" vs "补牙"）
        for key, group in self._by_norm.items():
            if q and (q in key or key in q) and min(len(q), len(key)) >= 2:
                if len(group) == 1:
                    return {"found": True, "items": group, "ambiguous": False,
                            "strategy": "包含匹配", "score": 0.9}
                return {"found": True, "items": group, "ambiguous": True,
                        "strategy": "包含匹配（多档）", "score": 0.9}

        import difflib
        best, best_score = None, 0.0
        for key in self._by_norm:
            if abs(len(key) - len(q)) > 6:
                continue
            s = difflib.SequenceMatcher(None, q, key).ratio()
            if s > best_score:
                best, best_score = key, s
        # 4,092 条下只靠 difflib 阈值会误命中：实测「牙齿检查」被按 0.72 的相似度
        # 指到「口腔内镜检查 14.3 元/每牙」——报一个错价，比老老实实说「没有」更糟。
        # 所以再加一条硬条件：两边至少要共享 2 个二字词片段（只共享「检查」这种泛词的不算）。
        if best_score >= FUZZY_THRESHOLD and best and _shared_bigrams(q, best) >= 2:
            group = self._by_norm[best]
            return {"found": True, "items": group, "ambiguous": len(group) > 1,
                    "strategy": "模糊匹配", "score": round(best_score, 3)}
        return {"found": False, "items": [], "ambiguous": False,
                "strategy": "未命中", "score": round(best_score, 3)}

    def match(self, query):
        """兼容旧接口：只返回一条。"""
        r = self.lookup(query)
        it = r["items"][0] if r["items"] else None
        return {"found": r["found"], "item": it, "strategy": r["strategy"], "score": r["score"]}

    def catalog_text(self, query=None, max_items=40):
        """候选清单文本。有 query 时按相关度检索（4,092 条不能全塞进 Prompt）。"""
        if query:
            return catalog.get().fee_prompt_block(query, max_items=max_items)
        lines = ["（以下是本地收费表里的项目名称，**填项目清单时请优先从这些名称里选**，"
                 "表里没有的才自己写并注明）"]
        for it in self.items[:max_items]:
            alias = ("；别名：" + "、".join(it.aliases)) if it.aliases else ""
            lines.append("· %s%s" % (it.name, alias))
        return "\n".join(lines)

    def scan_text(self, text, max_hits=8):
        """反向扫描：从一段自然语言里找出提到的本地收费项目（长词优先）。"""
        if not text:
            return []
        candidates = []
        for it in self.items:
            candidates.append((it.name, it))
            for a in it.aliases:
                if len(a) >= 2:
                    candidates.append((a, it))
        candidates.sort(key=lambda x: -len(x[0]))
        hits, used = [], set()
        for word, it in candidates:
            if it.code in used:
                continue
            idx = text.find(word)
            if idx >= 0:
                hits.append({"项目名称": it.name, "数量": 1, "是否必需": "",
                             "备注": "从模型回答里反向匹配到「%s」" % word})
                used.add(it.code)
                if len(hits) >= max_hits:
                    break
        return hits


class DrugTable(object):
    def __init__(self, items):
        self.items = items
        self._by_norm = {}
        for it in items:
            k = _norm(it.name)
            if k:
                self._by_norm.setdefault(k, []).append(it)

    def lookup(self, query, spec_hint="", origin_hint=""):
        """返回 {found, items[], ambiguous, strategy}；同名不同规格/厂家天然是多候选。"""
        raw = str(query or "").strip()
        if not raw:
            return {"found": False, "items": [], "ambiguous": False, "strategy": "空查询"}
        q = _norm(raw)
        group = self._by_norm.get(q)
        strategy = "精确名称"
        if not group:
            # 2026-10-26 修（真实数据暴露）：原条件是 `q in key or key in g[0].name`，
            # 后半句跟查询 q 毫无关系、对每条记录恒为真 —— 于是**任何**收费目录里查不到
            # 的名字（牙齿检查 / 龋齿充填 / 心脏彩超…）都会被安到字典里第一条药上，
            # 真实数据下那条恰好是「地枫皮 0.14 元/g」，等于给每一项都报了 0.14 元。
            # 现在只认双向包含，并取重叠最长的那一个；「查询里包含药名」这一支
            # 要求药名至少 3 个字，免得两字泛词乱吃。
            best_group, best_ov = None, 0
            for key, g in self._by_norm.items():
                if len(key) < 2:
                    continue
                if q in key:
                    ov = len(q)
                elif len(key) >= 3 and key in q:
                    ov = len(key)
                else:
                    continue
                if ov > best_ov:
                    best_group, best_ov = g, ov
            if best_group is not None:
                group, strategy = best_group, "包含匹配"
        if not group:
            return {"found": False, "items": [], "ambiguous": False, "strategy": "未命中"}

        cand = group
        if spec_hint:
            sh = re.sub(r"\s+", "", spec_hint)
            narrow = [d for d in cand if re.sub(r"\s+", "", d.spec) == sh]
            if not narrow:
                narrow = [d for d in cand if sh and sh in re.sub(r"\s+", "", d.spec)]
            if narrow:
                cand = narrow
        if origin_hint:
            o = origin_hint.strip()
            narrow = [d for d in cand if o and (o in d.origin or (d.origin and d.origin in o))]
            if narrow:
                cand = narrow
        narrowed = len(cand) < len(group)
        return {"found": True, "items": cand, "ambiguous": len(cand) > 1,
                "strategy": strategy + ("（按规格/产地收窄）" if narrowed else "")}


# ======================================================================
#  汇总
# ======================================================================
def aggregate(plan_items, table, drug_table=None):
    """把项目清单 + 目录 → 明细、合计、未命中、提示。

    明细每行：项目 / 数量 / 单位 / 单价下限 / 单价上限 / 小计下限 / 小计上限 /
              匹配方式 / 数据来源 / 状态 / 候选（多候选时给出）
    """
    detail, misses, notes = [], [], []
    total_low = total_high = 0.0
    hit = 0
    pending_cnt = 0
    ambiguous_cnt = 0

    for p in plan_items:
        name = (p.get("项目名称") or "").strip()
        if not name:
            continue
        qty = p.get("数量", 1)
        try:
            qty = max(1, int(qty))
        except Exception:
            qty = 1
        row = {
            "项目": name,
            "数量": qty,
            "是否必需": p.get("是否必需", "") or "",
            "模型备注": p.get("备注", "") or "",
        }

        r = table.lookup(name)
        if not r["found"] and drug_table is not None:
            d = _match_drug(name, drug_table, p)
            if d:
                r = d

        if r["found"] and r["items"]:
            # 目录价记 0 的条目（收费 29 条 / 药品 33 条）标了 pending，它们不是「免费」，
            # 只是价格待确认。真实数据下同组里既有 0 元待确认项、也有正常价项
            # （如「彩色多普勒超声检查（常规）119 元」与（排卵监测）0 元被并进同一组），
            # 若把 0 元算进去，区间会变成「0~238 元」，等于把待确认项报成免费。
            # 因此算价格区间时先剔掉 pending，只有全组都待确认时才退回用它。
            priced = [i for i in r["items"] if not getattr(i, "pending", False)]
            base = priced or r["items"]
            lows = [i.low if hasattr(i, "low") else i.price for i in base]
            highs = [i.high if hasattr(i, "high") else i.price for i in base]
            unit = base[0].unit
            it0 = base[0]
            is_drug = isinstance(it0, DrugItem)
            # 药品单价常有 4 位小数（0.075 / 1.0589），round 到 2 位会直接改数（0.075→0.07），
            # 所以保留 4 位；对外文本由 _fmt 去掉多余的 0。
            low_sub = round(min(lows) * qty, 4)
            high_sub = round(max(highs) * qty, 4)
            total_low += low_sub
            total_high += high_sub
            hit += 1
            if r["ambiguous"]:
                ambiguous_cnt += 1
                status = "多候选（%d 档），按区间估算" % len(r["items"])
            elif not priced:
                pending_cnt += 1
                status = "目录价待确认（记录为 0）"
            else:
                status = "已匹配本地数据"
            cand = []
            for i in r["items"][:8]:
                if is_drug:
                    cand.append({"名称": i.name, "规格": i.spec, "产地": i.origin,
                                 "单价": i.price, "单位": _clean_unit(i.unit, "最小计价单位"),
                                 "编码": i.code})
                else:
                    cand.append({"名称": i.name, "价格": i.low, "单位": _clean_unit(i.unit),
                                 "编码": i.code})
            # 候选项按单价从低到高排列，和上面的「区间下限~上限」对得上；
            # 目录原始顺序是按编码/录入先后，用户看区间时容易以为排序错了。
            cand.sort(key=lambda c: (c.get("单价") if c.get("单价") is not None else c.get("价格")) or 0)
            row.update({
                "本地项目名称": it0.name,
                "类别": "药品" if is_drug else "收费",
                "单价下限": min(lows),
                "单价上限": max(highs),
                "小计下限": low_sub,
                "小计上限": high_sub,
                "单位": _clean_unit(unit, "最小计价单位" if is_drug else "项"),
                "编码": it0.code,
                "匹配方式": r["strategy"],
                "数据来源": it0.source,
                "状态": status,
                "候选": cand if len(cand) > 1 else [],
            })
            # 模糊匹配是按「名字长得像」推出来的，不是用户/模型真说过这个项目。
            # 实测出现过「洗牙」被推到「口腔内镜检查 14.3 元/每牙」——不说明就等于替用户
            # 换了个项目还照常报价，所以必须显式提示，让前端把它当「待确认」展示。
            if "模糊匹配" in str(r["strategy"]) and it0.name != name:
                notes.append("「%s」是按名称相近匹配到「%s」的，请核对是不是你要的项目。"
                             % (name, it0.name))
        else:
            misses.append(name)
            row.update({
                "本地项目名称": "", "类别": "",
                "单价下限": None, "单价上限": None, "小计下限": None, "小计上限": None,
                "单位": "", "编码": "",
                "匹配方式": "未命中", "数据来源": "", "状态": "暂无本地数据", "候选": [],
            })
        detail.append(row)

    if hit == 0 and detail:
        notes.append("本次没有命中任何本地目录记录，费用合计无法给出。请补充目录或改用人工报价。")
    elif misses:
        notes.append("有 %d 个项目未命中本地目录：%s。这些项目未计入合计，需人工确认或补充数据。"
                     % (len(misses), "、".join(misses)))
    if ambiguous_cnt:
        notes.append("有 %d 个项目在目录里存在多个同档记录（如大/中/小、不同规格或厂家），"
                     "已按最低~最高给出区间，请以医生实际开单为准。" % ambiguous_cnt)
    if pending_cnt:
        notes.append("有 %d 个项目的目录价格为 0（待确认），不代表免费，请现场核实。" % pending_cnt)
    if detail:
        notes.append("以上为目录价估算，不等于医院当日结算价，实际以医院公示与结算为准。")

    return {
        "明细": detail,
        "合计": {
            "下限": round(total_low, 4),
            "上限": round(total_high, 4),
            "单位": "元",
            "覆盖项目数": hit,
            "未命中项目数": len(misses),
            "多候选项目数": ambiguous_cnt,
            "待确认项目数": pending_cnt,
        },
        "未命中": misses,
        "提示": notes,
    }


def _match_drug(name, drug_table, plan_item):
    """把模型写的药品名解析成候选；规格/产地线索从项目名与备注里捞。"""
    note = str(plan_item.get("备注") or "")
    blob = name + " " + note
    spec_hint = ""
    m = re.search(r"(\d+(?:\.\d+)?\s*(?:mg|g|ml|ug|μg|IU|万单位|片|粒|支|袋|丸)[^\s，,；;、]*)", blob)
    if m:
        spec_hint = m.group(1).strip()
    origin_hint = ""
    m2 = re.search(r"([\u4e00-\u9fa5A-Za-z0-9（）()]{2,24}?(?:有限公司|股份公司|公司|制药厂|药厂|集团))",
                   blob)
    if m2:
        origin_hint = re.sub(r"(生产|的)$", "", m2.group(1).strip())
    r = drug_table.lookup(name, spec_hint=spec_hint, origin_hint=origin_hint)
    if not r["found"]:
        return None
    r = dict(r)
    r["strategy"] = "药品" + r["strategy"]
    return r
