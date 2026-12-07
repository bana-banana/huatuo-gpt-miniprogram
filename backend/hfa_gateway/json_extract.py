# -*- coding: utf-8 -*-
"""非结构化文本转 JSON（API对接说明.md 第 4 节 方案 A）。

7B 中文医疗模型不会稳定输出纯 JSON，实测会出现：
  - 前面带一句"好的，以下是结果："
  - 包在 ```json ``` 代码块里
  - 用中文全角引号 “ ”
  - 末尾多一个逗号
  - 输出【病情摘要】式段落文本而非 JSON
所以解析器必须分层兜底，并把"原始输出"一起返回，方便失败时排查。
"""
import json
import re

# ---------- 文本清洗 ----------
_FULLWIDTH_MAP = {
    "“": '"', "”": '"', "‘": "'", "’": "'",
    "：": ":", "，": ",", "［": "[", "］": "]",
    "｛": "{", "｝": "}",
}


def _normalize(text):
    out = []
    for ch in text:
        out.append(_FULLWIDTH_MAP.get(ch, ch))
    return "".join(out)


def strip_code_fence(text):
    """去掉 ```json ... ``` 围栏，返回围栏内的内容；没有围栏则原样返回。"""
    m = re.search(r"```(?:json|JSON)?\s*(.*?)```", text, re.S)
    if m:
        return m.group(1).strip()
    return text.strip()


def strip_duplicate_brace(text):
    """去掉「助手前缀被模型重复了一遍」造成的畸形开头。

    背景：出小结时我们会先替模型写一个左花括号（config.LLM_JSON_PREFILL），
    大多数情况下模型顺着往下写，得到正常的 {"病情摘要": ...}。
    但实测偶发它会把这个括号再吐一遍，变成 `{。{"病情摘要":"...`——
    解析器仍能找到大括号配对、不会报错，于是整段嵌套 JSON 被当成
    「病情摘要」的字符串值塞进去（out/try-yue.txt 第 39 行就是这个）。

    判据：左花括号后面允许紧跟 " 或 }（正常对象）；若后面是别的字符
    （标点、汉字、第二个 {），说明这个括号是多余的，从下一个 { 开始重新解析。
    """
    s = (text or "").lstrip()
    if not s.startswith("{"):
        return text
    i = 1
    while i < len(s) and s[i] in " \t\r\n":
        i += 1
    if i >= len(s) or s[i] in "\"}":
        return text                      # 正常 JSON 对象，不动
    j = s.find("{", 1)
    if j < 0:
        return text
    return s[j:]


def find_json_span(text):
    """从任意文本里抓第一个平衡的大括号片段（正确处理字符串里的括号与转义）。"""
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    return None


def _drop_trailing_commas(s):
    return re.sub(r",\s*([}\]])", r"\1", s)


def _strip_line_comments(s):
    return re.sub(r"(?m)^\s*//.*$", "", s)


# ---------- 主入口 ----------
def parse_json(raw, required_keys=None):
    """分层尝试把模型输出解析成 dict。

    返回 dict:
      {"ok": bool, "data": dict|None, "strategy": str, "errors": [str], "raw": str}

    strategy 记录哪一层成功，方便统计"模型到底多不守规矩"。
    """
    errors = []
    if not isinstance(raw, str):
        return {"ok": False, "data": None, "strategy": "input_not_str",
                "errors": ["输入不是字符串"], "raw": str(raw)}

    # 0) 先修「助手前缀被重复吐出来」的畸形开头，否则会把嵌套 JSON 当字段值
    _fixed = strip_duplicate_brace(raw)
    if _fixed is not raw and _fixed != raw:
        errors.append("已去掉重复的左花括号前缀")
        raw = _fixed

    candidates = []

    # 1) 原样
    candidates.append(("raw", raw.strip()))
    # 2) 去代码围栏
    fence = strip_code_fence(raw)
    if fence != raw.strip():
        candidates.append(("code_fence", fence))
    # 3) 抓大括号片段（在去围栏后的文本里抓）
    span = find_json_span(fence)
    if span:
        candidates.append(("brace_span", span))
        # 4) 修尾逗号
        fixed = _drop_trailing_commas(span)
        if fixed != span:
            candidates.append(("brace_span+fix_trailing_comma", fixed))
        # 5) 修全角引号/冒号
        norm = _normalize(span)
        if norm != span:
            candidates.append(("brace_span+normalize_fullwidth", _drop_trailing_commas(norm)))
    # 6) 全角大括号 ｛｝ 的情况：必须先整体归一化才找得到 span
    norm_all = _normalize(fence)
    if norm_all != fence:
        span_n = find_json_span(norm_all)
        if span_n:
            candidates.append(("normalize_all+brace_span", _drop_trailing_commas(span_n)))
    # 7) 去注释
    span2 = find_json_span(_strip_line_comments(fence))
    if span2 and span2 != span:
        candidates.append(("brace_span+strip_comments", _drop_trailing_commas(span2)))

    for strategy, text in candidates:
        if not text:
            continue
        try:
            data = json.loads(text)
        except Exception as e:
            errors.append("%s: %s" % (strategy, e.__class__.__name__))
            continue
        if not isinstance(data, dict):
            errors.append("%s: 解析结果是 %s 而非 dict" % (strategy, type(data).__name__))
            continue
        missing = [k for k in (required_keys or []) if k not in data]
        if missing:
            errors.append("%s: 缺少必填字段 %s" % (strategy, ",".join(missing)))
            continue
        return {"ok": True, "data": data, "strategy": strategy, "errors": errors, "raw": raw}

    return {"ok": False, "data": None, "strategy": "all_failed", "errors": errors, "raw": raw}


