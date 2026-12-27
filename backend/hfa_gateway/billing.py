"""Local-only estimates. Inputs are fictional, never stored or forwarded."""
from datetime import date
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP
import json
from pathlib import Path
import re

RULES = json.loads((Path(__file__).resolve().parents[1] / 'knowledge' /
                    'payment_policies.json').read_text(encoding='utf8'))
COMMON = {'policy_choice', 'visit_date', 'hospital_id', 'department_id', 'visit_type',
          'service_confirmed', 'eligible_fee_rmb', 'ineligible_fee_rmb'}
HCV = {'birth_year', 'has_valid_hkid_or_exemption', 'hcv_base_balance_hkd',
       'hcv_reward_balance_hkd', 'reward_eligible', 'year_qualified_base_spend_hkd',
       'reward_received_this_year', 'hcv_fx_hkd_per_rmb', 'hcv_requested_pay_rmb',
       'use_max', 'eligible_fee_hkd', 'ineligible_fee_hkd', 'hcv_requested_pay_hkd'}
PILOT = {'ha_followup_eligible', 'ha_pilot_approved', 'ha_subsidy_remaining_rmb',
         'ha_waiver_verified'}
FLAGS = {'service_confirmed', 'has_valid_hkid_or_exemption', 'reward_eligible',
         'reward_received_this_year', 'use_max', 'ha_followup_eligible',
         'ha_pilot_approved', 'ha_waiver_verified'}


class InvalidEstimate(ValueError):
    pass


def number(data, key, *, places=2, cap=9999999, default=None):
    raw = data.get(key)
    if raw in (None, ''):
        return default
    fmt = r'[0-9]{1,7}' + (rf'(?:\.[0-9]{{1,{places}}})?' if places else '')
    if not re.fullmatch(fmt, str(raw)) or Decimal(str(raw)) > cap:
        raise InvalidEstimate('请核对金额、年份和换算率的范围与小数位数。')
    return Decimal(str(raw))


def active(rule, day):
    return rule.get('start', '') <= day <= rule.get('end', '9999-12-31')


