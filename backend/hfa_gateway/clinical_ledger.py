"""Evidence ledger for model-reviewed patient assertions.

The semantic interpreter decides meaning.  This layer checks provenance and
keeps patient assertions separate from chat, retrieval, and assistant prose.
It never infers a disease or a symptom from a keyword hit.
"""
from __future__ import annotations

import copy
import re

KINDS = frozenset(('symptom', 'age', 'duration', 'negative', 'history', 'sex',
                   'allergy', 'medication', 'correction'))
CLINICAL_KINDS = frozenset(('symptom',))
_ADMIN = re.compile(r'医院|哪家|哪间|挂号|预约|排队|轮候|等号|等待时间|费用|金额|价格|多少钱|收费|医疗券|先导计划|报销|深圳|香港|地址|公众号|投诉|推荐|擅长|专家|诊断报告|小结|报告里')
_HYPOTHETICAL = re.compile(r'如果|假如|假设|万一|以后|将来|会不会|是不是|是否|可能会|担心|害怕|想了解|想知道|有哪些|是什么|为什么|怎么(?:办|治疗|判断|引起)')
_QUESTION = re.compile(r'[?？]|(?:吗|么|呢)[。！!\s]*$')
_DENIAL = re.compile(r'没有|并无|未曾|未出现|未发生|未伴有|否认|冇|无|不是|并非|不(?:再|曾|伴有|伴随)?(?=发热|发烧|胸痛|咳嗽|呕吐|头晕|气促|疼痛|腹痛|呼吸困难)')
_LOSS_SYMPTOM = re.compile(r'^(?:我|患者|孩子|也|现在|目前|一直|这几天|都|还)*(?:没有(?:胃口|食欲|力气|精神|知觉)|无(?:力|食欲|尿|汗)|无法|无痛)')
_NEGATED_QUALIFIER = re.compile(r'(?:没有|无)(?:明显)?(?:诱因|原因|外伤史)(?:的)?|不伴(?:有|随)?[^，,。；;]{1,8}的')
_CURRENT_UPDATE = re.compile(r'现在|目前|突然|新出现|刚才|开始')
_NORMAL_FINDING = r'(?:精神状态|精神|饮食|吃饭|食欲|大小便|大便|小便|睡眠|活动)'
_NORMAL_STATE = re.compile(
    r'^(?:我|患者|孩子|小孩|也|都|目前|现在)*' + _NORMAL_FINDING
    + r'(?:(?:和|及|与|、)' + _NORMAL_FINDING + r')*'
    + r'(?:还|都|均|也|基本|大致|总体|一直|仍然)*'
    + r'(?:正常|可以|良好|好)(?:的|着|了)?$')


def _flat(value):
    return re.sub(r'[\s，,。；;：:、]', '', str(value or ''))


def _clause(raw, evidence):
    start = raw.find(evidence)
    if start < 0:
        return ''
    left = max(raw.rfind(mark, 0, start) for mark in ('，', ',', '。', '；', ';', '\n')) + 1
    ends = [raw.find(mark, start + len(evidence)) for mark in ('，', ',', '。', '；', ';', '\n')]
    right = min((end for end in ends if end >= 0), default=len(raw))
    return raw[left:right].strip()

def _same_fact(reference, old):
    ref=_flat(reference)
    return bool(ref) and any(ref==value or (len(ref)>=2 and ref in value)
                             for value in (_flat(old['text']),_flat(old['evidence'])))


