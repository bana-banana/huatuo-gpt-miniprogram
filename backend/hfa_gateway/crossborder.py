"""Local, deterministic Hong Kong / Shenzhen reference answers (no model or network)."""
import json
import re
from pathlib import Path

from . import config

DATA_PATH = Path(config.KB_DIR) / 'cross_border/crossborder.json'
_cache = None
URGENT = '这种情况不要等预约，先就近急诊/及时就医'
ALIASES = (
    ('膝骨关节炎', '膝关节骨性关节炎', '膝盖骨关节炎', '膝痛', '膝盖', '膝盖疼', '膝盖痛', '腿疼'),
    ('髋骨关节炎',), ('腰椎间盘突出', '腰突', '腰痛', '腰疼'),
    ('冻结肩', '肩周炎', '肩痛', '抬不起手'), ('网球肘',), ('腕管综合征', '手麻'), ('扳机指', '弹响指', '手指卡住'),
    ('腱鞘囊肿',), ('足底筋膜炎', '脚跟痛'), ('拇外翻', '大脚趾外翻'), ('腹股沟疝', '疝气', '腹股沟有个包', '鼓包'),
    ('胆囊结石', '胆结石'), ('混合痔', '痔疮', '肛门流血'), ('脂肪瘤',),
    ('表皮样囊肿', '粉瘤'), ('乳腺纤维腺瘤', '乳房肿块'), ('静脉曲张', '腿上有蚯蚓状血管'), ('肛瘘',),
    ('肛裂',), ('甲状腺结节',), ('高血压', '血压高'), ('2型糖尿病', '糖尿病', '血糖高'),
    ('胃食管反流', '反酸'), ('甲状腺功能减退', '甲减'),
    ('结直肠小息肉', '结直肠息肉', '肠息肉'), ('干眼症', '干眼', '眼睛干'),
    ('过敏性结膜炎', '眼痒'), ('白内障',), ('青光眼',), ('近视',),
)
INTENTS = (
    ('费用', ('多少钱', '花多少', '费用', '价格', '要花', '贵', '便宜',
              '价钱', '收费', '预算', '几钱', '分别多少', '分别要多少')),
    ('轮候', ('等多久', '排队', '排多久', '轮候', '多久能看')),
    ('准备', ('带什么', '准备')),
    ('流程', ('怎么看病', '流程', '去哪')),
    ('危险', ('要不要紧', '严重吗')),
)
ACUTE = ('突然', '剧痛', '不能动', '发热', '外伤', '出血', '麻木无力', '大小便失禁')
GEOGRAPHIC = ('香港', '港', '深圳', '内地', '两地', '跨境', '对比', '分别', '差多少')
SPECIALTY_WORDS = (
    ('牙科', ('牙科', '口腔', '牙医', '牙痛', '牙疼', '拔牙', '补牙', '洗牙', '正畸', '种牙', '矫正牙')),
    ('皮肤科', ('皮肤', '痘', '湿疹', '荨麻疹')),
    ('妇科', ('妇科', '月经', '痛经', '阴道')),
    ('儿科', ('儿科', '儿童', '孩子', '小孩')),
    ('精神科', ('精神科', '抑郁', '焦虑', '失眠')),
    ('耳鼻喉科', ('耳鼻喉', '鼻塞', '喉咙', '鼻炎', '耳鸣')),
)


def _normalized(text):
    from .triage import to_simplified
    return re.sub(r'\s+', '', to_simplified(text))


def scope_subject(text):
    """Recognize a stated subject even when no comparison case covers it."""
    from . import catalog, intent_guard
    text = _normalized(text)
    for name, words in SPECIALTY_WORDS:
        if any(w in text for w in words):
            return name
    for specialty in load().get('specialties', []):
        if specialty['name'] in text:
            return specialty['name']
    items = catalog.get().fee_scan_text(text, max_hits=1)
    if items:
        return items[0]['名称']
    return '你提到的病种或症状' if intent_guard.has_symptom(text) else ''


