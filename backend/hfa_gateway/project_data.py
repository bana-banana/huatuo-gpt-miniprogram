"""Deterministic retrieval of the second-edition project data and its provenance."""
from __future__ import annotations
import json
import re
from pathlib import Path

from . import config

DATA_PATH = Path(config.KB_DIR) / 'project_data/project_data.json'
_cache = None
DEPARTMENTS = ('儿科','内科','外科','骨科','妇科','眼科','精神科','耳鼻喉科')
ALIASES = {
    '儿科': ('儿科','儿童','小儿','孩子','小孩'),
    '精神科': ('精神科','儿少精神','心理科'),
    '耳鼻喉科': ('耳鼻喉','耳鼻咽喉','鼻科','耳科'),
    '骨科': ('骨科','关节外科','脊柱外科','运动医学'),
    '妇科': ('妇科','妇产科'), '眼科': ('眼科','视光'),
    '内科': ('内科','心内科','内分泌科','消化内科','呼吸内科'),
    '外科': ('外科','普外科','肛肠科','甲乳外科','肝胆外科'),
}
DISEASE_ALIASES = (('ADHD','多动症','注意缺陷多动障碍'),('哮喘','支气管哮喘'),
    ('湿疹','特应性皮炎'),('尿床','遗尿'),('疝气','腹股沟疝','疝修复'),('痔疮','痔'),
    ('胆结石','胆囊结石'),('粉瘤','表皮样囊肿'),('肩周炎','冻结肩'),
    ('腰突','腰椎间盘突出'),('膝盖骨关节炎','膝骨关节炎'),('甲减','甲状腺功能减退'),
    ('糖尿病','2型糖尿病'),('反酸','胃食管反流'),('打呼噜','打鼾','腺样体肥大'),
    ('耳石症','良性阵发性位置性眩晕'),('幽门螺旋杆菌','幽门螺杆菌'))
DISEASE_ALIASES += (('抑郁症','抑郁障碍','抑郁'),('焦虑症','广泛性焦虑障碍','焦虑'),
                    ('失眠','慢性失眠障碍'),('高血压','原发性高血压'))
INTENTS = {
    'expert': ('专家','医生','大夫','擅长','专长','医师'),
    'cost': ('费用','多少钱','价格','收费','便宜','预算','几钱','贵','花多少'),
    'waiting': ('等待','等候','轮候','等多久','多久能','排期','排队','最快','实时号源'),
    'appointment': ('预约','挂号','怎么约','如何约','证件','材料','带什么','就医流程','怎么看病'),
    'source': ('来源','出处','依据','参考资料','链接','哪来的','数据可靠'),
    'clinical': ('症状','病种','流程','检查原则','治疗方法','怎么治疗','如何治疗','检查什么','需要哪些检查'),
}
HOSPITALS = {
    '深圳市第二人民医院': ('深圳市第二人民医院','市二院','二院','第二人民医院'),
    '深圳市人民医院': ('深圳市人民医院','深圳人民医院','市人民医院'),
    '深圳市眼科医院': ('深圳市眼科医院','眼科医院'),
    '深圳市康宁医院': ('深圳市康宁医院','康宁'),
    '深圳市妇幼保健院': ('深圳市妇幼保健院','妇幼保健院','市妇幼'),
    '港龙医院': ('港龙医院','港龙'),
}

def load():
    global _cache
    if _cache is None:
        try: _cache = json.loads(DATA_PATH.read_text(encoding='utf-8'))
        except (OSError, ValueError): _cache = {}
    return _cache

def stats():
    d=load()
    return dict(version=d.get('version'), records=len(d.get('records',[])),
                sources=len(d.get('sources',[])), departments=d.get('departments',[]))

def norm(s):
    from .triage import to_simplified
    return re.sub(r'\s+', '', to_simplified(str(s or ''))).lower()

def fields(row): return row.get('fields') or {}
def raw(row): return row.get('raw') or list(fields(row).values())
def body(row): return ' '.join(str(x) for x in raw(row))
def field(row,*words):
    f=fields(row)
    for word in words:
        for k,v in f.items():
            if word in k and v not in ('',None): return str(v)
    return ''

def _label(row):
    return field(row,'病例／方案','病例及方案','方案／病','病例','病症','病种','疾病','名称','姓名') or next((str(x) for x in raw(row) if x),'')

def _disease_keys(row):
    label=_label(row)
    label=re.sub(r'^[A-Z]+\d+(?:[-]?[A-Z])?\s*','',label)
    label=re.split(r'[（(:：]',label)[0]
    keys=[label] if len(label)>=2 else []
    for group in DISEASE_ALIASES:
        if any(norm(w) in norm(label) for w in group): keys.extend(group)
    return keys

def _subject(text,records):
    scored=[]
    for row in records:
        if row.get('kind') not in ('clinical','cost','comparison'): continue
        for k in _disease_keys(row):
            if norm(k) in text: scored.append((len(k),k,row.get('department','')))
    if not scored: return '',[]
    best=max(x[0] for x in scored)
    candidates=[x for x in scored if x[0]==best]
    return candidates[0][1],list(dict.fromkeys(x[2] for x in candidates))

