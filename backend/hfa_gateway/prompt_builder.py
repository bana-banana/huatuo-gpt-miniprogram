# -*- coding: utf-8 -*-
"""Prompt 上下文组装（API对接说明.md 第 3 节：成员4 负责）。

组装结构（严格照交接文档给的模板）：
    [基础 Prompt 全文]
    ## 本地知识库参考（来自检索）
    {检索到的科室、症状映射内容}
    ## 追加要求
    本次请严格按以下 JSON Schema 输出：{schema}

工程约束（实测得出，见交付说明第 4 节）：
  模型上下文只有 4096 tokens，基础 Prompt 已占约 600 tokens，
  因此知识库注入必须限长，否则会被服务端截断或直接 400。
"""
import json
import os

from . import config


# ---------------- token 估算 ----------------
def estimate_tokens(text):
    """粗估 token 数。Baichuan / HuatuoGPT2 词表下中文约 1 字 1 token，
    ASCII 约 4 字符 1 token。偏保守（宁可高估），用于控制注入量。"""
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return int(cjk * 1.0 + other / 3.0) + 1


def truncate_by_tokens(text, max_tokens, note="……（内容过长已截断）"):
    """按估算 token 截断文本，尽量在行边界截断。"""
    if estimate_tokens(text) <= max_tokens:
        return text
    lines = text.splitlines()
    kept, used = [], 0
    for ln in lines:
        t = estimate_tokens(ln) + 1
        if used + t > max_tokens:
            break
        kept.append(ln)
        used += t
    return "\n".join(kept) + "\n" + note


# ---------------- 基础 Prompt ----------------
_cache = {}


def load_base_prompt(path):
    """读成员2 交付的 Prompt 文件。带缓存，避免每轮读盘。"""
    if path in _cache:
        return _cache[path]
    if not os.path.exists(path):
        raise FileNotFoundError("基础 Prompt 不存在：%s（请确认 华佗GPT 目录结构未被移动）" % path)
    with open(path, encoding="utf-8") as f:
        text = f.read()
    _cache[path] = text
    return text


# ---------------- JSON Schema ----------------
TRIAGE_SCHEMA = {
    "病情摘要": "字符串，2~3 句话概括主要症状、持续时间和严重程度",
    "风险提示": "字符串；无高危信号写“未发现明显高危信号”",
    "建议科室": ["字符串，1~2 个科室名称"],
    "就诊紧急度": "字符串，必须是以下三选一之一",
    "就诊提示": ["字符串，需要携带或注意的事项"],
}

PRICE_PLAN_SCHEMA = {
    "就诊目的": "字符串，简述用户要看的病或项目",
    "建议科室": ["字符串，1~2 个科室"],
    "项目清单": [
        {
            "项目名称": "字符串，与本地收费项目的命名尽量一致",
            "数量": "整数",
            "是否必需": "字符串：必需 / 可选",
            "备注": "字符串，为什么需要这一项",
        }
    ],
}

SCHEMA_INSTRUCTION_LINE = "你的全部回复必须是一个 JSON 对象，不要输出任何其他文字。"


def _schema_block(schema_dict):
    return (SCHEMA_INSTRUCTION_LINE + "\n" +
            json.dumps(schema_dict, ensure_ascii=False, indent=2))


# ---------------------------------------------------------------------------
# 为什么需要"压制段"（实测结论，见 out/verify-json.md 第一轮）
# 成员2 的两份基础 Prompt 结尾都写着「现在开始，请用一句话问候并询问用户的主要症状」，
# 这是位置最靠后的强指令。7B 模型会把它当成当前任务，于是：
#   · 忽略我们追加的 JSON 要求，直接问候+追问；
#   · 或者按基础 Prompt 里【病情摘要】那种【】格式输出纯文本。
# 第一轮 10 次只有 3 次解析成功（30%）。因此在严格 JSON 模式下必须显式声明
# 「本次不是对话开始」并点名作废那句话，同时给一个 few-shot 例子。
# ---------------------------------------------------------------------------
_SUPPRESS_TRIAGE = (
    "\n## 追加要求（本条优先级高于上文全部内容）\n"
    "本次调用**不是对话的开始**，而是「信息已经收集完毕、现在出初诊小结」的一次系统调用。因此：\n"
    "1. 上文最后那句“现在开始，请用一句话问候并询问用户的主要症状”**在本次调用中不适用，请忽略它**。\n"
    "2. 不要问候、不要说“你好”、不要追问、不要输出任何解释性文字或说明。\n"
    "3. 上文【病情摘要】【风险提示】【建议科室】【就诊紧急度】【就诊提示】是**内容要求**，"
    "本次请把这些内容按下面给的 JSON 格式输出（程序要按字段读取）。\n"
    "4. 优先输出 JSON，回复的第一个字符必须是 { ，最后一个字符必须是 } ，不要用 ``` 代码块包裹。\n"
    "   如果你确实无法生成完整 JSON，就退而用【病情摘要】…【就诊提示】…这样的标签逐行输出，"
    "同样有效，但**不要只写一段自然语言**。\n"
)