def _denied_fragment(raw, evidence, value):
    """Detect a polarity conflict without inferring a replacement finding.

    The model still decides the fact type.  This guard only refuses a positive
    fragment lifted from an explicitly denied clause, including a shortened
    extraction such as “呕吐” from “没有呕吐”.
    """
    start = raw.find(evidence)
    if value in evidence:
        start += evidence.find(value)
    left = max(raw.rfind(mark, 0, start) for mark in ('，', ',', '。', '；', ';', '\n')) + 1
    scope = raw[left:start] + value
    # A contrast explicitly starts a different assertion in the same clause.
    scope = re.split(r'但是|但|不过|然而|可是', scope)[-1].strip()
    if _LOSS_SYMPTOM.search(scope):
        return False
    scope = _NEGATED_QUALIFIER.sub('', scope)
    marker = _DENIAL.search(scope)
    return bool(marker and marker.start() <= len(scope) - len(value) + 3)


def _finding_key(value):
    """Conservative literal identity for an explicitly time-stamped update."""
    value = _flat(value)
    value = re.sub(r'^(?:(?:我|患者|孩子|也|而且|现在|目前|突然|新出现|刚才|开始|一直)|(?:没有|并无|未出现|未发生|否认|冇|无))+', '', value)
    return re.sub(r'(?:了|的症状|症状)$', '', value)


# Unit spelling alone never establishes that a time is the patient's illness
# duration. The caller still has to confirm its meaning and literal source.
SHORT_DURATION = re.compile(
    r'(?<![a-z0-9_.+-])(?P<number>\d{1,4}(?:\.\d{1,2})?)\s*'
    r'(?P<unit>hours?|hrs?|h|minutes?|mins?)(?![a-z0-9_/])', re.I)
SHORT_DURATION_ANSWER = re.compile(
    r'(?:大约|大概|约|已经|持续)?\s*' + SHORT_DURATION.pattern + r'(?:了|左右)?[。.]?', re.I)


def has_duration_evidence(evidence):
    """A number alone can be a temperature; require a time unit or start."""
    if SHORT_DURATION.search(evidence):
        return True
    return bool(re.search(r'\d+(?:\.\d+)?\s*(?:个)?\s*(?:分钟|小时|钟头|天|日|周|星期|礼拜|月|年)|[几数半一二两三四五六七八九十百]+(?:个)?(?:分钟|小时|钟头|天|日|周|星期|礼拜|月|年)|昨|今|前天|上周|上月|上个|从|自从', evidence))