def price_query(text):
    text = _normalized(text)
    return any(w in text for w in GEOGRAPHIC) and any(w in text for w in INTENTS[0][1])


def clarify_hit(text, context=None):
    text = _normalized(text)
    known = scope_subject(text)
    if not known and context is not None and context.cross_border_subject:
        known = scope_subject(context.cross_border_subject) or context.cross_border_subject
    return dict(kind='scope' if known else 'clarify', specialty=known, case=None,
                region=[], urgent=_danger(text, []))


def load():
    global _cache
    if _cache is None:
        try:
            data = json.loads(DATA_PATH.read_text(encoding='utf-8'))
            if not isinstance(data, dict) or not isinstance(data.get('specialties'), list):
                data = {}
            _cache = data
        except Exception:
            _cache = {}
    return _cache


def _clean(value):
    # Source/row identifiers and C and S section labels are never patient copy.
    text = re.sub(r'\b(?:ENT|GYN|ORT|OPH|PED|PSY|SUR|MED|HA|S)\d+\b', '', str(value or ''))
    return re.sub(r'\b[CS]：', '', text).strip('；;、 ')


def _keys(label):
    keys = [re.split(r'[（(]', label)[0]]
    for group in ALIASES:
        if any(w in label for w in group):
            keys.extend(group)
    return keys


def _danger(text, notes):
    # Match actual warning phrases, not short words such as “手术” in scope notes.
    if any(w in text for w in ACUTE):
        return True
    for note in notes:
        for phrase in re.split(r'[，。、；／/或伴等]', note):
            phrase = re.sub(r'^(新发|当前|如|若)', '', phrase)
            if len(phrase) >= 3 and phrase in text:
                return True
    return False


def _find_cases(text, symptoms=False):
    found = []
    for specialty in load().get('specialties', []):
        for case in specialty.get('cases', []):
            keys = _keys(case['disease'])
            if symptoms:
                # Literal source phrases only, never fuzzy-match conversational filler.
                keys += [p for p in re.split(r'[，。、；或]', case.get('symptom', ''))
                         if len(p) >= 4 and not p.startswith(('无', '已', '并非', '医生', '可'))]
            scores = [(len(k), k) for k in keys if k in text
                      and (k != '膝盖' or _danger(text, []))]
            if scores:
                score, key = max(scores)
                found.append((score, specialty, case, key))
    return found


def subject(text, symptoms=False):
    found = _find_cases(text, symptoms)
    return max(found, key=lambda row: row[0])[3] if found else ''


def _statistics(text):
    """Explicit aggregate queries only; never infer a personal clinical intent."""
    data = load()
    def item_keys(row):
        return re.split(r'[/／]', re.split(r'[（(]', row['item'])[0])

    burden = any(w in text for w in ('患病率', '疾病负担', '病负担', '统计解释'))
    if not burden and '负担' in text:
        burden = any(k in text for row in data.get('disease_burden', [])
                     for k in item_keys(row) if k)
    if burden:
        rows = [row for row in data.get('disease_burden', [])
                if any(k in text for k in item_keys(row) if k)]
        # Only explicitly generic requests may list the whole table. An unknown
        # disease must not silently receive an unrelated hypertension answer.
        if not rows and re.fullmatch(
                r'(?:香港和深圳的?|香港与深圳的?|两地的?)?'
                r'(?:疾病负担(?:对照|对比|比较)?|哪种病负担(?:最)?重)[？?。！!]*', text):
            rows = data.get('disease_burden', [])
        if rows:
            return dict(kind='burden', specialty='', case=None, region=['香港', '深圳'],
                        rows=rows, urgent=_danger(text, []))
        return None
    if (any(w in text for w in ('门诊量', '专科就诊人次'))
            or re.search(r'专科.{0,8}看.{0,8}人最多|看.{0,8}人最多.{0,8}专科', text)):
        rows = sorted(data.get('specialty_volume', []), key=lambda row: row['visits'], reverse=True)[:3]
        if rows:
            return dict(kind='volume', specialty='', case=None, region=['香港'],
                        rows=rows, urgent=_danger(text, []))
    return None