def plan_from_free_text(raw):
    """价格链路专用：把模型输出解析成"项目清单"。

    模型有时不按 JSON 输出，而是给【费用明细表】式的 Markdown 表格或列表。
    这里做最后兜底：抽出项目名，价格一律丢弃（价格必须来自本地费用表，不由模型生成）。
    """
    items = []
    text = strip_code_fence(_normalize(raw))
    # Markdown 表格行：| 项目 | 价格 | 说明 |
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 2:
            continue
        name = cells[0]
        if not name or set(name) <= set("-: "):
            continue
        if name in ("项目", "项目名称", "检查项目"):
            continue
        items.append({"项目名称": _clean_item(name), "数量": 1, "是否必需": "",
                      "备注": "从模型输出的表格兜底提取"})
    # 列表行：- 口腔检查 / 1. 补牙
    if not items:
        for line in text.splitlines():
            line = line.strip()
            m = re.match(r"^(?:[-*·]|\d+[.、)])\s*(.+)$", line)
            if not m:
                continue
            name = m.group(1)
            # 去掉价格括号与说明
            name = re.split(r"[（(：:]", name)[0]
            name = _clean_item(name)
            if 2 <= len(name) <= 20:
                items.append({"项目名称": name, "数量": 1, "是否必需": "",
                              "备注": "从模型输出的文本兜底提取"})
    return items


def _clean_item(name):
    name = re.sub(r"[\[\]【】*`]", "", name)
    name = re.sub(r"\s+", "", name)
    return name.strip()


# ===========================================================================
# 【】标签格式解析（实测发现：这是本模型最稳定、最愿意输出的格式）
# ---------------------------------------------------------------------------
# 背景：成员2 的基础 Prompt 明确定义了
#     【病情摘要】【风险提示】【建议科室】【就诊紧急度】【就诊提示】
# 这五个标签的输出格式。实测 7B 模型即使被要求输出 JSON，也仍然按这个格式答
# （见 out/verify-json-round1.md、out/diag-one.md）。与其和模型的格式偏好对抗，
# 不如把这种"半结构化文本"解析成 JSON —— 这正是本项目"非结构化文本转 JSON"
# 要解决的问题，而且比逼模型吐 JSON 稳定得多。
# ===========================================================================
LABEL_ALIASES = {
    "病情摘要": ["病情摘要", "症状摘要", "病情总结", "摘要", "主要情况", "病情描述"],
    "风险提示": ["风险提示", "风险提醒", "风险", "警示", "高危提示", "注意事项提醒"],
    "建议科室": ["建议科室", "推荐科室", "科室建议", "就诊科室", "建议就诊科室", "科室"],
    "就诊紧急度": ["就诊紧急度", "紧急度", "紧急程度", "就诊紧迫性", "就医紧急度", "紧迫程度"],
    "就诊提示": ["就诊提示", "就诊建议", "准备事项", "就诊准备", "就医提示", "温馨提示"],
}

_URGENCY_VALUES = ["立即急诊/拨打 120", "建议尽快就医（1~3 天内）", "常规门诊即可"]


def _split_list(text):
    """把一段话拆成数组：按换行、顿号、分号、逗号、项目符号切。"""
    if not text:
        return []
    parts = re.split(r"[\n\r]+|(?<=[；;])\s*|(?<=、)\s*|^\s*[·•\-*]\s*", text)
    out = []
    for p in parts:
        p = re.sub(r"^\s*(?:\d+[.、)]|[·•\-*])\s*", "", p or "").strip()
        p = p.strip("：: ，,、。.；;")
        if len(p) >= 1:
            out.append(p)
    return out


