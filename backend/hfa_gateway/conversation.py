# -*- coding: utf-8 -*-
"""Shared, process-local turn context. No generated prose or prices from the classifier."""
import json
import re
import threading
import time

from . import catalog, llm_client, procedure

LABELS = frozenset(('pick_option', 'ask_price_of_named', 'ask_price_generic',
                    'symptom', 'followup_about_last', 'other'))
MODEL_TIMEOUT = 4.0
_model_slot = threading.BoundedSemaphore(1)


def number(value):
    if value.isdigit():
        return int(value)
    digits = dict(zip('零一二三四五六七八九', range(10)))
    value = value.replace('两', '二')
    if '十' in value:
        a, b = value.split('十', 1)
        return digits.get(a, 1) * 10 + digits.get(b, 0)
    return digits.get(value, -1)


def selection(text, count):
    """None means no selection syntax; [] means recognized but out of range."""
    t = procedure.normalize(text)
    t = re.sub(r'^(?:我选|我要|选择|选|就要|那)', '', t)
    t = re.sub(r'(?:多少钱|的价格|的费用|呢|吧|啊)$', '', t)
    if t in ('都', '全部', '全都', '都要'):
        return list(range(count)) if count else None
    if t in ('上面那个', '刚才那个', '上一个'):
        return [0] if count else []
    if t in ('最后一项', '最后一个'):
        return [count - 1] if count else []
    m = re.fullmatch(r'(?:上面)?第([0-9零一二两三四五六七八九十]+)(?:个|项)', t)
    if m:
        n = number(m[1])
        return [n - 1] if 1 <= n <= count else []
    m = re.fullmatch(r'前([0-9一二两三四五六七八九十]+)(?:个|项)', t)
    if m:
        n = number(m[1])
        return list(range(n)) if 1 <= n <= count else []
    return None


def ask(reply, strategy):
    return dict(phase='ask', reply=reply, strategy=strategy, elapsed_sec=0.0,
                attempts=0, json_ok=False, low_confidence=False)