def match(text, context=None):
    data = load()
    if not data or not isinstance(text, str) or not text.strip():
        return None
    text = _normalized(text)
    statistics = _statistics(text)
    if statistics:
        return statistics
    region = [r for r, words in (('香港', ('香港', '港', '港岛', '九龙', '新界')),
                                ('深圳', ('深圳', '内地'))) if any(w in text for w in words)]
    geographic = any(w in text for w in GEOGRAPHIC)
    intent = next((k for k, words in INTENTS if any(w in text for w in words)), None)
    if geographic and '专家' in text and ('深圳' in region):
        experts = [e for e in data.get('public_experts', [])
                   if e['department'] in text or e['hospital_department'] in text
                   or any(len(w) >= 3 and w in text for w in re.split(r'[、，；。/／]', e.get('skill', '')))
                   or any(w in text and w in e.get('skill', '')
                          for group in ALIASES for w in group if w != '膝盖')]
        if experts:
            return dict(kind='expert', specialty=experts[0]['department'], case=None,
                        region=region, experts=experts, urgent=_danger(text, []))
    # Stable appointment scenarios are an explicit exception to the geographic gate.
    if intent is None and any(w in text for w in ('预约', '稳定', '复查', '复诊', '随访', '评估')):
        matches = []
        for case in data.get('appointment_cases', []):
            labels = re.split(r'[/／]', case['scene'])
            keys = [k for label in labels for k in _keys(label)]
            # Remove scenario modifiers; disease aliases still have to match.
            keys += [re.sub(r'^(稳定|儿童|原发性)', '', re.split(r'稳定|计划性|复诊|随访|评估|症状', k)[0])
                     for k in keys]
            scores = [len(k) for k in keys if len(k) >= 2 and k != '膝盖' and k in text]
            if scores and not ('儿童' in case['scene'] and not any(w in text for w in ('儿童', '孩子', '小孩'))):
                matches.append((max(scores), case))
        if matches:
            case = max(matches, key=lambda pair: pair[0])[1]
            return dict(kind='appointment', specialty=case['department'], case=case,
                        region=region, urgent=_danger(text, [case['red_flags']]))
    if not geographic or intent is None:
        return None
    found = _find_cases(text, symptoms=True)
    inherited = ''
    # An explicit specialty/new symptom must not resurrect an unrelated old case.
    if not found and context is not None and context.cross_border_subject:
        from . import intent_guard
        explicit = [s['name'] for s in data['specialties'] if s['name'] in text]
        current = scope_subject(text)
        if not intent_guard.has_symptom(text) and (not current or current in explicit or current == '手术费'):
            found = _find_cases(context.cross_border_subject, symptoms=True)
            found = [row for row in found if not explicit or row[1]['name'] in explicit]
            if found:
                inherited = context.cross_border_subject
    if found:
        best = max(row[0] for row in found)
        choices = [(s, c) for score, s, c, key in found if score == best]
        surgery = any(w in text for w in ('手术', '置换', '切除', '开刀'))
        specialty, case = next(((s, c) for s, c in choices if c['plan'].startswith('手术' if surgery else '保守')),
                               choices[0])
        notes = [c.get('no_wait', '') for s, c in choices]
        return dict(kind=intent, specialty=specialty['name'], case=case, region=region,
                    urgent=_danger(text, notes), inherited=inherited,
                    symptom_match=not any(k in text for k in (case['disease'], re.split(r'[（(]', case['disease'])[0])))
    if intent == '轮候':
        for specialty in data['specialties']:
            if specialty['name'] in text:
                return dict(kind=intent, specialty=specialty['name'], case=None, region=region,
                            urgent=_danger(text, []))
    return clarify_hit(text, context) if intent == '费用' else None


