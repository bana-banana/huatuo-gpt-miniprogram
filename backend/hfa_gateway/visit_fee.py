# -*- coding: utf-8 -*-
"""挂号与诊查费档位（只列目录里真实存在的项目，不做任何推算）。

为什么单独有这个模块：
    病人问"看病要多少钱"，4,092 条收费目录里没有任何一条能代表"看这个病多少钱"——
    目录是按项目计价的。在没有就诊清单的情况下，唯一能如实说出口的金额，是
    "进门就要先交的那几笔"：挂号费与诊查费。所以这里把目录里 挂号 / 诊查费 这两族
    条目挑出来，逐条列出官方名称、官方价、单位与项目编码，一个字都不改写。

挑选规则（写死在 EXCLUDE_REASONS 里，可被 check_visit_fee.py 逐条复核）：
    收入：名称含「挂号」或「诊查费」
    剔除：① 目录价为 0 且标着待确认（0 元是"还没定价"，不是"免费"）
          ② 单位不是"次"（住院诊查费 45 元/日、留观 47 元/日 不属于进门那笔）
          ③ 名称含「仅限6岁及以下儿童使用」（那是儿童专用档位）
          ④ 名称含「加收」（加收是叠加在基础项上的增量，单独列出来会被当成总价）
          ⑤ 名称含「住院」「留观」（不属于门诊挂号）

本模块不调模型、不联网、不写任何文件，纯函数；给 /api/visit-fee 用。
"""
from . import fee_table

TITLE = "挂号与诊查费"

# 这句话必须跟着数据一起发出去，前端不许自己编一份。
# 它要说清三件事：数据是哪来的、为什么这里不给总价、这些钱只是进门那几笔。
NOTE = ("下面是挂号与诊查的单价，价格取自收费目录，按项目一条一条算。"
        "一次就诊通常还会做检查、化验、治疗、买药，所以这些数字不是这次看病的总花费。")

# 剔除规则（顺序有意义：一条记录可能同时命中多条，报告里会全部记下来）
RULES = (
    ("pending", "目录价为 0 且标着待确认（0 元代表还没定价，不是免费）",
     lambda it: bool(it.pending)),
    ("not-per-visit", "单位不是「次」（住院、留观按日计价，不算进门那笔）",
     lambda it: not _is_per_visit(it)),
    ("child-only", "名称含「仅限6岁及以下儿童使用」（儿童专用档位）",
     lambda it: "仅限6岁及以下儿童使用" in it.name),
    ("surcharge", "名称含「加收」（加收是叠加在基础项上的增量，不是总价）",
     lambda it: "加收" in it.name),
    ("inpatient", "名称含「住院」或「留观」（不属于门诊挂号）",
     lambda it: ("住院" in it.name) or ("留观" in it.name)),
)


def _is_per_visit(item):
    unit = (item.unit or "").strip()
    return unit in ("次", "人次", "每人次")


def _in_family(item):
    name = item.name or ""
    return ("挂号" in name) or ("诊查费" in name)


def _group(item):
    """给前端一个稳定的分组标签，纯按名称推，不改写名称本身。"""
    name = item.name or ""
    if "急诊" in name:
        return "急诊"
    if "网上" in name or "线上" in name or "互联网" in name:
        return "网上就诊"
    if "挂号" in name:
        return "挂号"
    if "中医" in name:
        return "中医门诊"
    return "门诊诊查"


def _to_entry(item):
    price = item.low if item.low is not None else 0.0
    high = item.high if item.high is not None else price
    return {
        "code": item.code,
        "name": item.name,
        "price": price,
        "price_high": high,
        "unit": item.unit,
        "group": _group(item),
        "note": item.note or "",
    }


def build(table=None):
    """返回档位清单 + 可复核的剔除统计。

    excluded 是「每条规则命中了几条记录」，一条记录可能同时命中多条规则，
    所以它的合计会大于 dropped；要判断"共看了几条、留了几条"看 family/dropped。
    table 不传就用成员3 真实目录；传进来是为了测试能喂固定样本。
    """
    if table is None:
        table, _drugs, _issues = fee_table.load_member3()

    items = []
    excluded = {}
    family = 0
    dropped = 0
    for it in table.items:
        if not _in_family(it):
            continue
        family += 1
        hit = [code for code, _why, fn in RULES if fn(it)]
        if hit:
            dropped += 1
            for code in hit:
                excluded[code] = excluded.get(code, 0) + 1
            continue
        items.append(_to_entry(it))

    # 按价格升序，同价按名称，保证每次返回顺序一致（前端与测试都依赖它）
    items.sort(key=lambda e: (e["price"], e["name"]))
    return {
        "title": TITLE,
        "note": NOTE,
        "count": len(items),
        "family_count": family,
        "dropped_count": dropped,
        "items": items,
        "excluded": excluded,
        "rules": [{"code": code, "why": why} for code, why, _fn in RULES],
    }


def explain(table=None):
    """把"哪些进了、哪些因为哪条规则没进"逐条打出来，给人工复核用（不进接口）。"""
    if table is None:
        table, _drugs, _issues = fee_table.load_member3()
    rows = []
    for it in table.items:
        if not _in_family(it):
            continue
        hit = [code for code, _why, fn in RULES if fn(it)]
        rows.append({
            "code": it.code,
            "name": it.name,
            "price": it.low,
            "unit": it.unit,
            "kept": not hit,
            "rules": hit,
        })
    rows.sort(key=lambda r: (not r["kept"], r["price"] or 0, r["name"]))
    return rows