# 对话（追问）阶段的补充要求。
# 为什么需要：实测港粤用户问「大概要几钱」，模型自由发挥答「几百元到几千元」——
# 这违反了本项目「价格绝不由模型生成」的红线；同一轮里它还把深圳写成「深澤」、
# 编出一个不存在的「心臟導航檢查」。这三个毛病都来自"没人约束时的自由散文"。
_CHAT_STAGE = (
    "\n## 对话阶段补充要求（优先级高于上文全部内容）\n"
    "1. **绝对不要给出任何具体费用、价格或价格区间**（例如“几百元到几千元”）。"
    "价格一律由系统按本地收费数据表核算，你写出来会误导用户；"
    "用户问价钱时，回答「稍后系统会给您列出本地收费明细」即可。\n"
    "2. 一次最多追问 2 个问题，优先补齐：症状持续多久、严重程度、既往病史、正在服用什么药。\n"
    "3. 不要编造医院名称、医生姓名或不存在的检查项目；没有把握的检查项目宁可不提。\n"
    "4. 回答控制在 150 字以内，不要输出一大段通用健康建议。\n"
    "5. 费用对比、医院/专家擅长、预约、等待时间及来源由第二版资料检索分支回答。"
    "未提供检索记录时，不得编造金额、医院可接诊能力、医生资历、预约渠道或排期。"
    "资料中的模拟病例不是当前患者事实；不得把预算周期当作等待时间。\n"
)

_SUPPRESS_PRICE = (
    "\n## 追加要求（本条优先级高于上文全部内容）\n"
    "本次调用**不是对话的开始**，而是「用户已说明就诊目的、现在出项目清单」的一次系统调用。因此：\n"
    "1. 上文最后那句“现在开始，请询问用户的主要症状或就诊目的”**在本次调用中不适用，请忽略它**。\n"
    "2. 不要问候、不要追问、不要寒暄、不要输出任何解释性文字。\n"
    "3. **绝对不要输出任何价格数字**——上文【费用明细表】里“参考价格区间”那一列本次不要填。\n"
    "   价格由后端查询本地收费数据库填写，你写了也会被丢弃。\n"
    "4. 回复的第一个字符必须是 { ，最后一个字符必须是 } 。不要用 ``` 代码块包裹。\n"
)

_FEWSHOT_TRIAGE = (
    "\n输出示例（照这个**格式**，内容必须换成你自己的判断）：\n"
    '{"病情摘要":"<2~3 句话：症状+持续时间+严重程度>",'
    '"风险提示":"<命中高危信号就写【高危信号】+依据；没有就写：未发现明显高危信号>",'
    '"建议科室":["<科室名>"],'
    '"就诊紧急度":"<三选一>",'
    '"就诊提示":["<要带的东西>"]}\n'
    "★ 上面尖括号里是占位说明，**不要原样抄**；示例里没有任何真实病例内容，"
    "所以你不能从示例里照搬病情——那会是严重的医疗错误。\n"
)

_FEWSHOT_PRICE = (
    "\n输出示例（照这个格式，只换成你自己的内容，注意没有任何价格数字）：\n"
    '{"就诊目的":"补牙","建议科室":["口腔科"],'
    '"项目清单":[{"项目名称":"口腔科检查","数量":1,"是否必需":"必需","备注":"初诊检查"},'
    '{"项目名称":"龋齿充填","数量":1,"是否必需":"必需","备注":"右上第二磨牙龋洞"},'
    '{"项目名称":"牙科X线片","数量":1,"是否必需":"可选","备注":"判断龋坏深度"}]}\n'
)


