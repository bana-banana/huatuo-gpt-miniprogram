# -*- coding: utf-8 -*-
"""HFA 后端统一配置。所有可调参数集中在这里，方便交接时修改。"""
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

# One explicitly selected provider for clinical, intent and review calls.
# Configuration is read on process start; changing it requires a gateway restart.
MODEL_CONFIG_PATH = os.environ.get('HFA_MODEL_CONFIG', '').strip()
_model_settings = {}
if MODEL_CONFIG_PATH:
    with open(MODEL_CONFIG_PATH, encoding='utf-8-sig') as _stream:
        _model_settings = json.load(_stream)
    if not isinstance(_model_settings, dict):
        raise ValueError('模型配置必须是 JSON 对象。')
LLM_PROVIDER = os.environ.get('HFA_MODEL_PROVIDER', _model_settings.get('provider', 'huatuo')).strip().lower()
if LLM_PROVIDER not in ('huatuo', 'openai'):
    raise ValueError('provider 只能为 huatuo 或 openai；不会自动回退模型。')
_provider_settings = _model_settings.get(LLM_PROVIDER, {})
if not isinstance(_provider_settings, dict):
    raise ValueError('选中模型的配置必须是 JSON 对象。')


def _base_url(value, cloud=False):
    base = str(value).strip().rstrip('/')
    parts = urlsplit(base)
    if (parts.scheme not in ('http', 'https') or not parts.hostname or parts.username
            or parts.password or parts.query or parts.fragment):
        raise ValueError('模型 base_url 必须是不含账号、查询参数或片段的 HTTP(S) 地址。')
    if cloud and parts.scheme != 'https' and parts.hostname not in ('localhost', '127.0.0.1', '::1'):
        raise ValueError('云端模型必须使用 HTTPS，避免明文发送 API 密钥。')
    if cloud and not parts.path.rstrip('/').endswith('/v1'):
        raise ValueError('OpenAI base_url 必须以 /v1 结尾，例如 https://api.openai.com/v1。')
    return base

COMPREHEND_ENABLED = os.environ.get("HFA_COMPREHEND", "1") != "0"
COMPREHEND_TIMEOUT_SEC = float(os.environ.get("HFA_COMPREHEND_TIMEOUT_SEC", "12.0"))
COMPREHEND_MAX_TOKENS = int(os.environ.get("HFA_COMPREHEND_MAX_TOKENS", "200"))

# ---------- 本地华佗 / 云端 GPT：不跨 provider 自动回退 ----------
LLM_MODEL_FAMILY = LLM_PROVIDER
OPENAI_API_KEY_ENV = str(_provider_settings.get('api_key_env', 'OPENAI_API_KEY')).strip()
OPENAI_API_KEY = os.environ.get(OPENAI_API_KEY_ENV, '').strip() if LLM_PROVIDER == 'openai' else ''
OPENAI_REASONING_EFFORT = str(_provider_settings.get('reasoning_effort', '')).strip()
OPENAI_MAX_COMPLETION_TOKENS = int(_provider_settings.get('max_completion_tokens', 2048))
if OPENAI_MAX_COMPLETION_TOKENS <= 0:
    raise ValueError('max_completion_tokens 必须大于 0。')
if LLM_PROVIDER == 'huatuo':
    LLM_BASE_URL = _base_url(os.environ.get('HFA_LLM_BASE', _provider_settings.get('base_url', 'http://127.0.0.1:8080')))
    LLM_MODEL_ID = 'HuatuoGPT2-7B-Q4_K'
    LLM_CHAT_PATH = '/v1/chat/completions'
    LLM_HEALTH_PATH = '/health'
else:
    # Do not reuse HFA_LLM_BASE: an old local setting must not redirect cloud credentials.
    LLM_BASE_URL = _base_url(os.environ.get('HFA_OPENAI_BASE', _provider_settings.get('base_url', 'https://api.openai.com/v1')), cloud=True)
    LLM_MODEL_ID = str(os.environ.get('HFA_OPENAI_MODEL', _provider_settings.get('model', ''))).strip()
    LLM_CHAT_PATH = '/chat/completions'
    LLM_HEALTH_PATH = '/models'

# 采样参数：与 API对接说明.md 第 1 节保持一致
LLM_TEMPERATURE = 0.3
LLM_TOP_K = 5
LLM_TOP_P = 0.85
LLM_REPEAT_PENALTY = 1.1

# 超时与重试（API对接说明.md 第 6 节：单请求建议超时 >= 300 秒）
LLM_TIMEOUT_SEC = int(os.environ.get("HFA_LLM_TIMEOUT", "600"))
LLM_MAX_RETRIES = 1              # 失败后重试 1 次
LLM_RETRY_BACKOFF_SEC = 2.0      # 重试前等待
LLM_HEALTH_TIMEOUT_SEC = 5

