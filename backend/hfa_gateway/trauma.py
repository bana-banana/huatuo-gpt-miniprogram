"""外伤识别共用一处：供意图闸门、信息槽位和小结安全兜底使用。"""
import re

# 仅扫描用户原话，不把模型猜测当作危险信号；测试逐词引用此表。
DANGER_SIGNALS = (
    "大出血",
    "流血不止",
    "止不住血",
    "昏迷",
    "意识不清",
    "叫不醒",
    "抽搐",
    "剧烈呕吐",
    "站不起来",
    "无法负重",
    "不能走路",
    "明显畸形",
    "骨头外露",
    "开放性伤口",
    "头部受伤",
    "撞到头",
    "高处坠落",
    "车祸",
    "髋部摔伤",
    "肢体麻木无力",
    "大小便失禁",
)

_INJURY = re.compile(
    r"摔(?:倒|跤|伤|了)?|跌倒|跌伤|外伤|骨折|骨裂|扭伤|崴(?:到|了)?脚|崴到?[^，。；\n]{0,2}脚"
    r"|擦破皮|擦破了皮|蹭破皮|划伤|割伤|撞到|磕到|脱臼|(?:被[^，。；\n]{0,8})?砸到|伤口|流血|出血"
    r"|头部受伤|高处坠落|车祸|骨头外露")
_INTERNAL_BLEEDING = re.compile(r"月经|经期|例假|阴道|白带|孕|便血|尿血|咳血|牙龈|鼻")
_NEGATION = r"(?:没有|并无|并未|否认|未见|不是|并非|冇|无|没|未)"
_NEG_MODIFIERS = r"(?:任何|明显|明确|发生过|发生|出现过|出现|有过|曾有|受过|曾经|曾|有)?的?"


def _negated(text, start):
    """Recognize direct denials and coordinated lists, stopping at new assertions.

    The former four-character window lost the denial in “没有发烧或外伤”.
    Restrict list scope to conjunctions so “没有发烧但摔伤了” stays positive.
    """
    before = re.split(r"[，。；;\n！？!?]|但是|不过|然而|可是|但|却", text[:start])[-1]
    if re.search(_NEGATION + _NEG_MODIFIERS + r"$", before):
        return True
    # A denied symptom can precede an injury in the same noun list. Do not
    # carry negation through a verb or a new time assertion into a real injury.
    coordinated = re.search(_NEGATION + r"([^，。；;\n！？!?]{1,24})$", before)
    if coordinated:
        items = re.split(r"以及|还有|或是|或者|或|和|及|与|、", coordinated.group(1))
        if len(items) > 1 and re.fullmatch(_NEG_MODIFIERS, items[-1]):
            return not any(re.search(r"现在|昨天|今天|刚才|后来|之后|受伤后|摔倒后|处理|治疗|止住", item) for item in items[:-1])
    return False

NEXT_STEP = "这类外伤在本平台收录的科室中没有对口科室，建议尽快去急诊或骨科门诊评估"


def danger_signals(text):
    """否定词只看信号前的短窗口；信号自身的「不/无」不能被误作否定。"""
    text = str(text or "")
    hits = []
    for signal in DANGER_SIGNALS:
        for match in re.finditer(re.escape(signal), text):
            if _negated(text, match.start()):
                continue
            hits.append(signal)
            break
    return hits


def has_trauma(text):
    for clause in re.split(r"[，。；;\n]", str(text or "")):
        for match in _INJURY.finditer(clause):
            if _negated(clause, match.start()):
                continue
            # 内出血/经期等不属于创伤出血，沿用原来的专科与风险规则。
            if match.group() == "出血" and _INTERNAL_BLEEDING.search(clause):
                continue
            return True
    return False