class ClinicalLedger:
    def __init__(self):
        self.entries = []
        self.rejected = []
        self.turn = 0
        self.changed = False

    def ingest(self, raw_text, proposed, last_question=''):
        """Accept only supported model-reviewed assertions from this user turn.

        ``text`` is permitted to shorten its evidence but cannot add words.  A
        semantic paraphrase remains useful to the interpreter; the clinical
        record uses the patient's supported wording instead of trusting it.
        """
        self.turn += 1
        self.changed = False
        accepted = []
        if not isinstance(proposed, list):
            proposed = []
        raw_text = str(raw_text or '')
        for item in proposed:
            if not isinstance(item, dict):
                self.rejected.append(dict(turn=self.turn, reason='invalid_fact_shape'))
                continue
            kind = str(item.get('kind') or '')
            evidence = str(item.get('evidence') or '').strip()
            if kind not in KINDS or not evidence or evidence not in raw_text:
                self.rejected.append(dict(turn=self.turn, reason='unsupported_evidence', proposed=copy.deepcopy(item)))
                continue
            clause = _clause(raw_text, evidence)
            before = raw_text[:raw_text.find(evidence)]
            last_condition = max((before.rfind(token) for token in ('如果', '假如', '假设', '万一')), default=-1)
            if last_condition >= 0:
                resume = re.search(r'(?:但是|但|不过|然而|其实|实际上)?(?:我|患者|孩子|他|她)(?:现在|目前|确实|刚才|今天)', before[last_condition:])
                if resume is None:
                    self.rejected.append(dict(turn=self.turn, reason='hypothetical_scope', evidence=evidence))
                    continue
            # A fragment of a hypothetical is still hypothetical.  Do not let
            # the interpreter turn “如果胸痛怎么办” into the assertion “胸痛”.
            conditional = _HYPOTHETICAL.search(clause)
            if conditional and clause.find(evidence) >= conditional.start():
                self.rejected.append(dict(turn=self.turn, reason='hypothetical_or_question', evidence=evidence))
                continue
            if _ADMIN.search(evidence) or _QUESTION.search(evidence):
                self.rejected.append(dict(turn=self.turn, reason='not_patient_fact', evidence=evidence))
                continue
            # A short answer such as “没有” is accepted only when the semantic
            # interpreter supplied a precise negated finding supported by the
            # last question.  Keep it out if no standalone evidence exists.
            value = str(item.get('text') or evidence).strip()
            confirmed_negative = False
            if (kind == 'negative' and item.get('answers_slot') == 'negative'
                    and re.fullmatch(r'没有|没|无|冇|否', evidence)):
                target = str(item.get('target') or '').strip()
                if (target and target in last_question and len(target) <= 18
                        and not _ADMIN.search(target) and not _HYPOTHETICAL.search(target)):
                    value = '无' + target
                    confirmed_negative = True
                else:
                    self.rejected.append(dict(turn=self.turn, reason='ambiguous_negative_answer', evidence=evidence))
                    continue
            if not confirmed_negative and _flat(value) not in _flat(evidence):
                value = evidence
            target_kind = str(item.get('target_kind') or item.get('fact_kind') or kind)
            if kind == 'correction':
                if target_kind not in KINDS - {'correction'}:
                    target_kind = 'symptom'
            replacements = item.get('replaces') or []
            if isinstance(replacements, str):
                replacements = [replacements]
            if not isinstance(replacements, list):
                replacements = []
            if replacements and not (kind == 'correction' or item.get('action') == 'remove'):
                replacements = []
            if replacements and not (item.get('replacement_reviewed') is True and target_kind in ('age','duration')) and not re.search(r'不是|并非|没有|没|无|冇|说错|纠正|实际|其实|改为|改成|已经|好了|缓解|不确定|不知道', raw_text):
                replacements = []
            if item.get('action') == 'remove':
                # Withdrawing a fact does not assert a new value.  In
                # particular, "不知道年龄" must not need a new numeric age.
                # Exact references and matching kind prevent broad deletion.
                for old in self.entries:
                    if (old['active'] and old['kind'] == target_kind
                            and any(_same_fact(ref,old)
                                    for ref in replacements if ref)):
                        old['active'] = False
                        old['superseded_turn'] = self.turn
                        self.changed = True
                continue
            if target_kind in ('symptom', 'age', 'duration') and _denied_fragment(raw_text, evidence, value):
                self.rejected.append(dict(turn=self.turn, reason='positive_fact_in_denied_scope', evidence=evidence))
                continue
            normal_state = bool(_NORMAL_STATE.fullmatch(_flat(value)))
            if target_kind == 'symptom' and normal_state:
                self.rejected.append(dict(turn=self.turn, reason='normal_status_not_a_symptom', evidence=evidence))
                continue
            if target_kind == 'symptom' and (re.fullmatch(r'(?:我|患者|孩子|小孩|今年|现在|已经|有|了|持续|大概|约|是|\s)*(?:\d+(?:\.\d+)?|[零一二两三四五六七八九十百半]+)(?:个)?(?:岁|歲|个月大|月龄|月齡|天大|日龄|分钟|小时|钟头|天|日|周|星期|礼拜|月|年)(?:了|左右|大|多)?', value)
                                                or SHORT_DURATION_ANSWER.fullmatch(value)
                                                or re.fullmatch(r'没有|没|无|冇|否|是|嗯|好|好的|知道了|谢谢', value)):
                self.rejected.append(dict(turn=self.turn, reason='not_a_chief_complaint', evidence=evidence))
                continue
            if target_kind == 'negative' and not confirmed_negative and not normal_state and not re.search(r'没|无|未|否认|不|冇', value):
                self.rejected.append(dict(turn=self.turn, reason='negative_without_negation', evidence=evidence))
                continue
            if target_kind == 'negative' and not confirmed_negative and re.fullmatch(r'(?:我|患者|孩子|也|都|还|并|目前|现在)*(?:没有|没|无|未|冇|否)', _flat(value)):
                self.rejected.append(dict(turn=self.turn, reason='negative_without_finding', evidence=evidence))
                continue
            if target_kind == 'age':
                # Numbers from prices, temperatures and hypothetical ages are
                # not ages.  Bare short answers require interpreter evidence
                # plus explicit age slot metadata in the proposed fact.
                if not re.search(r'\d{1,3}(?:\.\d+)?\s*(?:岁|歲|月龄|月齡|个月(?:大)?|天大|日龄)|[一二两三四五六七八九十百]+\s*(?:岁|歲|个月)', evidence):
                    if not (item.get('answers_slot') == 'age' and re.fullmatch(r'\d{1,3}', evidence)):
                        self.rejected.append(dict(turn=self.turn, reason='age_without_age_evidence', evidence=evidence))
                        continue
                    value = evidence + '岁'
                for old in self.entries:
                    if old['active'] and old['kind'] == 'age':
                        old['active'] = False
                        old['superseded_turn'] = self.turn
                        self.changed = True
            if target_kind == 'duration' and not has_duration_evidence(evidence):
                self.rejected.append(dict(turn=self.turn, reason='duration_not_specific', evidence=evidence))
                continue
            if target_kind == 'duration' and SHORT_DURATION_ANSWER.fullmatch(evidence):
                # Keep the original evidence for audit; expand only the unit.
                value = SHORT_DURATION.sub(
                    lambda m: m['number'] + ('小时' if m['unit'].lower().startswith('h') else '分钟'),
                    evidence)
            temporal_links = item.get('supersedes_negative_ids') or []
            if not isinstance(temporal_links, list) or not all(isinstance(x, str) for x in temporal_links):
                temporal_links = []
            for old in self.entries:
                if (old['active'] and old['kind'] == target_kind
                        and any(_same_fact(ref,old) for ref in replacements if ref)):
                    old['active'] = False
                    old['superseded_turn'] = self.turn
                    self.changed = True
                elif (old['active'] and target_kind == 'symptom' and old['kind'] == 'negative'
                      and _CURRENT_UPDATE.search(raw_text)
                      and ((len(_finding_key(value)) >= 2
                            and _finding_key(value) == _finding_key(old['text']))
                           or old['id'] in temporal_links)):
                    # Keep the old denial in the audit trail while preventing
                    # an earlier absence from contradicting a new actual event.
                    old['active'] = False
                    old['superseded_turn'] = self.turn
                    old['superseded_by_evidence'] = evidence
                    old['supersession_verification'] = ('literal_finding_identity' if _finding_key(value) == _finding_key(old['text'])
                                                        else 'model_reviewed_temporal_negative_update')
                    self.changed = True
            if any(old['active'] and old['kind'] == target_kind and _flat(old['text']) == _flat(value) for old in self.entries):
                continue
            entry = dict(id='fact-%d-%d' % (self.turn, len(accepted) + 1), kind=target_kind,
                         text=value, evidence=evidence, turn=self.turn, active=True,
                         verification='semantic_interpretation_and_literal_evidence')
            self.entries.append(entry)
            self.changed = True
            accepted.append(copy.deepcopy(entry))
        return accepted

    def active(self):
        return [copy.deepcopy(item) for item in self.entries if item['active']]

    def texts(self):
        return list(dict.fromkeys(item['text'] for item in self.entries if item['active']))

    def summary(self):
        return '；'.join(self.texts())

    def slots(self):
        kinds = {item['kind'] for item in self.entries if item['active']}
        return {'症状': bool(kinds & CLINICAL_KINDS), '年龄': 'age' in kinds,
                '时间': 'duration' in kinds}