def estimate(data):
    choice = data.get('policy_choice')
    if choice not in ('none', 'hcv', 'ha_pilot'):
        raise InvalidEstimate('同一次就诊只能选一项：长者医疗券或医管局病人先导计划。')
    if data.keys() - COMMON - (HCV if choice == 'hcv' else PILOT if choice == 'ha_pilot' else set()):
        raise InvalidEstimate('不能叠加政策或提交额外资料，请重新选择。')
    if any(type(data[k]) is not bool for k in FLAGS.intersection(data)):
        raise InvalidEstimate('请重新确认资格选项。')
    if any(type(data.get(k, '')) is not str for k in ('hospital_id', 'department_id', 'visit_type')):
        raise InvalidEstimate('请从列表选择机构、科室及就诊类型。')
    rule = RULES.get(choice, {})
    org = rule.get('providers', {}).get(data.get('hospital_id'), {})
    hk = org.get('region') == 'HK'
    unit = 'hkd' if hk else 'rmb'
    other = 'rmb' if hk else 'hkd'
    if any(key in data for key in ('eligible_fee_'+other, 'ineligible_fee_'+other,
                                   'hcv_requested_pay_'+other)) or (hk and 'hcv_fx_hkd_per_rmb' in data):
        raise InvalidEstimate('请按就诊地的账单币种填写费用。')
    eligible = number(data, 'eligible_fee_'+unit)
    excluded = number(data, 'ineligible_fee_'+unit, default=Decimal(0))
    total = None if eligible is None else eligible + excluded
    result = dict(policy_choice=choice, currency='HKD' if hk else 'CNY',
                  original=None if total is None else float(total), cash=None,
                  status='pending', label='按自报资料估算')
    def pending(message):
        return dict(result, message=message)

    if choice == 'none':
        if total is None:
            return pending('请填写本次费用。')
        return dict(result, status='estimated', cash=float(total), message='本次全额自付。')
    try:
        day = date.fromisoformat(data.get('visit_date')).isoformat()
    except (ValueError, TypeError):
        return pending('请填写有效的就诊日期。')
    if not active(rule, day):
        return pending('就诊日期不在本期计划内，请按原价预算。')
    if not org or not active(org, day):
        return pending('请核对就诊机构及适用日期，未确认前按原价预算。')
    if data.get('visit_type') not in ('general', 'specialist'):
        return pending('这里只估算指定门诊，请按原价预算。')
    if data.get('department_id') not in org['departments'] or not data.get('service_confirmed'):
        return pending('请确认本次就诊属于指定科室的适用门诊服务。')
    if choice == 'ha_pilot':
        if not (data.get('ha_followup_eligible') and data.get('ha_pilot_approved')):
            return pending('须为合资格病人，已有对应的覆诊预约并已获批。')
        if data.get('ha_waiver_verified'):
            return pending('可能豁免，须医管局核实。暂不估算豁免后的自付额。')
        if eligible is None:
            return pending('请先区分合规和不适用的费用。')
        limit = number(data, 'ha_subsidy_remaining_rmb', cap=rule['annual_rmb'])
        gap = max(eligible - rule['copay_rmb'], Decimal(0))
        if gap and limit is None:
            return pending('请填本计划期剩余资助额，不能用年度上限代替余额。')
        paid = min(gap, limit or Decimal(0))
        return dict(result, status='estimated', subsidy_rmb=float(paid), cash=float(total-paid),
                    message='按自报资料估算，实际资助和共付金额以院方结算为准。')

    year = int(day[:4])
    born = number(data, 'birth_year', places=0, cap=9999)
    if not born or not 1900 <= born <= year-rule['age'] or not data.get('has_valid_hkid_or_exemption'):
        return pending(f"须在就诊当年年满{rule['age']}岁，并持有效香港身份证或豁免登记证明书。")
    balance = number(data, 'hcv_base_balance_hkd', places=0, cap=rule['base_cap_hkd'])
    fx = Decimal(1) if hk else number(data, 'hcv_fx_hkd_per_rmb', places=3, cap=100)
    if balance is None or not fx:
        return pending('可考虑使用长者医疗券，实际抵扣取决于账户现有余额和院方结算。'
                       + ('请填基础券余额。' if hk else '请填基础券余额及就诊当月官方换算率。'))
    if eligible is None:
        return pending('请先区分合规和不适用的费用。')
    if data.get('use_max') and data.get('hcv_requested_pay_'+unit) not in (None, ''):
        raise InvalidEstimate('请在尽量用券和指定用券金额之间选择一种。')
    requested = eligible if data.get('use_max') else number(data, 'hcv_requested_pay_'+unit)
    if requested is None:
        return pending('请选择尽量用券，或填写本次想用券支付的金额。')
    qualified = (data.get('reward_eligible') and data['department_id'] not in org.get('no_reward', [])
                 and rule['reward_start'] <= day <= str(int(rule['reward_end'][:4])+1)+'-12-31')
    reward = number(data, 'hcv_reward_balance_hkd', places=0, default=Decimal(0)) if qualified else 0
    available = balance + reward
    payment = min(eligible, requested, (available / fx).quantize(Decimal('0.01'), rounding=ROUND_DOWN))
    debit = payment if hk else (payment * fx).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    if payment and not debit:
        return pending('本次换算不足以扣取一港元，请向收费处核实。')
    used_reward = min(debit, reward)
    used_base = debit - used_reward
    prior = number(data, 'year_qualified_base_spend_hkd')
    earned = (qualified and day <= rule['reward_end'] and prior is not None
              and data.get('reward_received_this_year') is False
              and prior < rule['threshold_hkd'] <= prior + used_base)
    msg = '按自报资料估算，实际扣券以院方及医健通记录为准。'
    if earned:
        msg += f"本次后预计获HK${rule['reward_hkd']}奖赏，供以后使用，有效至{year+1}年年底。"
    return dict(result, status='estimated', cash=float(total-payment), voucher_payment=float(payment),
                debit_hkd=float(debit), reward_used_hkd=float(used_reward), base_used_hkd=float(used_base),
                future_reward_hkd=rule['reward_hkd'] if earned else 0, message=msg)