def _matches_subject(row,subject):
    if not subject: return True
    terms=[s for s in re.split(r'[、，,]|或者|或',subject) if s] or [subject]
    for group in DISEASE_ALIASES:
        if any(norm(subject)==norm(x) for x in group): terms.extend(group)
    # Match case labels for budgets. Booking copy may mention other diseases and
    # must not cause an unrelated row to acquire this case's budget.
    target=_label(row) if row.get('kind') in ('cost','comparison') else body(row)
    return any(norm(x) in norm(target) for x in terms)


def _cataract_treatment(text):
    t=norm(text)
    if re.search(r'后发性白内障|后囊混浊|后囊切开|yag',t):return 'posterior_capsule'
    if '超乳' in t or '超声乳化' in t or ('白内障' in t and re.search(r'基础晶体|单焦点|人工晶体|晶体手术',t)):
        return 'primary_cataract'
    return ''


def _matches_cataract_treatment(row,treatment):
    if not treatment or row.get('kind') not in ('cost','comparison','clinical'):return True
    label=norm(_label(row))
    posterior=bool(re.search(r'后发性白内障|后囊混浊|后囊切开|yag',label))
    return posterior if treatment=='posterior_capsule' else not posterior


def _expert_unique(rows):
    result=[]; seen=set()
    for row in rows:
        key=(field(row,'医院'),field(row,'姓名','专家姓名'),field(row,'科室'))
        if key not in seen:
            result.append(row); seen.add(key)
    return result


def _ordinal(text):
    match=re.search(r'第([一二三四五六七八九十\d]+)(?:个|位|名)?',text)
    if not match: return None
    token=match.group(1)
    if token.isdigit(): return int(token)-1
    digits={c:i for i,c in enumerate('零一二三四五六七八九')}
    if token=='十': return 9
    if '十' in token:
        a,b=token.split('十',1)
        return (digits.get(a,1)*10+digits.get(b,0))-1
    return digits.get(token,0)-1

def _canonical(values, mapping):
    if isinstance(values, str): values=[values]
    result=[]
    for value in values or []:
        value=norm(value)
        for name, aliases in mapping.items():
            if value in [norm(name)]+[norm(a) for a in aliases]:
                if name not in result: result.append(name)
                break
    return result


def _sources_for(rows):
    pairs={(r.get('source_file'), source_id) for r in rows for source_id in r.get('source_ids',[])}
    return [r for r in load().get('sources',[]) if any(
        file==r.get('source_file') and re.search(r'(?<![A-Z0-9_])'+re.escape(source_id)+r'(?![A-Z0-9_])',body(r))
        for file,source_id in pairs)]


def _clinic_matches(row, departments):
    """Workbook membership alone does not prove that a hospital has this clinic."""
    clinic=field(row,'科室','院方科室','方向')
    if not departments: return False
    for department in departments:
        if row.get('department') != department: continue
        if department=='儿科':
            if re.search(r'(^|[/／、·])(?:名医)?儿(?:内)?科|儿童(?:呼吸|消化|肾脏|感染)',clinic): return True
        elif department=='外科':
            if re.search(r'外科|普外|肛肠|甲乳|肝胆|泌尿',clinic) and '骨科' not in clinic: return True
        elif department=='内科':
            if re.search(r'内科|内分泌|消化|心血管|呼吸|肾病',clinic): return True
        elif department=='骨科':
            if re.search(r'骨|脊柱|运动医学|手外|足踝',clinic): return True
        elif department=='精神科':
            if re.search(r'心理|精神|抑郁|焦虑|睡眠',clinic): return True
        elif any(norm(word) in norm(clinic) for word in ALIASES.get(department,(department,))): return True
    return False


def _geography_matches(row, geography):
    if geography not in ('深圳','香港'): return True
    # Identity/location fields are authoritative. Incidental cross-border notes
    # in a booking description must not turn a Hong Kong row into a Shenzhen row.
    hospital=field(row,'目标医院','医院')
    location=field(row,'地区及就医路线','地区与路线','地区／步骤','地区／环节','地区','路线')
    if hospital:
        return geography=='深圳' if hospital in HOSPITALS or '深圳' in hospital else geography in hospital
    if row.get('kind')=='waiting': return geography=='香港'
    if geography in location: return True
    return False