# 模型上下文 4096 tokens（启动参数 -c 4096）
LLM_CONTEXT_TOKENS = 4096
# 为输出预留的 token 数；剩余空间才允许用于注入知识库
LLM_RESERVED_OUTPUT_TOKENS = 500
# 知识库注入的硬上限（token 估算值），防止撑爆上下文
KB_MAX_TOKENS = 900
# 是否把知识库的「症状表现」整列注入 Prompt。
# 实测（2026-10-22，各 10 个场景）：
#   注入症状列  → 科室命中 8/9，但病情摘要被整段照抄 3/10（照抄的会被 echo_guard 换成用户原话）
#   不注入症状列 → 摘要照抄降到 2/10，但科室命中掉到 6/9
# 结论：**科室命中更重要（用户直接看它），照抄有兜底能接住**，所以默认保持注入。
# 想试另一种口径：设环境变量 HFA_KB_SYMPTOM=0。
KB_INCLUDE_SYMPTOM = os.environ.get("HFA_KB_SYMPTOM", "1") == "1"

# ---------- JSON 格式约束：助手前缀 ----------
# 出小结时，在用户话后面垫一条「助手已经写了个 {」的消息，模型就会顺着写 JSON。
# 这是三试三败之后唯一有效的办法（response_format 必 400、GBNF 吐空白、
# 提示词压制不稳），实测结构化 0/10 → 10/10 且耗时更短。设成 "" 即关闭。
LLM_JSON_PREFILL = "{"
# 解析失败重试时用的前缀（更硬一格：连第一个键名都替它写好）
LLM_JSON_PREFILL_RETRY = '{\n  "病情摘要": "'
LLM_JSON_PREFILL_PRICE = "{"
LLM_JSON_PREFILL_PRICE_RETRY = '{\n  "项目清单": ['

# ---------- 项目根目录 ----------
PROJECT_ROOT = os.environ.get("HFA_MODEL_DIR") or str(Path(__file__).resolve().parents[1])
MODEL_ENABLED = os.environ.get("HFA_ENABLE_MODEL", "0") == "1"
PROMPT_TRIAGE = os.path.join(PROJECT_ROOT, "prompts", "病情初诊_Prompt.txt")
PROMPT_PRICE = os.path.join(PROJECT_ROOT, "prompts", "价格预测_Prompt.txt")

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KB_DIR = os.environ.get("HFA_KNOWLEDGE_DIR") or os.path.join(HERE, "knowledge")
DEMO_DATA = Path(KB_DIR).resolve() == (Path(HERE) / "knowledge").resolve()
DATA_LABEL = "虚构联调示例" if DEMO_DATA else "本地导入目录"
FEE_TABLE_CSV = os.path.join(KB_DIR, "fee_items.csv")
DEPARTMENT_MD = os.path.join(KB_DIR, "departments.md")

# ---------- 网关 ----------
SERVER_HOST = os.environ.get("HFA_HOST", "127.0.0.1")
SERVER_PORT = int(os.environ.get("HFA_PORT", "8090"))

# ---------- 汇率（深港跨境：把人民币目录价折成港币看）----------
# 价格目录是内地医院的**人民币目录价**，香港用户关心的是「这一趟大概要带多少港币」。
# 这个乘数是所有金额共用的一个数，所以只放在后端一处，前端只负责展示。
# 它**不是结算汇率**：真实结算由医院/支付渠道按当日报价完成，这里只用于行前预算。
FX_ENABLED = os.environ.get("HFA_FX", "0") == "1"
FX_URL = os.environ.get("HFA_FX_URL", "https://open.er-api.com/v6/latest/CNY")
FX_TIMEOUT_SEC = int(os.environ.get("HFA_FX_TIMEOUT", "5"))
FX_TTL_SEC = int(os.environ.get("HFA_FX_TTL", str(6 * 3600)))   # 缓存 6 小时
# 兜底汇率：外部行情取不到、缓存也没有时用。2026-10-31 实测两个独立公开源
# （open.er-api.com 1.1761、api.exchangerate-api.com 1.18）基本一致。
FX_FALLBACK_CNY_TO_HKD = float(os.environ.get("HFA_FX_FALLBACK", "1.18"))
FX_FALLBACK_AS_OF = "2026-10-31"
FX_DISCLAIMER = "展示用参考汇率，不用于结算；实际以医院与支付渠道当日报价为准"

