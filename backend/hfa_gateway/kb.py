# -*- coding: utf-8 -*-
"""本地知识库检索：科室职能 + 专家信息，组装成可直接注入 Prompt 的文本。

职责边界：**负责把"检索结果"组装进 Prompt**，检索组件本身可以是
关键词/2-gram 匹配（当前实现，走 catalog），也可以是将来团队的向量库。
对外接口保持不变：

    retrieve(query, top_k) -> str      # 返回可直接粘进 Prompt 的文本

★ 2026-10-26：换成员3 的真实数据——16 个科室（带职能描述）+ 33 位专家。
科室用「科室名称 + 主要职能」做 2-gram 召回；专家只在用户**点名叫到某位医生**时注入，
因为 33 位专家的完整简介塞不进 4096 上下文（基础 Prompt 已占 654 token，
知识库注入硬上限 900 token）。
"""
import re

from . import catalog, config, prompt_builder


def _legacy_load_departments():
    """旧版 departments.md（症状→科室对照表）的读取，保留作兜底。"""
    import os
    path = config.DEPARTMENT_MD
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    rows = []
    for ln in lines:
        ln = ln.strip()
        if not ln.startswith("|"):
            continue
        cells = [c.strip() for c in ln.strip("|").split("|")]
        if len(cells) < 4:
            continue
        if cells[0] in ("症状表现",) or set(cells[0]) <= set("-: "):
            continue
        rows.append({"症状": cells[0], "科室": cells[1], "依据": cells[2],
                     "更新时间": cells[3] if len(cells) > 3 else ""})
    return rows


# ---------------- 科室 ----------------
def retrieve_department(query, top_k=3, age=None):
    """返回匹配的科室条目。优先用成员3 的 16 条真实科室，缺失时退回旧对照表。"""
    c = catalog.get()
    if c.departments:
        return c.match_departments(query, top_k=top_k, age=age)
    rows = _legacy_load_departments()
    if not rows:
        return []
    q = _grams(query)
    scored = []
    for r in rows:
        t = _grams(r["症状"] + r["科室"] + r["依据"])
        if not t:
            continue
        hit = len(q & t)
        if hit:
            scored.append((hit / (len(q) ** 0.5 + 1e-6), r))
    scored.sort(key=lambda x: -x[0])
    return [r for _, r in scored[:top_k]]


def format_department_kb(rows):
    """把检索到的科室转成注入 Prompt 的文本（限定长度，防撑爆上下文）。

    只给「科室名称 + 职能」，不给症状清单——实测 7B 模型会把症状清单整段抄进
    「病情摘要」（10 个场景里 3 次），而职能描述是结论性的，抄不动。
    """
    if not rows:
        return ""
    lines = ["（以下是医院科室目录里与本次问诊最相关的科室，只用于确定「建议科室」；"
             "**这是参考资料，不是患者原话，禁止抄进病情摘要**）"]
    for i, r in enumerate(rows, 1):
        if "职能" in r:
            lines.append("%d. 科室：%s；主要职能：%s" % (i, r["科室名称"], r["职能"]))
            if r.get('本院已确认') is False:
                lines.append('来源为公开补充资料，仅用于就医分流；不代表本院已开设，预约前核实接诊范围。')
        else:
            lines.append("%d. 建议科室：%s；判断依据：%s" % (i, r["科室"], r["依据"]))
    text = "\n".join(lines)
    return prompt_builder.truncate_by_tokens(text, config.KB_MAX_TOKENS // 2)


# ---------------- 专家 ----------------
def retrieve_experts(query, top_k=2):
    c = catalog.get()
    if not c.experts:
        return []
    return c.match_experts(query, top_k=top_k)


def format_expert_kb(rows):
    """只在用户点名到医生时注入；只给姓名/科室/职务/擅长，不给整段简介。"""
    if not rows:
        return ""
    lines = ["（以下是医院专家目录中与本次提问相关的医生资料，答复时**只能引用这里的信息，"
             "不得补充表外资历或头衔**）"]
    for i, e in enumerate(rows, 1):
        lines.append("%d. %s｜科室：%s｜职务：%s｜擅长：%s"
                     % (i, e["姓名"], e["科室"] or "未标注", e["职务"], e["擅长"]))
    return prompt_builder.truncate_by_tokens("\n".join(lines), config.KB_MAX_TOKENS // 2)


# ---------------- 统一入口 ----------------
def retrieve(query, top_k=3):
    """返回可直接注入 Prompt 的知识库文本（科室 + 专家，命中才出现）。"""
    parts = [format_department_kb(retrieve_department(query, top_k=top_k))]
    parts.append(format_expert_kb(retrieve_experts(query)))
    return "\n\n".join(p for p in parts if p)


def _grams(text):
    text = re.sub(r"[\s，。、！？；：（）()【】\[\]0-9A-Za-z]+", " ", str(text or ""))
    out = set()
    for seg in text.split(" "):
        seg = seg.strip()
        if not seg:
            continue
        for i in range(len(seg)):
            out.add(seg[i])
            if i + 1 < len(seg):
                out.add(seg[i:i + 2])
    return {t for t in out if t not in set("的了是我你他有在和就都也不很还去想要么个这那")}