def _hospital_rows(records, departments, hospitals, subject, geography):
    inventory=not departments and bool(hospitals)
    experts=[r for r in records if r.get('kind')=='expert' and _clinic_matches(r,departments or (DEPARTMENTS if inventory else []))
             and (not hospitals or field(r,'医院') in hospitals) and _geography_matches(r,geography)]
    # Match public specialties only when a real disease/subject was supplied.
    exact=[r for r in experts if subject and _matches_subject(r,subject)]
    if exact: experts=exact
    groups={}
    for row in experts: groups.setdefault(field(row,'医院'),[]).append(row)
    result=[]
    for hospital,evidence in groups.items():
        clinics=list(dict.fromkeys(field(r,'科室','院方科室','方向') for r in evidence))
        depts=list(dict.fromkeys(r.get('department') for r in evidence if _clinic_matches(r,[r.get('department')])) )
        # A department-only request is not a diagnosis. Keep named example
        # diseases from subspecialty titles out of a general hospital suggestion.
        display_clinics='、'.join(clinics if exact or inventory else depts)
        merged=dict(evidence[0],kind='hospital',fields={
            '医院':hospital,'科室':display_clinics,'公开方向':display_clinics,
            '推荐依据':'院方公开科室与专家资料可核实对应门诊；这是就诊选择，不是医疗质量排名。',
            '接诊提示':'预约前核对院区、接诊年龄及对应门诊。'},
            source_ids=list(dict.fromkeys(source for r in evidence for source in r.get('source_ids',[]))),
            evidence=[dict(source_file=r.get('source_file'),source_sheet=r.get('source_sheet'),
                           source_row=r.get('source_row'),source_ids=r.get('source_ids',[])) for r in evidence])
        merged['raw']=list(merged['fields'].values())
        merged['departments']=depts
        result.append(merged)
    return result


def _semantic_query(text, context, semantic):
    """Execute a reviewed interpretation; never infer extra intents from keywords."""
    if not isinstance(semantic,dict): return None
    valid={'hospital','expert','cost','waiting','appointment','source','clinical'}
    values=semantic.get('purposes',[])
    if isinstance(values,str): values=[values]
    purposes=list(dict.fromkeys(p for p in values if p in valid))
    if not purposes: return None
    previous=getattr(context,'project_data_hit',None) if context is not None and semantic.get('inherit_context') else None
    departments=_canonical(semantic.get('departments',semantic.get('department',[])),ALIASES)
    hospitals=_canonical(semantic.get('hospitals',semantic.get('hospital',[])),HOSPITALS)
    subject=str(semantic.get('subject') or '').strip()
    geography=str(semantic.get('geography') or '').strip()
    if geography in ('shenzhen','SZ','深圳市'): geography='深圳'
    if geography in ('hongkong','HK','香港特别行政区'): geography='香港'
    if previous:
        if not departments: departments=list(previous.get('departments',[]))
        if not hospitals:
            # A newly reviewed region constrains inherited hospital scope.
            # Shenzhen selections must not erase all Hong Kong queue rows.
            hospitals=[h for h in previous.get('hospitals',[]) if not geography or
                       _geography_matches({'fields':{'医院':h}},geography)]
        if not subject: subject=previous.get('subject','')
        if not geography: geography=previous.get('geography','')
    records=load().get('records',[])
    kinds={'expert':{'expert'},'cost':{'cost','comparison','fee_item'},
           'waiting':{'waiting','appointment','comparison'},'appointment':{'appointment','guide','comparison'},
           'clinical':{'clinical'},'source':set(),'hospital':set()}
    requested=set().union(*(kinds[p] for p in purposes))
    if 'cost' in purposes and not semantic.get('fee_items'): requested.discard('fee_item')
    if purposes==['source'] and previous:
        rows=previous.get('rows',[])
    else:
        rows=[]
        for row in records:
            if row.get('kind') not in requested: continue
            if row.get('kind')=='expert' and departments:
                if not _clinic_matches(row,departments):continue
            elif departments and row.get('department') not in departments and row.get('department') not in ('','通用','综合'): continue
            if hospitals and not any(norm(h) in norm(field(row,'目标医院','医院')) for h in hospitals): continue
            if geography and not _geography_matches(row,geography): continue
            if subject and row.get('kind') not in ('appointment','guide','waiting') and not _matches_subject(row,subject): continue
            # No case/budget is chosen until the patient identifies the subject.
            if not subject and row.get('kind') in ('cost','comparison','clinical'): continue
            rows.append(row)
    if 'waiting' in purposes and departments:
        def queue_matches(row):
            if row.get('kind')!='waiting': return True
            clinic=field(row,'科别及人群')
            return not clinic or any(any(norm(word) in norm(clinic) for word in ALIASES.get(d,(d,))) for d in departments)
        rows=[row for row in rows if queue_matches(row)]
    waiting_type=semantic.get('waiting_type','')
    treatment=_cataract_treatment(str(text)+' '+str(semantic.get('subject') or ''))
    if not treatment and previous and semantic.get('inherit_context'):
        treatment=previous.get('treatment_scope','')
    if treatment:rows=[r for r in rows if _matches_cataract_treatment(r,treatment)]
    if waiting_type=='surgery':
        # A statistical row may contain both first-visit weeks and a named
        # procedure's surgery months. Keep it only for that procedure; a
        # department match does not authorize choosing an unrelated operation.
        surgery_subject=subject or str(text)
        terms=[surgery_subject] if surgery_subject else []
        for aliases in (('疝气','腹股沟疝','疝修复'),('胆结石','胆囊结石','胆囊切除'),
                        ('痔疮','痔手术'),('甲状腺结节','甲状腺切除'),
                        ('白内障','白内障手术'),('全关节置换','关节置换')):
            if any(norm(alias) in norm(surgery_subject) for alias in aliases): terms.extend(aliases)
        def surgery_matches(row):
            if row.get('kind')!='waiting':return False
            if 'historical_surgery_range' in row.get('waiting_semantics',[]):
                return any(norm(term) in norm(body(row)) for term in terms if term)
            keys=[key for key,value in fields(row).items()
                  if re.search(r'手术|置换',key) and re.search(r'中位|P90|百分位',key,re.I)
                  and re.search(r'[（(]月[）)]',key) and re.fullmatch(r'\d+(?:\.\d+)?',str(value))]
            return any(norm(term) in norm(key) for key in keys for term in terms
                       if norm(term) not in ('','手术','眼科','骨科','外科'))
        surgery=[r for r in rows if surgery_matches(r)]
        rows=[r for r in rows if r.get('kind')!='waiting']+surgery
    elif waiting_type=='first_visit':
        rows=[r for r in rows if r.get('kind')!='waiting' or 'historical_surgery_range' not in r.get('waiting_semantics',[])]
    if 'hospital' in purposes:
        rows=_hospital_rows(records,departments,hospitals,subject,geography)+rows
    if departments and not hospitals and set(purposes)<= {'appointment','waiting'} and geography=='深圳':
        verified={field(r,'医院') for r in _hospital_rows(records,departments,[],subject,geography)}
        rows=[r for r in rows if not field(r,'医院') or field(r,'医院') in verified]
    expert_options=[]
    if purposes==['expert']:
        requested_names=semantic.get('expert_names',semantic.get('expert_name',[]))
        if isinstance(requested_names,str): requested_names=[requested_names]
        names=[field(r,'姓名','专家姓名') for r in records if r.get('kind')=='expert' and
               len(field(r,'姓名','专家姓名'))>=2 and (norm(field(r,'姓名','专家姓名')) in norm(text) or
               any(norm(name)==norm(field(r,'姓名','专家姓名')) for name in requested_names))]
        ordinal=_ordinal(norm(text)) if previous else None
        if names: rows=[r for r in rows if field(r,'姓名','专家姓名') in names]
        elif ordinal is not None:
            options=previous.get('expert_options') or _expert_unique([r for r in previous.get('rows',[]) if r.get('kind')=='expert'])
            expert_options=options
            rows=[options[ordinal]] if 0<=ordinal<len(options) else []
        rows=_expert_unique(rows)
    else: ordinal=None
    if 'appointment' in purposes and previous:
        selected=[r for r in previous.get('rows',[]) if r.get('kind')=='expert']
        if len(selected)==1 and _geography_matches(selected[0],geography) and (
                not hospitals or field(selected[0],'医院') in hospitals):
            expert=selected[0]
            channel=field(expert,'预约渠道','预约入口','预约及需确认')
            if channel:
                rows=[dict(expert,kind='appointment',fields={
                    '医院':field(expert,'医院'),'专家':field(expert,'姓名','专家姓名'),
                    '预约渠道':channel,'适用限制':field(expert,'匹配限制','使用条件')})]
    # A source-only query can expose relevant department sources without
    # manufacturing a clinical example or a fee comparison.
    sources=_sources_for(rows)
    if purposes==['source'] and not sources and departments:
        sources=[r for r in load().get('sources',[]) if r.get('department') in departments]
    needs_clarification=('cost' in purposes and not subject and not semantic.get('fee_items')) or ('hospital' in purposes and not departments and not hospitals)
    hit=dict(kind='project_data',purposes=purposes,departments=departments,hospitals=hospitals,
        subject=subject,geography=geography,rows=rows,sources=sources,query=str(text),
        compare=bool(semantic.get('compare')),version=load().get('version'),urgent=False,
        ordinal=ordinal,expert_options=expert_options or _expert_unique([r for r in rows if r.get('kind')=='expert']),
        semantic=True,needs_clarification=needs_clarification,treatment_scope=treatment)
    if context is not None: context.project_data_hit=hit
    return hit