class Context:
    def __init__(self):
        self.candidates = []
        self.question_type = ''
        self.last_question = ''
        self.last_route = ''
        self.turns = 0
        self.cross_border_subject = ''

    def observe(self, text):
        from . import crossborder, intent_guard
        geographic = any(w in text for w in crossborder.GEOGRAPHIC)
        latest = crossborder.subject(text, symptoms=geographic)
        if latest:
            self.cross_border_subject = latest
        elif intent_guard.has_symptom(text):
            # A new, unsupported clinical subject replaces the old one too.
            # Retain the symptom for literal JSON matching only on a later
            # geographic query; ordinary medical routing remains unchanged.
            self.cross_border_subject = text
        elif crossborder.scope_subject(text) not in ('', '手术费'):
            self.cross_border_subject = crossborder.scope_subject(text)

    def remember(self, result, route):
        # Each response replaces candidates: unrelated/symptom turns clear stale options.
        # Picking one option must NOT shrink the list: "第五个呢" / "都多少钱" still refers
        # to the list the user was shown, not to the single item just quoted.
        fresh = [dict(it) for it in result.get('candidates', [])]
        strategy = result.get('strategy') or ''
        picking = strategy.startswith(('ctx_rule_pick', 'ctx_model_pick'))
        self.candidates = self.candidates if (picking and self.candidates) else fresh
        self.question_type = ('price_choice' if self.candidates and result['phase'] == 'ask'
                              else 'result_confirmation' if result['phase'] in ('plan', 'summary')
                              else 'missing_slot')
        self.last_question = result.get('reply', '')
        self.last_route = route
        self.turns += 1
        result['conversation'] = dict(candidates=self.candidates,
                                     question_type=self.question_type,
                                     last_question=self.last_question, last_route=route)
        result.setdefault('model_called', False)
        return result

    def quote(self, ps, items, strategy):
        from . import fee_table, price
        plan = [dict(项目名称=it['名称'], 数量=1, 是否必需='必需', 备注='会话候选选择') for it in items]
        bill = fee_table.aggregate(plan, ps.table, ps.drugs)
        return dict(phase='plan', reply=price._render_bill(bill, True), plan=plan,
                    bill=bill, json_ok=True, strategy=strategy, elapsed_sec=0.0,
                    attempts=0, low_confidence=price._low_conf(bill, plan), candidates=items)

    def resolve(self, text, ps):
        picked = selection(text, len(self.candidates))
        if picked is not None:
            if not self.candidates:
                return ask('还没有可选择的项目，请先告诉我项目名称，或重新发一下要选的清单。', 'ctx_no_candidates')
            if not picked:
                r = ask('只有 %d 项，是哪一个？' % len(self.candidates), 'ctx_out_of_range')
                r['candidates'] = self.candidates
                return r
            return self.quote(ps, [self.candidates[i] for i in picked], 'ctx_rule_pick')
        if ps._generic_price_ask(text) and any(w in text for w in ('价', '费', '钱', '看看', '查一下')):
            if self.candidates:
                return self.quote(ps, self.candidates, 'ctx_rule_price')
        return None

    def classify(self, text):
        """One bounded worker; hard wall timeout also covers a stalled socket reader.

        Timed-out work never mutates context. A busy worker skips classification,
        preventing unbounded abandoned threads when the local model is unavailable.
        """
        if not _model_slot.acquire(False):
            return None, 'busy', 0.0
        done = threading.Event()
        output = []
        system = ('只做意图分类，不回答问题，不输出科室、紧急度或金额。'
                  '只输出一个JSON字符串标签，标签只能选：' + ', '.join(sorted(LABELS)) +
                  '\n上一轮问题类型：' + self.question_type + '\n上一轮路由：' + self.last_route +
                  '\n上一轮我问了什么：' + self.last_question[:600] +
                  '\n上一轮候选名：' + json.dumps([i['名称'] for i in self.candidates], ensure_ascii=False))
        def work():
            try:
                raw, _ = llm_client.chat_with_system(system, text, max_tokens=24,
                    temperature=0, assistant_prefix='"', timeout=MODEL_TIMEOUT, max_retries=0)
                raw = raw.strip()
                if raw in LABELS:
                    output.append(raw)
                else:
                    try:
                        label = json.loads(raw if raw.startswith('"') else '"' + raw)
                        if isinstance(label, str) and label in LABELS:
                            output.append(label)
                    except (ValueError, TypeError):
                        pass
            except Exception:
                pass
            finally:
                _model_slot.release()
                done.set()
        start = time.monotonic()
        threading.Thread(target=work, daemon=True).start()
        finished = done.wait(MODEL_TIMEOUT)
        return (output[0] if finished and output else None,
                'ok' if finished and output else 'invalid' if finished else 'timeout',
                round(time.monotonic() - start, 3))

    def apply_label(self, label, text, ps):
        if label in ('pick_option', 'followup_about_last'):
            r = self.resolve(text, ps)
            if r:
                return r
            named = [it for it in self.candidates if procedure.normalize(it['名称']) in procedure.normalize(text)]
            if named:
                return self.quote(ps, named, 'ctx_model_pick')
            if label == 'pick_option' and self.candidates:
                r = ask('要选哪一项？请说序号或完整项目名。', 'ctx_model_pick')
                r['candidates'] = self.candidates
                return r
            if label == 'followup_about_last':
                if self.last_route == 'price' and self.candidates:
                    return self.quote(ps, self.candidates, 'ctx_model_price')
                return ask(self.last_question, 'ctx_model_followup')
        if label == 'ask_price_generic':
            if self.candidates:
                return self.quote(ps, self.candidates, 'ctx_model_price')
            return ps._run('想了解就诊费用')
        if label == 'ask_price_of_named':
            # A label never supplies names or prices; only catalog matches can quote.
            r = ps.rule_lookup(text)
            return r or ask('请提供具体项目名称，我按收费目录查询。', 'ctx_model_price')
        return None
