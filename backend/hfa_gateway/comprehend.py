"""Bounded price comprehension. Model language is accepted only after grounding."""
import json
import os
import re
import threading
import time
from decimal import Decimal, InvalidOperation

from . import config, llm_client

__all__ = ['is_bare_lookup', 'evaluate', 'compose', 'grounded']
MODEL_TIMEOUT = 12.0
_model_slot = threading.BoundedSemaphore(1)
_INTENTS = ('问价', '抱怨价格', '比较价格', '砍价', '核实真假', '问收费规则', '其他')
_GRAMMAR = r'''root ::= ("问价" | "抱怨价格" | "比较价格" | "砍价" | "核实真假" | "问收费规则" | "其他") "\",\"points\":[],\"answer\":\"" [\u4e00-\u9fff，]{6,24} "。" [\u4e00-\u9fff，]{6,24} "。\"}"'''
_JUDGEMENT = re.compile(r'贵|便宜|合理|乱来|投诉|划算|真假|真的|做错|折|为什么|为何|怎么|标准|含药|医疗券|先导计划|自付|比|优惠|减免')
_FORBIDDEN = re.compile(r'编码|匹配|目录条数|档，按区间估算|覆盖\s*\d+\s*项|示例|演示|mock|测试|后端|接口|网关|字段|参数|要的[话]我可以|要不[要]我|需要的[话]我|去深圳|来深圳|过关|过境|来港|本院|我院|免费|(?<![\d.])0(?:\.0+)?\s*元|骨科|皮肤科|全科|(?<![\u4e00-\u9fff])外科')


def _enabled():
    return config.COMPREHEND_ENABLED and os.environ.get('HFA_COMPREHEND', '1') != '0'


def is_bare_lookup(text, named):
    if not _enabled():
        return True
    from .price import PRICE_ASK
    t = str(text or '').lower()
    names = []
    for it in named or []:
        names.append(it if isinstance(it, str) else it.get('名称', '') if isinstance(it, dict) else it[0])
    for name in sorted(names, key=len, reverse=True):
        t = t.replace(name.lower(), '')
    if _JUDGEMENT.search(t):
        return False
    for word in sorted(PRICE_ASK + ['请问', '麻烦', '谢谢', '请查询', '查一下', '查找', '我要', '我想', '查询', '目录里面的', '目录价', '要'], key=len, reverse=True):
        t = t.replace(word, '')
    t = re.sub(r'[\W_啊呢吧呀哦哈吗嘛]+', '', t)
    return len(t) <= 2


def evaluate(text, facts, context=None):
    if not _enabled() or not _model_slot.acquire(False):
        return None
    timeout = max(0.01, min(MODEL_TIMEOUT, config.COMPREHEND_TIMEOUT_SEC))
    # Only the caller reads the worker-local result. A late worker cannot touch sessions.
    done, output = threading.Event(), []
    system = ('理解患者的真实意图，贵是抱怨，比是比较，折扣是砍价，真的吗是核实，含药或资助是问规则。'
              '只输出JSON，intent选：' + '/'.join(_INTENTS)
              + '。三条约束：points空数组，answer两句，每句约十字，句子完整；'
              '只回应疑虑，不报价不提项目名；不编原因，不承诺优惠或资助。事实：'
              + facts.get('提示事实', '')[:90])[:400]
    user = text
    if context and getattr(context, 'last_ask_text', ''):
        user += '\n上次答复：' + context.last_ask_text[:160] + '\n换个角度解释，不重复上次答复。'
    def work():
        try:
            raw, _ = llm_client.chat_with_system(system, user,
                max_tokens=max(160, min(220, config.COMPREHEND_MAX_TOKENS)),
                temperature=0, max_retries=0, timeout=timeout,
                extra_body={'grammar': _GRAMMAR},
                assistant_prefix='{"intent":"')
            raw = raw.strip()
            if not raw.startswith('{'):
                raw = '{"intent":"' + raw
            result = json.loads(raw)
            if (isinstance(result, dict) and result.get('intent') in _INTENTS
                    and isinstance(result.get('points'), list) and isinstance(result.get('answer'), str)):
                output.append(result)
        except Exception:
            pass
        finally:
            _model_slot.release()
            done.set()
    start = time.monotonic()
    threading.Thread(target=work, daemon=True).start()
    if not done.wait(timeout) or not output:
        return None
    return dict(output[0], elapsed_sec=round(time.monotonic() - start, 3))


def _decimal(value):
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _chinese(value):
    digits = dict(zip('零一二三四五六七八九', range(10)))
    digits.update({'两': 2, '〇': 0})
    value = value.replace('点', '.')
    if '.' in value:
        a, b = value.split('.', 1)
        return _chinese(a) + Decimal('0.' + ''.join(str(digits[c]) for c in b))
    total = section = number = 0
    for c in value:
        if c in digits:
            number = digits[c]
        else:
            unit = {'十': 10, '百': 100, '千': 1000, '万': 10000, '亿': 100000000}[c]
            if unit < 10000:
                section += (number or 1) * unit
            else:
                total += (section + number) * unit
                section = 0
            number = 0
    return Decimal(total + section + number)


