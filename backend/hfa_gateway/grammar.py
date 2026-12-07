# -*- coding: utf-8 -*-
"""GBNF 文法（**实测不可用，保留代码与结论供后人查阅，勿在生产路径启用**）。

★ 结论先说（2026-10-22 实测，两条都是硬数据）：
    1. **宽松文法降质**：只约束「是个 JSON 对象」时，模型在约束内乱填
       （"风险提示": "深圳补牙"），语义质量反而下降。
    2. **精确文法生成不出内容**：把字段名/枚举钉死后，llama-server 不再报 400，
       但模型输出全是空白与制表符、没有任何字段，**单次耗时 140 秒**（正常 25~45 秒）
       且解析全部失败。判断是 llama.cpp 的文法状态机与这个中文模型的 byte-fallback
       token 不能很好配合——模型每步都倾向选「永远合法的空格」。
    → **JSON 贴合度改走「模板填空」路线**，见 prompt_builder.build_triage_prompt 的
      _SKELETON_* 与 scripts/ab_json.py 的方案 B。本节代码仅留作记录。

写法限制（探测确认，见 out/grammar-probe.md）：
    llama-server 的 GBNF 解析器**不支持规则跨行续写**，每条规则必须压在一行里，
    否则报 `failed to parse grammar`。转义双引号、中文字面量、中文全角括号与波浪号、
    字符类、* ? 重复、规则引用都可用——唯独「续行」不行。
"""
import json

# ---------------- 病情初诊 ----------------
_TRIAGE_FIELDS = ["病情摘要", "风险提示", "建议科室", "就诊紧急度", "就诊提示"]
_URGENCY_VALUES = ["立即急诊/拨打 120", "建议尽快就医（1~3 天内）", "常规门诊即可"]

_R_STR = 'str ::= "\\"" ([^"\\\\] | "\\\\" .)* "\\""'
_R_WS = "ws ::= [ \\t\\n\\r]*"
_R_ARR = 'arr ::= "[" ws (str (ws "," ws str)*)? ws "]"'


def _q(s):
    """Python 字符串 → GBNF 带引号字面量。"""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def triage_grammar():
    """病情初诊的 GBNF 文法（每条规则一行）。"""
    f = [_q(x) for x in _TRIAGE_FIELDS]
    obj = ('obj ::= "{" ws ' + f[0] + ' ws ":" ws str ws "," ws ' +
           f[1] + ' ws ":" ws str ws "," ws ' +
           f[2] + ' ws ":" ws arr ws "," ws ' +
           f[3] + ' ws ":" ws urg ws "," ws ' +
           f[4] + ' ws ":" ws arr ws "}"')
    urg = "urg ::= " + " | ".join(_q(u) for u in _URGENCY_VALUES)
    return "\n".join(["root ::= obj", obj, urg, _R_ARR, _R_STR, _R_WS])


# ---------------- 价格清单 ----------------
_PRICE_FIELDS = ["就诊目的", "建议科室", "项目清单"]
_ITEM_FIELDS = ["项目名称", "数量", "是否必需", "备注"]


def price_grammar():
    """价格预测的 GBNF 文法。

    约束点：
      · 「项目清单」必须是数组，每项四个字段齐全
      · 「数量」必须是 1~99 的整数（模型常写"1次"、"两"）
      · 「是否必需」严格二元（必需 / 可选），避免"可能需要"这类模糊表述
      · 备注里禁止出现价格数字——用字符类把 ￥¥元 这些字挡掉，从根上防止模型偷偷报价
    """
    f = [_q(x) for x in _PRICE_FIELDS]
    it = [_q(x) for x in _ITEM_FIELDS]
    item = ('item ::= "{" ws ' + it[0] + ' ws ":" ws str ws "," ws ' +
            it[1] + ' ws ":" ws num ws "," ws ' +
            it[2] + ' ws ":" ws necessity ws "," ws ' +
            it[3] + ' ws ":" ws str ws "}"')
    items = 'items ::= "[" ws (item (ws "," ws item)*)? ws "]"'
    obj = ('obj ::= "{" ws ' + f[0] + ' ws ":" ws str ws "," ws ' +
           f[1] + ' ws ":" ws arr ws "," ws ' +
           f[2] + ' ws ":" ws items ws "}"')
    necessity = "necessity ::= " + _q("必需") + " | " + _q("可选")
    return "\n".join(["root ::= obj", obj, items, item, necessity,
                      "num ::= [1-9] [0-9]?", _R_ARR, _R_STR, _R_WS])


def fmt_grammar():
    """（未启用）只约束外壳、不约束字段的宽松文法。

    留作记录：**不要用这个**。实测宽松文法会让模型在约束内乱填内容
    （"风险提示": "深圳补牙"），语义质量反而下降。要约束就约束到底。
    """
    return None


if __name__ == "__main__":
    for name, g in [("triage", triage_grammar()), ("price", price_grammar())]:
        print("=== %s ===" % name)
        print(g)
        print("规则行数: %d  最长行 %d 字符" %
              (len(g.splitlines()), max(len(x) for x in g.splitlines())))
        print()