def parse_labeled_sections(raw):
    """解析【标签】内容 形式的半结构化输出。

    返回与 parse_json 相同的结构：{"ok","data","strategy","errors","raw"}，
    以便上游无差别使用。
    """
    errors = []
    if not raw:
        return {"ok": False, "data": None, "strategy": "empty", "errors": ["输入为空"], "raw": raw}

    text = strip_code_fence(raw)
    # 注意：这里**不能**用 _normalize()，那会把中文全角逗号/冒号换成半角，破坏正文。
    # 只把 markdown 加粗的标签形式统一成【】形式。
    text = re.sub(r"\*\*([^*\n]{1,12})\*\*", r"【\1】", text)
    text = re.sub(r"__([^_\n]{1,12})__", r"【\1】", text)

    # 同时匹配 【标签】 与 [标签] 两种写法
    pat = re.compile(r"[【\[]([^】\]]{1,12})[】\]]")
    marks = [(m.start(), m.end(), m.group(1).strip()) for m in pat.finditer(text)]
    if not marks:
        return {"ok": False, "data": None, "strategy": "no_label",
                "errors": ["输出里没有【】标签"], "raw": raw}

    sections = {}
    for i, (s, e, label) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else len(text)
        body = text[e:end]
        body = re.sub(r"^\s*[：:]\s*", "", body).strip()
        # 同一个标签出现多次时合并
        if label in sections:
            sections[label] += "\n" + body
        else:
            sections[label] = body

    # 标签名 -> 标准字段
    data = {}
    for std, aliases in LABEL_ALIASES.items():
        for a in aliases:
            if a in sections and sections[a].strip():
                data[std] = sections[a].strip()
                break
    if not data:
        return {"ok": False, "data": None, "strategy": "no_known_label",
                "errors": ["识别到标签但没有一个是已知字段：%s" % list(sections.keys())],
                "raw": raw}

    # 字段后处理
    if "建议科室" in data:
        v = data["建议科室"]
        if isinstance(v, str):
            vals = _split_list(v)
            vals = [re.sub(r"[（(].*?[）)]", "", x).strip() for x in vals]
            vals = [x for x in vals if 2 <= len(x) <= 20]
            data["建议科室"] = vals[:3] if vals else [v[:20]]

    if "就诊提示" in data:
        v = data["就诊提示"]
        if isinstance(v, str):
            data["就诊提示"] = _split_list(v)[:8]

    if "就诊紧急度" in data:
        v = str(data["就诊紧急度"])
        picked = None
        if "120" in v or "急诊" in v or "立即" in v or "马上" in v:
            picked = "立即急诊/拨打 120"
        elif "尽快" in v or "3 天" in v or "三天" in v or "1~3" in v or "一周内" in v or "及时" in v:
            picked = "建议尽快就医（1~3 天内）"
        elif "常规" in v or "普通" in v or "门诊" in v:
            picked = "常规门诊即可"
        data["就诊紧急度"] = picked or v.strip()[:40]

    if "风险提示" not in data:
        data["风险提示"] = "未发现明显高危信号"
    if "病情摘要" not in data:
        # 用第一个已知字段兜底，避免字段缺失
        first = next(iter(data.values()))
        data["病情摘要"] = (first if isinstance(first, str) else "、".join(first))[:200]

    return {"ok": True, "data": data, "strategy": "labeled_sections",
            "errors": errors, "raw": raw, "labels_found": list(sections.keys())}


def parse_any(raw, required_keys=None):
    """先按 JSON 解析，失败再按【】标签解析，最后用规则抽取兜底。

    实测（out/verify-json-round3.md）10 次里有 4 次模型既不给 JSON、也不给【】标签，
    只回一段自然语言（"我建议你去看口腔科…请在1~3天内尽快就医"），甚至有 1 次直接
    复读 system prompt 末句。对这类输出，JSON 与标签解析都无能为力，只能靠关键词规则
    从文本里抽字段——这就是"非结构化文本转 JSON"最朴素也最必要的兜底。
    """
    r = parse_json(raw, required_keys=required_keys)
    if r["ok"]:
        return r
    r2 = parse_labeled_sections(raw)
    if r2["ok"]:
        r2["json_attempt_errors"] = r["errors"] + [r["strategy"]]
        if required_keys:
            missing = [k for k in required_keys if k not in r2["data"]]
            if missing:
                r2["ok"] = False
                r2["errors"] = ["labeled 解析缺少字段：%s" % ",".join(missing)]
                return r2
        return r2
    r3 = extract_by_rules(raw, required_keys=required_keys)
    if r3["ok"]:
        r3["json_attempt_errors"] = r["errors"] + [r["strategy"]]
        r3["labeled_errors"] = r2["errors"]
        return r3
    r["labeled_errors"] = r2["errors"]
    r["rule_errors"] = r3["errors"]
    return r