# ---------------- 组装 ----------------
def build_triage_prompt(kb_text="", strict_json=True):
    """病情初诊的 system prompt。

    strict_json=True：直接要求 JSON（用于"信息已足够、要出初诊小结"的那一轮）
    strict_json=False：保持自然对话（用于多轮追问阶段）
    """
    base = load_base_prompt(config.PROMPT_TRIAGE)
    parts = [base.rstrip()]

    if kb_text:
        room = config.KB_MAX_TOKENS
        parts.append("\n## 本地知识库参考（来自检索）\n" + truncate_by_tokens(kb_text, room))

    if strict_json:
        parts.append(
            _SUPPRESS_TRIAGE +
            "\n请严格按以下 JSON Schema 输出（字段名不得增删）：\n\n"
            + _schema_block(TRIAGE_SCHEMA) +
            "\n字段取值约束：\n"
            "· “就诊紧急度”只能取这三个值之一：\"立即急诊/拨打 120\"、\"建议尽快就医（1~3 天内）\"、\"常规门诊即可\"。\n"
            "· “建议科室”与“就诊提示”必须是字符串数组，不要写成一段话。\n"
            "· 不要给出具体处方药或剂量。\n"
            + _FEWSHOT_TRIAGE)
    else:
        parts.append(_CHAT_STAGE)
    return "\n".join(parts)


def build_price_prompt(kb_text="", strict_json=True, fee_catalog=""):
    """价格预测的 system prompt。

    关键设计（API对接说明.md 第 5 节）：**价格数字不让模型生成**，
    模型只输出项目清单，价格由后端查成员3 的费用表。

    fee_catalog：本地收费项目候选清单。**必须传**——实测不传的话模型会自己编项目名
    （「右上第二磨牙龋洞」「牙齿清洁」），后端匹配不上，价格链路直接瘫。
    """
    base = load_base_prompt(config.PROMPT_PRICE)
    parts = [base.rstrip()]

    if kb_text:
        parts.append("\n## 本地知识库参考（来自检索）\n" + truncate_by_tokens(kb_text, config.KB_MAX_TOKENS))

    if fee_catalog:
        parts.append("\n## 本地收费项目候选清单（来自检索）\n" +
                     truncate_by_tokens(fee_catalog, config.KB_MAX_TOKENS))

    if strict_json:
        parts.append(
            _SUPPRESS_PRICE +
            "\n请严格按以下 JSON Schema 输出（字段名不得增删）：\n\n"
            + _schema_block(PRICE_PLAN_SCHEMA) +
            "\n字段约束：\n"
            "· “项目清单”必须是数组，每个元素含 项目名称 / 数量 / 是否必需 / 备注 四个字段。\n"
            "· “项目名称”尽量使用医院常用命名（例如 口腔科检查、龋齿充填、超声波洁治、牙科X线片、心电图检查）。\n"
            "· “数量”是整数，“是否必需”只能是“必需”或“可选”。\n"
            + _FEWSHOT_PRICE)
    return "\n".join(parts)


def build_retry_prompt(base_system_prompt):
    """解析失败后的重试 system prompt：在原有基础上追加更强硬的约束。"""
    return (base_system_prompt.rstrip() + "\n\n## 上一次输出格式不合格\n"
            "请只输出JSON，不要有任何其他文字、不要 markdown 代码块、不要解释。"
            "第一个字符必须是 { ，最后一个字符必须是 } 。")


def context_budget_report(base_prompt_path, kb_text=""):
    """给联调用的上下文用量报告：基础Prompt / 知识库 / 输出预留 / 剩余。"""
    base = load_base_prompt(base_prompt_path)
    b = estimate_tokens(base)
    k = estimate_tokens(kb_text)
    total = b + k + config.LLM_RESERVED_OUTPUT_TOKENS
    return {
        "context_limit": config.LLM_CONTEXT_TOKENS,
        "base_prompt_tokens": b,
        "kb_tokens": k,
        "reserved_output_tokens": config.LLM_RESERVED_OUTPUT_TOKENS,
        "used": total,
        "remaining": config.LLM_CONTEXT_TOKENS - total,
        "ok": total <= config.LLM_CONTEXT_TOKENS,
    }