def query(text, context=None, semantic=None):
    if semantic is not None: return _semantic_query(text,context,semantic)
    data=load(); records=data.get('records',[])
    if not records or not str(text or '').strip(): return None
    t=norm(text)
    purposes=[k for k,ws in INTENTS.items() if any(norm(w) in t for w in ws)]
    compare=any(w in t for w in ('对比','比较','横向','罗列','列出','各个','各家','五院','五家','哪家'))
    # Do not intercept basic diagnosis, acute triage, or an isolated exact fee item.
    departments=[d for d in DEPARTMENTS if any(norm(w) in t for w in ALIASES.get(d,(d,)))]
    if '骨科' in departments and '外科' in departments and '外科' not in t.replace('关节外科','').replace('脊柱外科',''): departments.remove('外科')
    hospitals=[h for h,ws in HOSPITALS.items() if any(norm(w) in t for w in ws)]
    subject,inferred=_subject(t,records)
    previous=getattr(context,'project_data_hit',None) if context else None
    # Only the current reference conversation can supply omitted filters. A new
    # patient symptom turn or another route must not revive a stale case.
    if context and getattr(context,'last_route','') not in ('','project_data'):
        previous=None
    ordinal=_ordinal(t) if previous else None
    shorthand=(len(t)<35 and (any(w in t for w in ('呢','那','全部','都列','都要','继续','还有','其他','这位','这个','这些')) or ordinal is not None))
    scope_only=t
    for ws in list(ALIASES.values())+list(HOSPITALS.values()):
        for w in sorted(ws,key=len,reverse=True): scope_only=scope_only.replace(norm(w),'')
    scope_only=re.sub(r'[，。！？?！、\s]|^(那|换成|改成|看看)|(?:呢|吧)$','',scope_only)
    if not purposes and previous and (shorthand or ((departments or hospitals) and not scope_only)):
        purposes=list(previous.get('purposes',[]))
    if compare and not purposes: purposes=['hospital']
    named_experts=[r for r in records if r.get('kind')=='expert' and
                   len(field(r,'姓名','专家姓名'))>=2 and norm(field(r,'姓名','专家姓名')) in t]
    if named_experts and 'expert' not in purposes: purposes.append('expert')
    if not purposes: return None
    if purposes==['hospital']:
        return _semantic_query(text,context,dict(purposes=purposes,departments=departments,
            hospitals=hospitals,subject=subject,geography='深圳' if '深圳' in t else '香港' if '香港' in t else ''))
    if purposes==['expert'] and not named_experts and not compare and not any(w in t for w in
            ('擅长','专长','专家','找','哪位','哪个','哪些','列出','罗列','推荐','有没有','介绍','全部','第二','第三')):
        # "医生，我咳嗽两天" addresses the assistant; it is a patient turn.
        if not (previous and shorthand): return None
    if purposes==['clinical'] and not subject and not any(w in t for w in
            ('资料','查询','检索','了解','常见','对应','有哪些','有什么','流程','治疗','检查')):
        return None
    if named_experts:
        if not departments: departments=list(dict.fromkeys(r.get('department','') for r in named_experts))
        if not hospitals: hospitals=list(dict.fromkeys(field(r,'医院') for r in named_experts if field(r,'医院')))
    age_match=re.search(r'(\d{1,3})岁',t)
    age=int(age_match.group(1)) if age_match else getattr(context,'project_data_age',None) if context else None
    if not departments and age is not None and age<14 and subject and '儿科' in inferred:
        departments=['儿科']
    elif not departments and any(w in t for w in ('成人','大人')):
        inferred=[d for d in inferred if d!='儿科']
    # A patient's stored age is available without interpreting ordinary symptom turns as data requests.
    deictic=any(w in t for w in ('刚才','上面','这些','这个','这位','那个','那位','之前'))
    new_scope=any(w in t for w in ('每个科室','各个科室','各科室','所有科室','全部科室'))
    new_scope=new_scope or (purposes==['clinical'] and not deictic)
    new_scope=new_scope or ('expert' in purposes and any(w in t for w in ('擅长','专长')) and not deictic)
    followup=not subject and not departments and not named_experts and not new_scope
    if followup and previous and purposes:
        departments=list(previous.get('departments',[]))
        if not hospitals: hospitals=list(previous.get('hospitals',[]))
        subject=previous.get('subject','')
    if any(w in t for w in ('各家医院','各个医院','所有医院','全部医院','五家医院','五院')):
        hospitals=[]
    if not departments and subject: departments=inferred
    if not (departments or hospitals or subject or named_experts or compare or 'expert' in purposes or 'source' in purposes or
            (purposes==['clinical'] and any(w in t for w in ('资料','常见','对应','了解'))) or
            ('appointment' in purposes and any(w in t for w in ('香港居民','港澳','五院','五家')))):
        return None
    if departments==['儿科'] and any(w in t for w in ('耳鼻喉','眼科','精神科')):
        departments += [d for d in inferred if d not in departments]
    kind_map={'expert':('expert',),'cost':('cost','comparison','fee_item'),
              'waiting':('waiting','appointment','comparison'), 'appointment':('appointment','guide','comparison'),
              'clinical':('clinical',),'source':('source',)}
    requested=set(k for p in purposes for k in kind_map[p])
    requested.discard('source')
    if 'cost' in purposes and not any(w in t for w in ('单价','明细','计算','目录','项目价')):
        requested.discard('fee_item')
    if purposes==['source']:
        requested=set() if previous and followup else {'expert','cost','comparison','clinical','appointment','waiting','guide'}
    rows=[]
    for r in records:
        if r.get('kind') not in requested: continue
        if departments and r.get('department') not in departments and r.get('department') not in ('','通用','综合'): continue
        if hospitals and not any(norm(h) in norm(body(r)) for h in hospitals): continue
        if subject and r.get('kind') not in ('appointment','waiting','guide','source') and not _matches_subject(r,subject): continue
        rows.append(r)
    if set(purposes)<= {'appointment','waiting'} and not subject:
        rows=[r for r in rows if r.get('kind')!='comparison']
    if 'cost' in purposes and not subject:
        # A department is not a treatment plan. Never populate an arbitrary
        # workbook example merely to provide numbers for an underspecified ask.
        rows=[r for r in rows if r.get('kind') not in ('cost','comparison')]
    # Pediatric workbooks also quote all-age specialist queues. Select the named
    # specialty rather than interpreting every row as the pediatric queue.
    waiting_scope=next((d for d in ('眼科','耳鼻喉科','外科','精神科','骨科') if d in departments),None)
    if not waiting_scope and '儿科' in departments:
        waiting_scope='儿科'
    if waiting_scope:
        terms=ALIASES.get(waiting_scope,(waiting_scope,))
        rows=[r for r in rows if r.get('kind')!='waiting' or not field(r,'科别及人群') or
              any(norm(w) in norm(field(r,'科别及人群')) for w in terms)]
    if 'waiting' in purposes and '手术' in t and not any(w in t for w in ('首诊','门诊')):
        surgery_rows=[r for r in rows if r.get('kind')=='waiting' and
                      'historical_surgery_range' in r.get('waiting_semantics',[])]
        if surgery_rows:
            terms=[subject] if subject else []
            for words in (('疝气','腹股沟疝','疝修复'),('胆结石','胆囊结石','胆囊切除'),
                          ('痔疮','痔手术'),('甲状腺结节','甲状腺切除')):
                if any(norm(w) in t or (subject and norm(subject)==norm(w)) for w in words): terms.extend(words)
            exact=[r for r in surgery_rows if any(norm(w) in norm(body(r)) for w in terms)] if terms else surgery_rows
            rows=[r for r in rows if r.get('kind')!='waiting']+(exact or surgery_rows)
    hk_only=('香港' in t and not any(w in t for w in ('深圳','两地','对比','比较','跨境','香港居民','赴深','去内地')) and not hospitals)
    if hk_only:
        rows=[r for r in rows if r.get('kind') not in ('cost','comparison','appointment','guide') or
              ('香港' in body(r) and '深圳市' not in body(r))]
    sz_only=('深圳' in t and not any(w in t for w in ('两地','跨境','赴港','去香港','香港和','香港与','深港')))
    if sz_only:
        rows=[r for r in rows if _geography_matches(r,'深圳')]
    if 'appointment' in purposes and not departments and not subject and not hospitals:
        guide=[r for r in rows if r.get('source_file','').startswith('深圳五家医院')]
        if guide: rows=guide
    # Disease-specific experts take precedence over mere department membership.
    if 'expert' in purposes and subject:
        exact=[r for r in rows if r.get('kind')=='expert' and _matches_subject(r,subject)]
        rows=[r for r in rows if r.get('kind')!='expert']+exact
    if 'expert' in purposes and named_experts:
        names={field(r,'姓名','专家姓名') for r in named_experts}
        rows=[r for r in rows if r.get('kind')!='expert' or field(r,'姓名','专家姓名') in names]
        if 'appointment' in purposes:
            chosen=[r for r in rows if r.get('kind')=='expert']
            rows=chosen+[dict(r,kind='appointment',fields={
                '专家':field(r,'姓名','专家姓名'),'医院':field(r,'医院'),
                '预约渠道':field(r,'预约渠道') or '资料未列该专家预约渠道，请核对医院官方入口。',
                '适用限制':field(r,'匹配限制','使用条件')}) for r in chosen]
    elif purposes==['expert'] and not subject and not (previous and shorthand and followup):
        skill=t
        noise=['有没有','能不能','帮我','给我','请问','帮忙','各个','每个','各科室','科室','哪些','哪个','哪位','所有','全部','分别','罗列','列出','介绍','比较','对比','专家','医生','大夫','医师','擅长领域','擅长方向','擅长','专长','方向','领域','什么','有哪些','的','吗','呢','会做','擅长治','治疗','看','找','一个','哪家','医院','科','和','及']
        for d,ws in ALIASES.items():
            for w in sorted(ws,key=len,reverse=True): skill=skill.replace(norm(w),'')
        for h,ws in HOSPITALS.items():
            for w in sorted(ws,key=len,reverse=True): skill=skill.replace(norm(w),'')
        for w in sorted(noise,key=len,reverse=True): skill=skill.replace(w,'')
        skill=re.sub(r'[^a-z0-9\u4e00-\u9fff]','',skill)
        if len(skill)>=2:
            terms=[skill]
            for group in DISEASE_ALIASES:
                if any(norm(skill)==norm(w) for w in group): terms.extend(group)
            filtered=[r for r in rows if r.get('kind')!='expert' or any(norm(term) in norm(field(r,'公开专业方向','擅长方向','擅长')+' '+field(r,'对应病例','对应病症')) for term in terms)]
            rows=filtered
            subject=skill
    expert_options=[]
    if ordinal is not None and purposes==['expert']:
        options=previous.get('expert_options') or _expert_unique([r for r in previous.get('rows',[]) if r.get('kind')=='expert'])
        expert_options=options
        rows=[options[ordinal]] if 0<=ordinal<len(options) else []
    if previous and followup and set(purposes)<= {'appointment','waiting'}:
        experts=[r for r in previous.get('rows',[]) if r.get('kind')=='expert']
        if len(experts)==1:
            selected=experts[0]
            channel=field(selected,'预约渠道')
            if channel and 'appointment' in purposes:
                rows=[dict(selected,kind='appointment',fields={
                    '专家':field(selected,'姓名','专家姓名'),'医院':field(selected,'医院'),
                    '预约渠道':channel,'适用限制':field(selected,'匹配限制','使用条件')})]
    elif previous and followup and 'appointment' in purposes and set(purposes)<= {'expert','appointment','waiting'}:
        experts=[r for r in previous.get('rows',[]) if r.get('kind')=='expert']
        if len(experts)==1:
            selected=experts[0]
            rows=[selected,dict(selected,kind='appointment',fields={
                '专家':field(selected,'姓名','专家姓名'),'医院':field(selected,'医院'),
                '预约渠道':field(selected,'预约渠道') or '资料未列该专家预约渠道，请核对医院官方入口。',
                '适用限制':field(selected,'匹配限制','使用条件')})]
    # Explicit symptom-reference queries can search the symptom column without
    # treating a matching example as a diagnosis or importing its simulated age.
    if purposes==['clinical'] and not subject:
        keywords=re.split(r'[，,；;。？?、\s]+',t)
        keywords=[re.sub(r'(有什么症状|有哪些症状|对应什么病种|症状资料|症状|资料|查询|检索|请问|可能|哪些|是什么|有哪些|的)', '',k) for k in keywords]
        keywords=[re.sub(r'[^a-z0-9\u4e00-\u9fff]','',k) for k in keywords]
        keywords=[k for k in keywords if len(k)>=2]
        if keywords:
            matched=[]
            for r in rows:
                symptoms=norm(field(r,'常见症状','症状表现','症状'))
                score=sum(len(k) for k in keywords if k in symptoms)
                for k in keywords:
                    if len(k)>=4 and k not in symptoms:
                        grams={k[i:i+2] for i in range(len(k)-1)}
                        overlap=sum(g in symptoms for g in grams)
                        if overlap>=2 and overlap/len(grams)>=0.6: score+=overlap
                if score: matched.append((score,r))
            if matched: rows=[r for _,r in sorted(matched,key=lambda x:-x[0])]
            elif not departments: rows=[]
            subject='、'.join(keywords)
    if 'source' in purposes and previous and not rows:
        rows=previous.get('rows',[])
    if 'source' in purposes:
        base=previous.get('rows',[]) if previous and followup else rows
        src_files={r.get('source_file') for r in base}
        src_ids={x for r in base for x in r.get('source_ids',[])}
        source_pairs={(r.get('source_file'),x) for r in base for x in r.get('source_ids',[])}
        sources=[r for r in data.get('sources',[]) if (not src_files or r.get('source_file') in src_files) and
                 (not src_ids or any(file==r.get('source_file') and re.search(r'(?<![A-Z0-9_])'+re.escape(x)+r'(?![A-Z0-9_])',body(r)) for file,x in source_pairs))]
    else:
        src_files={r.get('source_file') for r in rows}
        src_ids={x for r in rows for x in r.get('source_ids',[])}
        source_pairs={(r.get('source_file'),x) for r in rows for x in r.get('source_ids',[])}
        sources=[r for r in data.get('sources',[]) if r.get('source_file') in src_files and any(
            file==r.get('source_file') and re.search(r'(?<![A-Z0-9_])'+re.escape(x)+r'(?![A-Z0-9_])',body(r)) for file,x in source_pairs)]
    hit={'kind':'project_data','purposes':purposes,'departments':departments,'hospitals':hospitals,
         'subject':subject,'rows':rows,'sources':sources,'query':str(text),'compare':compare,
        'version':data.get('version'),'urgent':False,'ordinal':ordinal,'expert_options':expert_options}
    if context is not None: context.project_data_hit=hit
    return hit

