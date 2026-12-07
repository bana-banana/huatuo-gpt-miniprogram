"""Evidence-only comparison of general outpatient booking rules."""
from __future__ import annotations

import copy
import json
from pathlib import Path

from . import config

DATA_PATH = Path(config.KB_DIR) / 'appointments/general_outpatient.json'


def query(plan, context=None):
    """Select examples by the authorized scope, never a specialty queue."""
    try:
        data = json.loads(DATA_PATH.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = {}
    geography = plan.get('geography', '')
    regions = ('香港', '深圳') if geography == '两地' else (geography,)
    hospitals = plan.get('hospitals') or []
    rows = [copy.deepcopy(row) for row in data.get('records', [])
            if row.get('region') in regions and
            (not hospitals or row.get('institution') in hospitals)]
    source_ids = {sid for row in rows for sid in row.get('source_ids', [])}
    sources = [copy.deepcopy(source) for source in data.get('sources', [])
               if source_ids.intersection(source.get('source_ids', []))]
    hit = dict(kind='project_data', purposes=plan.get('purposes', ['waiting']),
               departments=[], hospitals=hospitals, subject='普通门诊首诊预约至问诊',
               geography=geography, rows=rows, sources=sources,
               query=plan.get('current_meaning', ''), version=data.get('version'),
               semantic=True, needs_clarification=False, expert_options=[],
               waiting_type='booking_to_consultation', clinic_scope='general_outpatient')
    if context is not None:
        context.project_data_hit = hit
    return hit


def reply(hit, sources_only=False):
    rows = (hit or {}).get('rows', [])
    if sources_only:
        sources = (hit or {}).get('sources', [])
        if not sources:
            return '本轮没有可核实的对应普通门诊预约规则来源。'
        lines = ['普通门诊预约规则的官方来源：']
        for source in sources:
            f = source['fields']
            lines.append(f['机构'] + '《' + f['资料'] + '》：' + f['链接'] +
                         '\n时间口径：' + f['时间口径'] + '；核查日期：' + f['核查日期'] + '。')
        lines.append('这些来源证明预约规则，不提供两地实际预约至问诊间隔的平均数或中位数。')
        return '\n\n'.join(lines)
    lines = ['按普通门诊首诊比较，预约至计划问诊的间隔＝预约单上的问诊时间－预约成功时间；到院后的候诊另计。实际开始问诊的间隔还须记录实际接诊时间。']
    if not rows:
        lines.append('当前没有所选地区或医院可核实的普通门诊预约规则，不能套用其他医院或专科轮候数据。')
        return '\n\n'.join(lines)
    lines.append('以下是两地的具体服务示例，比较的是官方预约日期范围：' if len(rows) > 1 else '以下是所选地区的具体服务示例：')
    for row in rows:
        f = row['fields']
        lines.append(row['region'] + '｜' + row['institution'] + '：' + f['服务范围'] + '。' +
                     f['预约规则'] + '。' + f['适用边界'] + '。')
    dates = sorted({row['fields']['核查日期'] for row in rows})
    publication = '；'.join(row['region'] + '来源' + ('发布于' + row['fields']['规则发布日期'] if row['fields'].get('规则发布日期') else '未标明规则发布日期') for row in rows)
    lines.append('核查日期：' + '、'.join(dates) + '。' + publication + '，当前安排须以官方预约系统为准。')
    lines.append('上述时限是可预约日期范围，不是平均等待、一定要等的天数或保证有号；所列示例不代表全市。缺少预约成功与问诊时间记录，不能计算实际相差多久，也不能判断哪地更快。')
    return '\n\n'.join(lines)