# ---------------------------------------------------------------------------
# 第三层：规则抽取（自然语言 → 结构化）
# ---------------------------------------------------------------------------
# 科室词表：与 knowledge/departments.md 保持一致的常见科室（含口语别称）
DEPT_VOCAB = [
    ("心血管内科", ["心血管", "心脏内科", "心内科"]),
    ("急诊科", ["急诊"]),
    ("口腔科", ["口腔", "牙科", "牙体牙髓", "牙周"]),
    ("呼吸内科", ["呼吸内科", "呼吸科"]),
    ("消化内科", ["消化内科", "消化科", "胃肠"]),
    ("神经内科", ["神经内科"]),
    ("妇科", ["妇科", "妇产科"]),
    ("产科", ["产科"]),
    ("儿科", ["儿科", "小儿科"]),
    ("发热门诊", ["发热门诊"]),
    ("骨科", ["骨科", "关节外科"]),
    ("眼科", ["眼科"]),
    ("耳鼻喉科", ["耳鼻喉"]),
    ("皮肤科", ["皮肤科"]),
    ("内分泌科", ["内分泌"]),
    ("普通内科", ["内科"]),
    ("体检中心", ["体检"]),
]

URGENCY_RULES = [
    ("立即急诊/拨打 120", ["立即急诊", "立即就医", "马上就医", "拨打 120", "急救", "急诊"]),
    ("建议尽快就医（1~3 天内）", ["尽快就医", "1~3天", "1-3天", "三天内", "3天内", "及时就医", "尽早"]),
    ("常规门诊即可", ["常规门诊", "普通门诊", "正常门诊", "择期"]),
]

_GREETING = re.compile(
    r"^\s*(?:你好|您好|嗨|hi|hello)[！!，,。.\s]*|"
    r"^\s*(?:根据你提供的信息|根据您提供的信息|根据您的描述|根据你的描述)[，,：:]?\s*")


def _pick_departments(text):
    found = []
    for std, aliases in DEPT_VOCAB:
        for a in aliases:
            if a in text:
                if std not in found:
                    found.append(std)
                break
    # 「内科」是泛称，有具体内科时去掉它
    if "普通内科" in found and len(found) > 1:
        found = [f for f in found if f != "普通内科"]
    return found[:3]


def _pick_urgency(text):
    for val, kws in URGENCY_RULES:
        if any(k in text for k in kws):
            return val
    return None


def _pick_tips(text):
    tips = []
    for sent in re.split(r"[。！？\n]", text):
        s = sent.strip(" 　·•-*")
        if not s:
            continue
        if any(k in s for k in ("携带", "带上", "准备", "记得", "请确保", "需要提供")):
            s = _GREETING.sub("", s).strip("：:，, ")
            if 4 <= len(s) <= 80:
                tips.append(s)
    return tips[:6]


def _summary(text, max_len=120):
    body = _GREETING.sub("", text.strip())
    sents = [s.strip() for s in re.split(r"[。！？\n]", body) if s.strip()]
    out = ""
    for s in sents:
        if any(k in s for k in ("建议", "携带", "带上", "准备", "希望", "祝")):
            continue
        out += s + "。"
        if len(out) >= 30:
            break
    if not out:
        out = body[:max_len]
    return out[:max_len]


def extract_by_rules(raw, required_keys=None):
    """从纯自然语言回答里抽字段。抽不到核心字段就返回 ok=False。"""
    if not raw or not raw.strip():
        return {"ok": False, "data": None, "strategy": "rule_extract",
                "errors": ["输入为空"], "raw": raw}
    text = strip_code_fence(raw)
    if len(text.strip()) < 8:
        return {"ok": False, "data": None, "strategy": "rule_extract",
                "errors": ["文本太短，无法抽取"], "raw": raw}

    depts = _pick_departments(text)
    urgency = _pick_urgency(text)
    # 复读 system prompt 末句的情况：既没科室也没紧急度 → 判失败，交给上游重试/降级
    if not depts and not urgency:
        return {"ok": False, "data": None, "strategy": "rule_extract",
                "errors": ["既无科室也无紧急度关键词（可能是复读指令或空回答）"], "raw": raw}

    data = {
        "病情摘要": _summary(text),
        "风险提示": "未发现明显高危信号",
        "建议科室": depts or ["普通内科"],
        "就诊紧急度": urgency or "常规门诊即可",
        "就诊提示": _pick_tips(text) or ["携带身份证件", "携带既往病历与检查报告"],
    }
    if required_keys:
        missing = [k for k in required_keys if k not in data]
        if missing:
            return {"ok": False, "data": None, "strategy": "rule_extract",
                    "errors": ["规则抽取缺少字段：%s" % ",".join(missing)], "raw": raw}
    return {"ok": True, "data": data, "strategy": "rule_extract",
            "errors": [], "raw": raw, "low_confidence": True}