def grounded(reply, facts):
    if not isinstance(reply, str) or not reply.strip() or _FORBIDDEN.search(reply):
        return False
    allowed = {_decimal(v) for v in facts.get('金额白名单', [])}
    # Remove only verified names first: Z250/3M and CT names contain non-price numbers.
    rest = reply
    names = facts.get('项目名白名单', [])
    for name in sorted(names, key=len, reverse=True):
        rest = re.sub(re.escape(name), '', rest, flags=re.I)
    for amount in re.findall(r'[¥￥]?\s*(\d+(?:\.\d+)?)', rest):
        if _decimal(amount) not in allowed or _decimal(amount) == 0:
            return False
    for amount in re.findall(r'([零〇一二两三四五六七八九十百千万亿点]+)(?:元|块|圆)', rest):
        try:
            if _chinese(amount) not in allowed or _chinese(amount) == 0:
                return False
        except (KeyError, InvalidOperation):
            return False
    # Every named catalog item/alias, including ones outside the injected facts, is checked.
    for name in facts.get('全部项目名', []):
        if len(name) >= 2 and name.lower() in rest.lower():
            return False
    # Unknown clinical item names in quotes or with a procedure suffix fail closed.
    for quoted in re.findall(r'[「“"]([^」”"]+)[」”"]', rest):
        if quoted.strip():
            return False
    if re.search(r'[\u4e00-\u9fffA-Za-z]{2,}(?:检查|检测|诊查费|挂号费|手术|术|药片|胶囊|注射液)', rest):
        return False
    if re.search(r'(?:\d+(?:\.\d+)?|[零〇一二两三四五六七八九十百千万亿点]+)\s*(?:元|块|圆)', rest) and '目录价' not in reply:
        return False
    return True


def compose(text, facts, result):
    if not result or result.get('intent') not in _INTENTS:
        return None
    reply = result.get('answer', '').strip()
    if not grounded(reply, facts):
        return None
    # A small CPU model may end a clause at the grammar boundary. Compose the
    # validated understanding with reviewed patient wording and verified facts.
    openings = {
        '问价': '目录单价和实际总费用需要分开看，先核对清单上的具体服务。',
        '抱怨价格': '费用超出预期会让人担心，核对每笔收费内容才能弄清差异。',
        '比较价格': '比较时要看服务内容、计价单位和数量是否一致，单看总额不够。',
        '砍价': '优惠或减免需要收费处确认，这里不能擅自改价或承诺折扣。',
        '核实真假': '目录里登记的价格可以核查，但不能据此判断整张账单是否正确。',
        '问收费规则': '收费按实际服务和数量逐项计算，支付及资助范围还需向收费处核实。',
        '其他': '这笔费用需要结合完整清单核对，单凭目前的信息不能判断是否有误。',
    }
    reply = openings[result['intent']]
    # Explicit questions still need a direct answer when the small model selects
    # a broad label such as 问价. These clauses make no new factual claims.
    focus = ''
    if '投诉' in text:
        focus = '对收费有异议，请保留缴费凭据和明细，向收费处提出复核。'
    elif re.search(r'折|便宜点|优惠', text):
        focus = '能否优惠由收费处确认，我不能承诺折扣或改变目录价。'
    elif re.search(r'做错|乱来|真的|真假', text):
        focus = '目录登记金额可供核对，是否多收还要对照实际服务和数量。'
    elif re.search(r'比|划算|一半', text):
        focus = '不同机构或服务需按相同项目、单位和数量比较，才能看出价差。'
    elif '含药' in text:
        focus = '诊查单项不能当作含药总价，药品、检查及治疗需逐项核对。'
    elif '怎么算' in text:
        focus = '每项单价乘实际数量，再按清单加总，不能把备选项目全部相加。'
    elif '标准' in text:
        focus = '收费目录提供项目名称、单价和计价单位，实际结算还要核实完整清单。'
    elif re.search(r'医疗券|先导计划|自付', text):
        focus = '目录价不等于自付额，医疗券和先导计划请到费用预估页分开试算。'
    if focus:
        reply = focus
    rows = facts.get('candidates', [])[:2]
    if rows:
        details = []
        for row in rows:
            amount = str(row.get('价格') or '')
            if amount.endswith('.0'):
                amount = amount[:-2]
            details.append(row['名称'] + ('的目录价是' + amount + '元' if amount else '的目录价待确认'))
        reply += '；'.join(details) + '。'
    elif not focus:
        # Safe model wording is useful when complete; never display a clipped clause.
        sentences = result['answer'].split('。')
        for sentence in sentences:
            if (6 <= len(sentence) <= 22 and not re.search(
                    r'的|但$|由$|以及|因为|根据|需要$|请$|提供$|国家|我们|我觉得|我认为|公道|合理|知道$|具体$|诊$|科$|或$|了解$', sentence)):
                reply += sentence + '。'
                break
    reply += '实际结算以收费处复核为准。'
    if not grounded(reply, facts):
        return None
    return dict(phase='ask', reply=reply, plan=None, bill=None, json_ok=False,
                candidates=facts.get('candidates', []), strategy='comprehend_' + result['intent'] + '_model',
                elapsed_sec=result.get('elapsed_sec', 0.0), attempts=1,
                low_confidence=False, model_called=True, kb_hits=[], context={}, missing=[])
