"""Deterministic specialty routing, separate from a hospital's service inventory.

Supplemental names are admitted only when present in the imported source.
Patient age and injury type take precedence over generic keyword scoring.
"""
import json
import re
from pathlib import Path

from . import config, trauma


def simplified(text):
    from .triage import to_simplified, _norm_nums
    return _norm_nums(to_simplified(text)).translate(str.maketrans(
        '兒傷濕疹憂鬱慮嚴', '儿伤湿疹忧郁虑严'))


def patient_age(text):
    """Return years, including infant months/days; skip caregivers' ages.

    No age is inferred from a temperature, a hypothetical, or a birthday alone.
    A child's explicit age wins over a caregiver's in a child consultation.
    """
    text = simplified(text)
    child = bool(re.search(r'孩子|小孩|儿童|小儿|宝宝|小朋友|女儿|儿子|婴儿|新生儿', text))
    candidates = []
    for m in re.finditer(r'(\d{1,3}(?:\.\d+)?)\s*(周岁|岁半|岁|个月(?:大)?|月龄|月大|天大|日龄)', text):
        prefix = text[max(0, m.start() - 16):m.start()]
        if re.search(r'如果|假如|假设|比如|例如', prefix):
            continue
        n = float(m.group(1))
        unit = m.group(2)
        n = n / 12 if unit.startswith(('个月', '月')) else n / 365 if unit in ('天大', '日龄') else n + .5 if unit == '岁半' else n
        if not 0 <= n <= 120:
            continue
        caregiver = child and (n >= 18 or bool(re.search(r'妈妈|爸爸|家长|母亲|父亲', prefix)))
        candidates.append((caregiver, n))
    if not candidates:
        return None
    direct = [n for caregiver, n in candidates if not caregiver]
    value = (direct or [n for _, n in candidates])[-1]
    return int(value) if float(value).is_integer() else value


def positive(text, word):
    for m in re.finditer(re.escape(simplified(word)), text):
        pre = text[max(0, m.start() - 8):m.start()]
        if not re.search(r'(?:没有|并无|否认|未见|无|没|冇|不|未).{0,2}$|(?:如果|假如|假设).{0,3}$', pre):
            return True
    return False


def load(catalog):
    path = Path(config.KB_DIR) / 'referral_rules.json'
    data = json.loads(path.read_text(encoding='utf-8'))
    cpath = Path(config.KB_DIR) / 'cross_border' / 'crossborder.json'
    imported = json.loads(cpath.read_text(encoding='utf-8')) if cpath.exists() else {}
    available = {r.get('name') for r in imported.get('specialties', [])}
    available.update(r.get('department') for r in imported.get('appointment_cases', []))
    hospital = {d['科室名称'] for d in catalog.departments}
    extra = []
    for row in data['supplemental']:
        if row['科室名称'] in available and row['科室名称'] not in hospital:
            extra.append(dict(row, 来源='公开补充资料', 本院已确认=False))
    return data, list(catalog.departments) + extra


def match(catalog, text, top_k=3, age=None, *, generic_departments=()):
    text = simplified(text)
    age = patient_age(text) if age is None else age
    by = {d['科室名称']: d for d in catalog.routing_departments}
    # Generic names are local hints for this consultation, never inventory.
    if not by and generic_departments:
        by = {name: dict(科室名称=name, 本院已确认=False) for name in generic_departments}
    rules = catalog.referral_rules
    if trauma.has_trauma(text):
        if trauma.danger_signals(text):
            return [dict(科室名称='急诊科', 职能='外伤伴危险信号，应立即急诊评估。', 来源='安全分流规则', 本院已确认=False)]
        superficial = any(positive(text, k) for k in rules['superficial_injury'])
        name = '外科' if superficial else '骨科'
        return [by[name]] if name in by else []
    scores = {}
    # Narrow explicit service requests precede the generic symptom bridge.
    for name, words in rules['keywords'].items():
        hits = [w for w in words if positive(text, w)]
        if hits and name in by:
            scores[name] = 200 + max(map(len, hits))
    for row in catalog.symptom_rows:
        hits = [w for w in row['关键词'] if positive(text, w)]
        if hits and row['科室'] in by:
            name = row['科室']
            scores[name] = max(scores.get(name, 0), 100 + max(map(len, hits)))
    child = (age is not None and age < rules['child_age_exclusive']) or (
        age is None and bool(re.search(r'孩子|小孩|儿童|小儿|宝宝|小朋友|女儿|儿子|婴儿|新生儿', text)))
    common = any(positive(text, w) for w in rules['child_common_symptoms'])
    # Explicit organ/service rules outrank the generic paediatric symptom rule
    # (a child's toothache still belongs to oral care; a child's fever belongs
    # to paediatrics).
    explicit = any(score >= 200 and name not in ('内科', '儿科', '医疗美容')
                   for name, score in scores.items())
    # The generic internal-medicine symptom bridge is shared across ages.
    # Once a child is identified, its general-illness matches must be routed to
    # paediatrics too, even if a synonym is absent from child_common_symptoms.
    # Named organ specialties and growth/check-up services keep their routes.
    general_illness = common or '内科' in scores
    if child and general_illness and not explicit and '儿科' in by:
        return [by['儿科']]
    rejected_child = False
    if age is not None and age >= rules['child_age_exclusive']:
        rejected_child = any(n in scores for n in ('儿科', '儿保科、新生儿科'))
        scores.pop('儿科', None)
        scores.pop('儿保科、新生儿科', None)
    # The word 宝宝 describes the patient, not a growth-check consultation.
    if common and not any(positive(text, w) for w in rules['child_health_services']):
        scores.pop('儿保科、新生儿科', None)
        scores.pop('月子中心', None)
    if not scores and rejected_child:
        return []
    if not scores:
        return None  # Existing function-description retrieval remains a fallback.
    names = sorted(scores, key=lambda k: -scores[k])[:top_k]
    return [by[n] for n in names]


def annotate(catalog, data):
    rows = {d['科室名称']: d for d in catalog.routing_departments}
    depts = data.get('建议科室') or []
    external = [n for n in depts if n in rows and rows[n].get('本院已确认') is False]
    tips = [t for t in data.get('就诊提示', []) if not str(t).startswith('接诊范围：')
            and '本院是否开设及接诊年龄范围需预约前确认' not in str(t)]
    if external:
        tips.append('接诊范围：%s依据公开补充资料推荐，请预约前向目标医院确认是否开设及接诊年龄。' % '、'.join(external))
    data['就诊提示'] = tips
    data['科室来源'] = {n: rows[n].get('来源', '本院科室目录') for n in depts if n in rows}
    return data