# 风险规则兜底。分两级：命中一级 → 立即急诊；命中二级 → 建议尽快就医。
# 依据成员2 的 Prompt「高危信号清单」，但按危害程度拆开——
#   胸痛/呼吸困难/意识模糊/呕血便血/肢体无力言语不清/孕妇出血 要立刻处理；
#   「持续高热超 3 天不退」更贴近「1~3 天内尽快就医」，不必打 120。
# 为什么必须做：实测模型自己判紧急度的准确率只有 2/10（out/ab-baseline.md），
# 咳血被判成「常规门诊」、孕期腹痛出血被判成「尽快就医」——医疗场景不能接受。
# 注：这里收口语写法（「大便带血」「拉血」）而不是靠"允许中间插字"去覆盖，
# 因为放宽匹配会把「顺便**查个**血」当成「便血」（实测把慢病复诊误判成急诊）。
RISK_IMMEDIATE = [
    "胸痛", "胸闷", "呼吸困难", "喘不上气", "气短", "意识模糊", "昏迷", "昏厥", "晕倒",
    "剧烈腹痛", "肚子剧痛", "呕血", "吐血", "便血", "血便", "黑便", "大便带血",
    "大便有血", "拉血",
    "肢体无力", "说不出话", "口角歪斜", "言语不清", "偏瘫", "严重外伤", "大出血",
    "剧烈头痛", "抽搐", "孕妇腹痛", "阴道出血", "见红", "胎动减少",
    "咯血", "咳血", "痰带血", "痰中有血", "血丝",
]
RISK_SOON = [
    "高热", "高热不退", "持续高热", "发烧", "发热", "气促", "持续咳", "久咳", "咳了",
    "消瘦", "体重下降", "头晕", "心悸", "浮肿", "水肿", "麻木", "反复",
    # 低血糖相关：心慌/手抖/冷汗/乏力 是典型组合（尤其空腹或运动后），
    # 归「尽快就医」而不是「立即急诊」——先测血糖，多数进食后可缓解。
    "心慌", "手抖", "冷汗", "出冷汗",
]
# 组合规则：发热 + 持续 3 天以上 → 至少「尽快就医」
FEVER_WORDS = ["发烧", "发热", "高热", "烧"]
DURATION_LONG = ["第二天", "第三天", "三日", "三天", "3天", "第四天", "四天", "4天",
                 "第五天", "五天", "一周", "礼拜", "两周", "两个礼拜"]

# 兼容旧引用
HIGH_RISK_KEYWORDS = RISK_IMMEDIATE + RISK_SOON

# ---------------- 固定答复的「模型开场白」----------------
# 用户 2026-11-08 反馈：「不要每次都全是模板回答……碰到陌生的对话信息就先调用一下内部模型
# 思考一下这到底属于什么问题、应该怎么回答，先用一段个性化的回答回复患者，
# 再附上准备好的一堆套话」。
#
# 所以：前置闸门命中的分支，可以**先让模型写一句贴合本问题的开场白**，再接原来的清单。
# 三条边界（都是刻意设的）：
#   1 只有 GUARD_OPENING_CATEGORIES 里的分支才走这一步。政策类（报销 / 医保 / 地址 / 发票 /
#     币种）一律**不调模型**——模型编一句「能报销」比说套话糟糕得多，医疗场景不能赌。
#   2 短问句不走（如「怎么预约」「去之前要带什么」）：这类问句模板本来就对得上，
#     白白多等十几秒纯属倒退。判据见 triage.GUARD_OPENING_MIN_CHARS。
#   3 模型写的开场白要过四道护栏，任何一道不过就退回模板原文，绝不让怪句子进患者界面。
GUARD_OPENING_ENABLED = os.environ.get("HFA_GUARD_OPENING", "1") != "0"
GUARD_OPENING_CATEGORIES = ("prep", "care_flow", "booking")
# ★ prep_advice（空腹/憋尿/经期/清肠/麻醉）**故意不在白名单里**：
#   实测「做B超前可以吃饭吗」时模型写出的开场白是「当然！」，后面又跟着「要空腹」——
#   一句话自相矛盾，而且错的那句排在前面。医疗禁忌这类硬事实只能由人手写，
#   模型可以润色措辞，不能替它下结论。
# 去标点后的字数少于这个数就不折腾模型（模板够用）
GUARD_OPENING_MIN_CHARS = int(os.environ.get("HFA_GUARD_OPENING_MIN_CHARS", "9"))
# 开场白最多多少字（超过直接丢弃，不截断——截断会留下半句话）
GUARD_OPENING_MAX_CHARS = int(os.environ.get("HFA_GUARD_OPENING_MAX_CHARS", "60"))
# 只给模型这么点输出预算：一句话，别让它展开
GUARD_OPENING_MAX_TOKENS = int(os.environ.get("HFA_GUARD_OPENING_MAX_TOKENS", "80"))
GUARD_OPENING_TIMEOUT_SEC = float(os.environ.get("HFA_GUARD_OPENING_TIMEOUT", "45"))

RISK_LEVELS = ["立即急诊/拨打 120", "建议尽快就医（1~3 天内）", "常规门诊即可"]