def _short(s,n=230):
    s=re.sub(r'\s+',' ',str(s or '')).strip()
    return s if len(s)<=n else s[:n]+'…'

def _source_text(row):
    return '%s · %s · 第%s行' % (row.get('source_file',''),row.get('source_sheet',''),row.get('source_row',''))

def answer(hit):
    if not hit: return None
    rows=hit.get('rows',[]); purposes=hit['purposes']; subject=hit.get('subject') or '、'.join(hit.get('departments',[])) or '所询资料'
    if 'cost' in purposes and not hit.get('subject'):
        return '您想了解哪种疾病或具体检查、治疗项目的费用？不同项目的费用无法直接比较。'
    if 'hospital' in purposes:
        hospitals=[row for row in rows if row.get('kind')=='hospital']
        if not hit.get('departments') and not hit.get('hospitals'):
            return '想找哪个科室的医院？也可以先告诉我患者的主要不适。'
        if not hospitals:
            return '目前资料未核实所选地区有对应科室的医院，请补充就诊地区或向医院导诊确认。'
        return '\n'.join('%s：可核实有%s，可作为就诊选择。' %
            (field(row,'医院'),field(row,'科室')) for row in hospitals[:4])
    if not rows and 'source' not in purposes:
        if hit.get('ordinal') is not None:
            return '上一份专家清单没有这个序号，请按已列出的专家姓名或序号继续查询。'
        return '第二版资料中暂未找到%s的对应记录。请补充病种、医院或项目名称；未检索到不代表医院不提供该服务。' % subject
    lines=['按第二版资料整理%s：' % subject]
    if 'cost' in purposes:
        lines.append('费用均为参考预算；五院共用模型不能用于判定哪家实际更便宜，空白表示待核。香港资助价须符合资格；币种与费用窗口需一致。')
    if 'waiting' in purposes or 'appointment' in purposes:
        lines.append('未接实时号源；放号窗口、历史首诊中位数、检查/手术排期和治疗周期分别看。')
    if 'clinical' in purposes:
        lines.append('以下是资料中的病种与模拟情景，仅供了解常见症状及诊疗原则，不能据此确定个人诊断；表内模拟年龄不是当前患者信息。')
    order=('cost','comparison','expert','appointment','guide','waiting','clinical','fee_item')
    selected=[]
    for kind in order:
        pool=[r for r in rows if r.get('kind')==kind]
        if kind=='expert': pool=_expert_unique(pool)
        if kind in ('cost','comparison'):
            pool=[r for r in pool if re.match(r'^[A-Z]+\d+',_label(r))]
        if kind=='comparison' and pool:
            labels=list(dict.fromkeys(_label(r) for r in pool))[:3]
            pool=[r for r in pool if _label(r) in labels]
        # Show one same-path comparison across hospitals before moving to another path.
        cap=120 if kind=='expert' and any(w in hit['query'] for w in ('全部','各个','罗列','列出','所有')) else 10 if kind=='expert' else 7 if kind=='waiting' else 15 if kind=='comparison' else 6
        selected.extend(pool[:cap])
    unique=[]; seen=set()
    expert_number=0
    for r in selected:
        key=(r.get('kind'),field(r,'医院'),field(r,'姓名','专家姓名'),field(r,'科室')) if r.get('kind')=='expert' else (r.get('source_file'),r.get('source_sheet'),r.get('source_row'))
        if key not in seen: unique.append(r); seen.add(key)
    selected=unique
    for r in selected:
        kind=r.get('kind'); f=fields(r)
        if kind=='expert':
            expert_number+=1
            name=field(r,'姓名','专家姓名'); hospital=field(r,'医院'); clinic=field(r,'科室','方向'); skill=field(r,'公开专业方向','擅长方向','擅长'); title=field(r,'职称')
            line='%d. %s｜%s｜%s｜%s。擅长：%s' % (expert_number,name,hospital,clinic,title,skill)
            limit=field(r,'匹配限制','使用条件')
            if limit: line+='；适用限制：'+_short(limit,150)
            lines.append(line)
        elif kind in ('cost','comparison'):
            label=_label(r); hospital=field(r,'目标医院','医院','地区及就医路线','地区','就医路线')
            wanted=[(k,v) for k,v in f.items() if any(w in k for w in ('合计','折人民币','深圳参考','香港低','香港高','香港医疗','币种','费用窗口','本次方案','方案及','价格依据','收费依据','预约与','匹配专家','候选专家','建议科室','科室建议','匹配层级','服务匹配','方向与','深圳价格'))]
            line='• '+label+'｜'+hospital
            if wanted: line+='；'+'；'.join(k+'：'+(str(v) if v not in ('',None) else '待核') for k,v in wanted)
            else: line+='；'+_short(body(r),700)
            lines.append(line)
        else:
            relevant=[(k,v) for k,v in f.items() if v not in ('',None) and not ('来源' in k)]
            line='• '+'；'.join(k+'：'+_short(v,320) for k,v in relevant)
            if kind=='waiting':
                dates=[s for s in r.get('section_notes',[]) if re.search(r'20\d{2}',s)]
                if dates: line+='；统计口径：'+'；'.join(dates)
            lines.append(line)
    if 'expert' in purposes:
        lines.append('专家按公开擅长方向列出；当前执业、职称、院区、接诊年龄及号型以医院官方预约信息为准，不作疗效排名。')
    if 'source' in purposes:
        sources=hit.get('sources',[])[:20]
        for r in sources:
            links=[x.get('url','') if isinstance(x,dict) else str(x) for x in r.get('hyperlinks',[])]
            text=body(r)
            text+=' '+' '.join(x for x in links if x and x not in text)
            lines.append('来源：'+_short(text,1200)+'（'+_source_text(r)+'）')
        if not sources:
            for r in rows[:8]: lines.append('来源：'+_source_text(r))
    else:
        provenance=list(dict.fromkeys(_source_text(r) for r in selected))
        lines.append('资料位置：'+'；'.join(provenance[:8])+'。可追问“这些资料的来源链接是什么”。')
    if len(rows)>len(selected) and 'source' not in purposes:
        lines.append('另有相关记录，可按医院、病种或具体方案继续缩小范围。')
    return '\n'.join(lines)

def public_hit(hit):
    if not hit: return None
    return {k:hit[k] for k in ('kind','purposes','departments','hospitals','subject','geography','version','semantic','needs_clarification','waiting_type','clinic_scope','treatment_scope') if k in hit}

def result(hit):
    return dict(phase='ask',strategy='project_data_lookup',reply=answer(hit),bill=None,plan=None,json=None,
                json_ok=False,low_confidence=False,elapsed_sec=0.0,attempts=0,risk_flags=[],guard='project_data',
                project_data={'hit':public_hit(hit),'rows':hit.get('rows',[])[:60],
                              'sources':hit.get('sources',[])[:20], 'version':hit.get('version')})
