"""Fictional policy examples, including boundaries that change cash due."""
import unittest

from hfa_gateway.billing import estimate, InvalidEstimate


BASE = dict(visit_date='2026-12-27', hospital_id='hku-szh', department_id='内科',
            service_confirmed=True, visit_type='general')
HCV = dict(BASE, policy_choice='hcv', birth_year=1961, has_valid_hkid_or_exemption=True,
           eligible_fee_rmb=300, hcv_fx_hkd_per_rmb='1.255', hcv_base_balance_hkd=377, use_max=True)
HA = dict(BASE, policy_choice='ha_pilot', ha_followup_eligible=True, ha_pilot_approved=True,
          eligible_fee_rmb=600, ha_subsidy_remaining_rmb=2000)


class BillingTests(unittest.TestCase):
    def test_half_up_and_floor(self):
        for balance, paid, debit, cash in [(377, 300, 377, 0), (200, 159.36, 200, 140.64)]:
            r = estimate(dict(HCV, hcv_base_balance_hkd=balance))
            self.assertEqual((r['voucher_payment'], r['debit_hkd'], r['cash']), (paid, debit, cash))

    def test_reward_is_future_only_and_existing_rewards_are_spent_first(self):
        data = dict(HCV, reward_eligible=True, year_qualified_base_spend_hkd=800,
                    reward_received_this_year=False, hcv_fx_hkd_per_rmb=1, ineligible_fee_rmb=150)
        r = estimate(data)
        self.assertEqual((r['cash'], r['base_used_hkd'], r['future_reward_hkd']), (150, 300, 500))
        self.assertIn('2027年年底', r['message'])
        r = estimate(dict(data, hcv_reward_balance_hkd=120))
        self.assertEqual((r['reward_used_hkd'], r['base_used_hkd'], r['future_reward_hkd']), (120, 180, 0))
        self.assertEqual(estimate(dict(data, reward_received_this_year=True))['future_reward_hkd'], 0)
        self.assertEqual(estimate(dict(data, reward_eligible=False, hcv_reward_balance_hkd=300))['base_used_hkd'], 300)

    def test_personal_amount_and_hong_kong_no_conversion(self):
        r = estimate(dict(HCV, use_max=False, hcv_requested_pay_rmb=75))
        self.assertEqual((r['cash'], r['debit_hkd']), (225, 94))
        hk = dict(BASE, policy_choice='hcv', hospital_id='hk-registered', department_id='已登记门诊服务',
                  eligible_fee_hkd=430, ineligible_fee_hkd=20, hcv_requested_pay_hkd=190,
                  hcv_base_balance_hkd=220, birth_year=1957, has_valid_hkid_or_exemption=True)
        r = estimate(hk)
        self.assertEqual((r['currency'], r['cash'], r['debit_hkd']), ('HKD', 260, 190))

    def test_ha_examples(self):
        for cost, extra, left, grant, cash in [(600, 0, 2000, 500, 100), (600, 0, 300, 300, 300),
                                               (80, 0, None, 0, 80), (100, 0, 100, 0, 100),
                                               (600, 150, 2000, 500, 250), (600, 150, 0, 0, 750)]:
            r = estimate(dict(HA, eligible_fee_rmb=cost, ineligible_fee_rmb=extra,
                              ha_subsidy_remaining_rmb=left))
            self.assertEqual((r['subsidy_rmb'], r['cash']), (grant, cash))

    def test_no_implicit_balance_or_waiver(self):
        for key in ('hcv_fx_hkd_per_rmb', 'hcv_base_balance_hkd', 'birth_year', 'use_max'):
            r = estimate({k: v for k, v in HCV.items() if k != key})
            self.assertEqual((r['cash'], r['original']), (None, 300))
        for data in [dict(HA, ha_waiver_verified=True), dict(HA, ha_subsidy_remaining_rmb=None),
                     dict(HA, ha_pilot_approved=False), dict(HA, ha_followup_eligible=False)]:
            self.assertIsNone(estimate(data)['cash'])

    def test_calendar_eligibility_and_invalid_service(self):
        for d in ['2026-04-01', '2027-03-31']:
            self.assertEqual(estimate(dict(HA, visit_date=d))['cash'], 100)
        self.assertEqual(estimate(dict(HCV, visit_date='2026-01-01'))['cash'], 0)
        for data in [dict(HA, visit_date='2026-03-31'), dict(HA, visit_date='2027-04-01'),
                     dict(HA, visit_type='emergency'), dict(HA, department_id='口腔科'),
                     dict(HA, hospital_id='pku-szh'), dict(HCV, birth_year=1962),
                     dict(HCV, service_confirmed=False), dict(HCV, hospital_id='sz-people'),
                     dict(HCV, hospital_id='akj-szh'), dict(HCV, visit_type='inpatient')]:
            self.assertIsNone(estimate(data)['cash'])

    def test_ambiguous_or_bad_inputs(self):
        for data in [dict(HA, policy_choice=['ha_pilot', 'hcv']), dict(HCV, ha_subsidy_remaining_rmb=1),
                     dict(HA, eligible_fee_rmb=-1), dict(HA, ha_subsidy_remaining_rmb=2001),
                     dict(HCV, hcv_base_balance_hkd='8001'), dict(HCV, hcv_fx_hkd_per_rmb='NaN'),
                     dict(HCV, birth_year=True), dict(HA, eligible_fee_rmb='0.009'),
                     dict(HA, ha_pilot_approved='true'), dict(HCV, eligible_fee_hkd=50)]:
            with self.assertRaises(InvalidEstimate):
                estimate(data)