def _fmt(value):
    return format(value, ',') if isinstance(value, (int, float)) else str(value)


def _cost(case):
    lines = ['【%s·%s（香港 vs 深圳）】' % (_clean(case['disease']), _clean(case['plan']))]
    for region, scope in (('香港', '符合资格公立'), ('深圳', '普通公立全自费')):
        row = case['regions'][region]
        unit = {'HKD': '港元', 'RMB': '元人民币'}.get(row['currency'], row['currency'])
        line = '%s（%s）：约 %s～%s %s' % (region, scope, _fmt(row['total_low']), _fmt(row['total_high']), unit)
        if row['currency'] == 'HKD' and row.get('rmb_low') is not None and row.get('rmb_high') is not None:
            line += '，约合 %s～%s 元人民币' % (_fmt(row['rmb_low']), _fmt(row['rmb_high']))
        lines.append(line)
    lines.append('说明：' + _clean(load()['meta']['scope_note']))
    lines.append('下一步：带既往检查与治疗记录到接诊医院核实适用方案和预算。')
    return lines


def answer(hit):
    if not hit or (not load() and hit['kind'] not in ('clarify', 'scope')):
        return None
    kind, case = hit['kind'], hit.get('case')
    lines = []
    if hit.get('urgent'):
        lines.append(URGENT)
    if hit.get('inherited'):
        lines.append('按你刚说的%s情况理解，以下为对应方案参考，不是诊断。' % _clean(hit['inherited']))
    elif hit.get('symptom_match'):
        lines.append('按你描述的症状匹配以下方案作参考，不代表已确诊；需由医生确认是否适用。')
    if kind == 'scope':
        names = [s['name'] for s in load().get('specialties', [])]
        if names:
            lines.append('这批香港／深圳对比资料只覆盖%s；%s不在这批已收录的对比项目里。' % (
                '、'.join(names), _clean(hit['specialty'])))
        else:
            lines.append('这批香港／深圳对比资料暂时无法读取，不能提供%s的两地预算。' % _clean(hit['specialty']))
        lines.append('下一步：换一个覆盖范围内的病种，或直接问本院收费目录的具体项目价' +
                     ('（例如「拔牙多少钱」）。' if hit['specialty'] == '牙科' else '。'))
    elif kind == 'clarify':
        lines.append('说一下具体病种或项目，我分别给你两地的预算区间。')
    elif kind == 'volume':
        lines.append('【香港专科门诊量前三】')
        for row in hit['rows']:
            lines.append('%s：%s 人次，占全部专科门诊的 %s。' % (
                _clean(row['department']), _fmt(row['visits']), row['share']))
        lines.append('这是香港医管局 2024–25 年度专科门诊（临床）就诊人次，是服务使用量，不等同患病率，也不代表跨境需求。')
    elif kind == 'burden':
        lines.append('【两地疾病负担对照】不同口径不作病种负担排名。')
        for row in hit['rows']:
            lines += ['【%s】' % _clean(row['item']),
                      '香港：%s；口径：%s' % (_clean(row['hk']), _clean(row['hk_scope'])),
                      '深圳：%s；口径：%s' % (_clean(row['sz']), _clean(row['sz_scope'])),
                      '不可作出的结论：' + row['not_usable']]
    elif kind == '费用':
        if hit.get('urgent'):
            lines.append('以下仅为稳定病情的方案预算，不能套用于当前急性症状；先就医评估。')
        lines.extend(_cost(case))
    elif kind == 'appointment':
        lines += ['适合预约/准备：%s；%s。' % (_clean(case['scene']), _clean(case['booking'])),
                  '不适合等待的信号：' + _clean(case['red_flags']),
                  '先确认接诊医院是否由该科处理及预约条件']
    elif kind == 'expert':
        lines.append('深圳%s公开专家资料如下：' % hit['specialty'])
        for expert in hit['experts']:
            # The source's hospital field sometimes contains only a department.
            # Resolve the institution from its recorded official source domain.
            domain = re.search(r'https?://([^/]+)', expert.get('source', ''))
            hospitals = {'www.szrch.com.cn': '深圳市第二人民医院', 'www.szhospital.com': '深圳市人民医院',
                         'www.sz-eyes.com.cn': '深圳市眼科医院', 'www.szknyy.com': '深圳市康宁医院',
                         'www.szmch.net.cn': '深圳市妇幼保健院'}
            hospital = hospitals.get(domain.group(1) if domain else '', expert['hospital'])
            lines.append('%s｜%s（%s）｜%s｜%s' % (expert['name'], hospital,
                         expert['hospital_department'], expert['title'], _clean(expert['skill'])))
        lines += ['这是公开资料摘录，具体接诊范围以医院当前介绍与医生评估为准',
                  '下一步：到医院官方渠道核实当前接诊范围与挂号条件。']
    elif kind == '轮候':
        specialty = next(s for s in load()['specialties'] if s['name'] == hit['specialty'])
        networks = specialty.get('waiting_networks', [])
        for region in hit['region'] or ['香港', '深圳']:
            numeric = False
            if networks and region == '香港':
                lines.append('香港骨科稳定首诊历史中位数：' + '；'.join(
                    '%s %s周' % (n['network'], n['骨科稳定首诊中位数（周）']) for n in networks) + '。')
                numeric = True
            else:
                cases = [case] if case else specialty['cases']
                hints = list(dict.fromkeys(c.get('regions', {}).get(region, {}).get('wait_hint', '')
                                           for c in cases))
                for hint in hints:
                    # Only explicitly sourced waiting weeks qualify, never plan/process duration.
                    if re.search(r'\d+[^；。]*周', hint) and any(w in hint for w in ('轮候', '中位数')):
                        lines.append('%s%s：%s' % (region, hit['specialty'], _clean(hint)))
                        numeric = True
            if numeric:
                lines.append('这是历史中位数，不是你的个人排期。')
            else:
                lines.append('%s%s：资料里没有可用于个人排期的轮候数字。' % (region, hit['specialty']))
        lines.append('下一步：向接诊医院确认当前分流、转介要求和预约日期。')
    else:
        field = {'流程': 'department', '准备': 'followup', '危险': 'no_wait'}[kind]
        # Surgical rows inherit clinical guidance from the same disease's conservative row.
        note = case.get(field) or next((c.get(field) for s in load()['specialties'] for c in s['cases']
                                     if c['disease'] == case['disease'] and c.get(field)), '')
        lines += [{'流程': '就诊路径：', '准备': '就诊准备：', '危险': '需要留意：'}[kind] + _clean(note),
                  '下一步：出现上述危险信号先就近就医；稳定时向接诊医院核实转介与预约条件。']
    return '\n'.join(lines)


def result(hit):
    return dict(phase='ask', strategy='cross_border_compare', reply=answer(hit),
                bill=None, plan=None, json=None, json_ok=False, low_confidence=False,
                elapsed_sec=0.0, attempts=0, risk_flags=[], guard='cross_border')


def public_hit(hit):
    """Expose descriptive match metadata, never row/source IDs or raw records."""
    if not hit:
        return None
    case = hit.get('case') or {}
    return dict(kind=hit['kind'], specialty=hit['specialty'],
                case=case.get('disease') or case.get('scene'), region=hit['region'],
                plan=case.get('plan'), urgent=hit['urgent'])


def specialties():
    data = load()
    if not data:
        return None
    return [{'specialty': s['name'], 'cases': [
        {'disease': c['disease'], 'plan': c['plan'],
         'regions': {r: {k: v for k, v in row.items() if k in
                        ('identity', 'currency', 'total_low', 'total_high', 'rmb_low', 'rmb_high')}
                     for r, row in c['regions'].items()}} for c in s['cases']]}
        for s in data['specialties']]
