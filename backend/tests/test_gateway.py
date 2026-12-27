"""Synthetic HTTP tests: exercise the actual gateway and replace only remote model I/O."""
import http.client
import io
import json
import threading
import time
import unittest
import urllib.error
from unittest.mock import patch

from hfa_gateway import catalog, clinical_ledger, config, llm_client, normalize, privacy, server


def response(data):
    return io.BytesIO(json.dumps(data, ensure_ascii=False).encode())


class DurationTests(unittest.TestCase):
    def test_time_units_and_unrelated_numbers(self):
        for text, display in [('2H','2小时'), ('1.5 hr','1.5小时'), ('30min','30分钟')]:
            ledger = clinical_ledger.ClinicalLedger()
            self.assertFalse(ledger.ingest(text, [dict(kind='symptom', evidence=text)]))
            accepted = ledger.ingest(text, [dict(kind='duration', evidence=text)])
            self.assertEqual(accepted[0]['evidence'], text)
            self.assertEqual(ledger.summary(), display)
        for text in ('2', '38.5', '38.5°C', '2mg', '2Hz', 'H2H', '2h30', '2mg/h', '预约要等2h吗？'):
            ledger = clinical_ledger.ClinicalLedger()
            self.assertFalse(ledger.ingest(text, [dict(kind='duration', evidence=text)]), text)


class GatewayTests(unittest.TestCase):
    model = config.Model('openai', 'gpt-6.1-terra', 'synthetic-only')
    base = 'https://api.openai.com/v1'
    metadata_path = '/models/gpt-6.1-terra'

    @classmethod
    def setUpClass(cls):
        cls.gateway = server.Gateway(('127.0.0.1', 0), server.Handler)
        cls.port = cls.gateway.server_port
        cls.worker = threading.Thread(target=cls.gateway.serve_forever, daemon=True)
        cls.worker.start()

    @classmethod
    def tearDownClass(cls):
        cls.gateway.shutdown()
        cls.gateway.server_close()

    def setUp(self):
        self.calls = []
        self.script = []
        self.grant_body = dict(version=privacy.VERSION, health=True, provider=self.model.provider, transfer=True)
        for mock in (patch.object(config, 'MODEL', self.model),
                     patch.object(server, 'API_TOKEN', ''),
                     patch.object(server, '_status', None),
                     patch.object(llm_client, '_cloud_open', self.stub)):
            mock.start()
            self.addCleanup(mock.stop)
        self.addCleanup(privacy._grants.clear)

    def stub(self, req, timeout):
        self.assertEqual(req.get_header('Authorization'), 'Bearer ' + self.model.key)
        if req.full_url == self.base + self.metadata_path:
            self.assertIsNone(req.data)
            if self.model.provider == 'deepseek':
                return response({'object':'list', 'data':[{'id':'deepseek-v4-pro'}, {'id':'deepseek-flash'}]})
            return response({'id': self.model.id})
        if req.full_url != self.base + '/chat/completions':
            raise AssertionError('Unexpected provider')
        payload = json.loads(req.data)
        self.calls.append(payload)
        if not self.script:
            raise AssertionError('Unexpected generation')
        answer = self.script.pop(0)
        if callable(answer):
            answer = answer()
        if isinstance(answer, dict):
            answer = json.dumps(answer, ensure_ascii=False)
        return response(dict(model=self.model.id, choices=[dict(
            finish_reason='stop', message={'content': answer})]))

    def call(self, path, data=None, token='', origin=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        headers = {'Content-Type': 'application/json', 'X-Consultation': token,
                   'Origin': origin or f'http://127.0.0.1:{self.port}'}
        try:
            conn.request('GET' if data is None else 'POST', '/api/' + path,
                         None if data is None else json.dumps(data).encode(), headers)
            resp = conn.getresponse()
            self.assertIn('no-store', resp.getheader('Cache-Control'))
            self.assertIsNone(resp.getheader('Access-Control-Allow-Origin'))
            return resp.status, json.loads(resp.read())
        finally:
            conn.close()

    def grant(self):
        status, data = self.call('consent', self.grant_body)
        self.assertEqual(status, 200)
        return data['data']['token']

    def test_local_billing_is_separate_from_consultation(self):
        bill = dict(policy_choice='ha_pilot', hospital_id='hku-szh', department_id='内科',
                    visit_date='2026-12-27', service_confirmed=True, visit_type='specialist',
                    ha_followup_eligible=True, ha_pilot_approved=True, eligible_fee_rmb=600,
                    ineligible_fee_rmb=150, ha_subsidy_remaining_rmb=2000)
        code, info = self.call('billing/estimate', bill)
        self.assertEqual((code, info['data']['cash']), (200, 250))
        for extra in (dict(policy_choice=['hcv', 'ha_pilot']), dict(text='private'), dict(insuranceId='employee')):
            code, info = self.call('billing/estimate', dict(bill, **extra))
            self.assertEqual((code, info['error']['code']), (422, 'BILLING_INPUT'))
        self.assertEqual(self.call('billing/estimate', bill, origin='https://example.org')[0], 403)
        self.assertFalse(self.calls)
        self.assertFalse(privacy._grants)

    def test_disclosure_and_access(self):
        for field, value in [('health', False), ('transfer', 'true'), ('transfer', False), ('version', 'old')]:
            status, _ = self.call('consent', {**self.grant_body, field: value})
            self.assertEqual(status, 403)
        other = 'deepseek' if self.model.provider == 'openai' else 'openai'
        self.assertEqual(self.call('consent', {**self.grant_body, 'provider': other})[0], 403)
        self.assertEqual(self.call('consent', {'version': privacy.VERSION, 'health': True, 'openai': True})[0], 403)
        status, info = self.call('health')
        self.assertEqual(status, 200)
        self.assertEqual(info['data']['model_provider'], self.model.provider)
        self.assertNotIn(self.model.key, str(info))
        self.assertEqual(self.call('consent', self.grant_body, origin='https://example.org')[0], 403)
        for path in ['project-data', 'triage/chat', 'cross-border']:
            self.assertEqual(self.call(path, {'text': '模拟问诊'})[0], 403)
        self.assertEqual(self.call('project-data?q=example')[0], 400)
        token = self.grant()
        for value in ['我叫小明，头痛', '138 0000 0000', 'A123456(7)', 'user@example.org',
                      '１８８００００１２３４', '住在深圳某街1号', '2000年1月1日']:
            status, data = self.call('triage/chat', {'text': value}, token)
            self.assertEqual(status, 422)
            self.assertNotIn(value, str(data))
        self.assertEqual(self.call('triage/chat', {'text': '头痛', 'name': 'demo'}, token)[0], 400)
        self.assertEqual(self.call('price', {'text': '普通门诊诊查费'}, token)[0], 404)
        self.assertEqual(self.calls, [])

    def test_no_key_fails_closed(self):
        with patch.object(config, 'MODEL', config.Model(self.model.provider, self.model.id)):
            status, data = self.call('health')
            self.assertEqual((status, data['data']['ready']), (503, False))
            self.assertEqual(self.call('consent', self.grant_body)[0], 503)
            self.assertFalse(privacy._grants)

    def test_timeout_and_revocation_during_review(self):
        token = self.grant()
        with patch.object(time, 'monotonic', return_value=time.monotonic() + 910):
            privacy.sweep()
        self.assertEqual(self.call('triage/chat', {'text': '头痛'}, token)[0], 403)
        token = self.grant()
        def withdraw():
            self.call('revoke', {}, token)
            return '医疗就医'
        self.script = [withdraw]
        self.assertEqual(self.call('triage/chat', {'text': '头痛'}, token)[0], 403)
        self.assertEqual(len(self.calls), 1)
        self.assertNotIn(token, privacy._grants)

    def test_http_error_does_not_echo(self):
        def unavailable():
            raise urllib.error.HTTPError('mock', 429, 'Quota', {}, response({'error': 'private-content'}))
        self.script = [unavailable]
        status, data = self.call('triage/chat', {'text': '模拟问诊'}, self.grant())
        self.assertEqual(status, 503)
        self.assertEqual(data['error']['code'], 'MODEL_RATE_LIMIT')
        for marker in ['private-content', '模拟问诊', 'synthetic-only', 'traceback', 'detail']:
            self.assertNotIn(marker, str(data))

    def test_duration_after_fever_and_headache(self):
        token = self.grant()
        self.script = [
            '医疗就医', '病情', '症状', {'年龄': [], '症状': ['头痛', '发热'], '时长': []},
            '症状', '症状', '否', '了解了，头痛伴发热。', '通过',
        ]
        status, result = self.call('triage/chat', {'text': '头痛、发热'}, token)
        self.assertEqual(status, 200, result)
        previous = result['data']['reply']
        self.assertIn('持续多久', previous)
        self.assertFalse(self.script)
        self.script = ['时长', '好的。', '通过']
        index = len(self.calls)
        status, result = self.call('triage/chat', {'text': '2天'}, token)
        self.assertEqual(status, 200, result)
        self.assertIn('年龄', result['data']['reply'])
        self.assertNotIn('持续多久', result['data']['reply'])
        self.assertIn('持续多久', self.calls[index]['messages'][-1]['content'])
        self.assertFalse(self.script)
        session = privacy.lookup(token).session
        self.assertEqual(session.missing_slots(), ['年龄'])
        self.assertEqual({f['text'] for f in session.verified_facts()}, {'头痛', '发热', '2天'})
        # A rejection with a reason must trigger revision, not a transport
        # error. Only the separately approved wording may leave the server.
        self.script = [
            '年龄', {'科室': '内科', '紧急度': '建议尽快就医（1~3 天内）', '依据': '模拟核验'},
            {'通过': True, '风险提示': '', '就诊提示': [], '问题': ''},
            '了解了，还伴有咳嗽。', '退回：患者未提及咳嗽。', '好的。', '通过',
        ]
        index = len(self.calls)
        status, result = self.call('triage/chat', {'text': '18'}, token)
        self.assertEqual(status, 200, result)
        self.assertIn('年龄', self.calls[index]['messages'][-1]['content'])
        self.assertIn('患者未提及咳嗽', self.calls[-2]['messages'][-1]['content'])
        self.assertNotIn('咳嗽', str(result))
        self.assertNotIn('退回', str(result))
        self.assertEqual(result['data']['phase'], 'summary')
        self.assertIn('18岁', result['data']['json']['病情摘要'])
        self.assertEqual(session.age_value, 18)
        self.assertFalse(self.script)

    def test_abbreviated_duration_and_department_request_before_age(self):
        token = self.grant()
        self.script = [
            '医疗就医', '病情', '症状', {'年龄': [], '症状': ['头痛', '发热'], '时长': []},
            '症状', '症状', '否', '了解了。', '通过',
            '时长', '已持续两小时。', '通过',
            '医疗就医', '是', '了解了。', '通过',
            '年龄', {'科室': '内科', '紧急度': '建议尽快就医', '依据': '模拟核验'},
            {'通过': True, '风险提示': '', '就诊提示': [], '问题': ''}, '好的。', '通过'
        ]
        for message, question in [('头痛、发热', '持续多久'), ('2h', '年龄'), ('我该挂什么科', '年龄')]:
            status, response = self.call('triage/chat', {'text': message}, token)
            self.assertEqual(status, 200, response)
            self.assertEqual(response['data']['phase'], 'ask')
            self.assertNotIn('json', response['data'])
            self.assertIn(question, response['data']['reply'])
        session = privacy.lookup(token).session
        self.assertEqual(session.missing_slots(), ['年龄'])
        self.assertEqual([f['evidence'] for f in session.verified_facts()], ['头痛', '发热', '2h'])
        status, response = self.call('triage/chat', {'text': '28'}, token)
        self.assertEqual(status, 200, response)
        self.assertEqual(response['data']['phase'], 'summary')
        self.assertEqual(response['data']['json']['病情摘要'], '头痛；发热；2小时；28岁')
        self.assertFalse(self.script)

    def test_short_headache_and_fever_review_only_unsupported_escalation(self):
        for duration, age, decision, urgent in (
                ('2h', '23', '尽快门诊', False), ('两小时', '28岁', '保留急诊', True),
                ('2h', '23', '无法确定', True), ('3天', '23', None, True), ('2h', '9', None, True)):
            with self.subTest(duration=duration, age=age, decision=decision):
                token = self.grant()
                self.script = [
                    '医疗就医', '病情', '症状', {'年龄': [], '症状': ['头痛', '发热'], '时长': []},
                    '症状', '症状', '否', '好的。', '通过', '时长', '好的。', '通过', '年龄',
                    {'科室': '急诊科', '紧急度': '立即急诊', '依据': '模拟模型初稿'},
                    *([decision] if decision else []),
                    {'通过': True, '风险提示': '', '就诊提示': [], '问题': ''}, '好的。', '通过']
                for message in ('头痛、发热', duration, age):
                    status, result = self.call('triage/chat', {'text': message}, token)
                    self.assertEqual(status, 200, result)
                report = result['data']['json']
                self.assertEqual(report['建议科室'], ['急诊科' if urgent else '内科'])
                self.assertEqual(report['就诊紧急度'], normalize.URGENCY_EMERGENCY if urgent else normalize.URGENCY_SOON)
                self.assertEqual('999' in result['data']['reply'], urgent)
                self.assertEqual(privacy.lookup(token).session.summary, report)
                self.assertFalse(self.script)

    def test_severe_headache_is_not_lost_in_extraction(self):
        token = self.grant()
        self.script = [
            '医疗就医', '病情', '症状', {'年龄': [], '症状': ['头痛', '发热'], '时长': []},
            '症状', '症状', '否', {'科室': '内科', '紧急度': '常规门诊即可', '依据': '模拟低估'},
            {'通过': True, '风险提示': '', '就诊提示': [], '问题': ''}, '好的。', '通过']
        status, result = self.call('triage/chat', {'text': '剧烈头痛、发热'}, token)
        self.assertEqual(status, 200, result)
        self.assertEqual(result['data']['json']['病情摘要'], '剧烈头痛；发热')
        self.assertEqual(result['data']['json']['就诊紧急度'], normalize.URGENCY_EMERGENCY)
        self.assertFalse(self.script)

    def test_review_never_accepts_ambiguous_or_repeated_rejection(self):
        token = self.grant()
        self.script = ['医疗就医', '病情', '症状', {'年龄': [], '症状': ['头痛'], '时长': []},
                       '症状', '否', '好的。', '通过', '时长', '好的。', '通过']
        for text in ['头痛', '2天']:
            self.assertEqual(self.call('triage/chat', {'text': text}, token)[0], 200)
        session = privacy.lookup(token).session
        for decisions, code in [
            (['通过，但患者信息有误'], 'REPLY_REVIEW_INVALID'),
            (['退回：患者信息有误'] * 3, 'SEMANTIC_REVIEW_FAILED'),
        ]:
            self.script = ['年龄', {'科室': '内科', '紧急度': '常规门诊即可', '依据': '模拟核验'},
                           {'通过': True, '风险提示': '', '就诊提示': [], '问题': ''}]
            for decision in decisions:
                self.script.extend(['好的。', decision])
            status, result = self.call('triage/chat', {'text': '18岁'}, token)
            self.assertEqual((status, result['error']['code']), (503, code))
            self.assertNotIn('患者信息有误', str(result))
            self.assertNotIn('data', result)
            self.assertEqual(session.missing_slots(), ['年龄'])
            self.assertIsNone(session.summary)
            self.assertIsNone(session.age_value)
            self.assertFalse(self.script)

    def test_generic_referral_is_reviewed_without_claiming_a_hospital(self):
        directory = catalog.get()
        self.assertFalse(directory.routing_departments)
        for symptom, age, proposed, expected in (
                ('发热', '9岁', '无匹配科室', '儿科'),
                ('牙疼', '9岁', '无匹配科室', '口腔科'),
                ('腹股沟包块', '22岁', '无匹配科室', '外科'),
                ('头痛', '18岁', '神经内科', '神经内科')):
            with self.subTest(symptom=symptom):
                token = self.grant()
                self.script = [
                    '医疗就医', '病情', '症状', {'年龄': [], '症状': [symptom], '时长': []},
                    '症状', '否', '保证可以报销。', '通过',
                    '时长', '好的。', '通过', '年龄',
                    {'科室': proposed, '紧急度': '建议尽快就医', '依据': '测试'},
                    {'通过': True, '风险提示': '', '就诊提示': [], '问题': ''},
                    '好的。', '通过',
                ]
                for text in (symptom, '2天', age):
                    status, response_data = self.call('triage/chat', {'text': text}, token)
                    self.assertEqual(status, 200, response_data)
                    self.assertNotIn('报销', str(response_data))
                report = response_data['data']['json']
                self.assertEqual(report['建议科室'], [expected])
                self.assertEqual(report['就诊紧急度'], normalize.URGENCY_SOON)
                self.assertNotIn('医院', response_data['data']['reply'])
                self.assertIn(expected, self.calls[-3]['messages'][-1]['content'])
                self.assertEqual(set(report), {'病情摘要', '建议科室', '就诊紧急度', '风险提示', '就诊提示'})
                self.assertFalse(self.script)
                self.assertFalse(directory.routing_departments)

    def test_urgent_short_label_survives_fever_minimum_and_bad_label_rolls_back(self):
        token = self.grant()
        self.script = [
            '医疗就医', '病情', '症状', {'年龄': [], '症状': ['发热'], '时长': []},
            '症状', '否', '好的。', '通过', '时长', '好的。', '通过',
            '年龄', {'科室': '内科', '紧急度': '无法判断', '依据': '测试'},
            {'科室': '内科', '紧急度': '急诊或常规门诊', '依据': '测试'},
        ]
        for text in ('发热', '2天'):
            self.assertEqual(self.call('triage/chat', {'text': text}, token)[0], 200)
        status, result = self.call('triage/chat', {'text': '18'}, token)
        self.assertEqual((status, result['error']['code']), (503, 'REPORT_URGENCY_INVALID'))
        self.assertFalse(self.script)
        self.assertIsNone(privacy.lookup(token).session.age_value)
        self.script = [
            '年龄', {'科室': '内科', '紧急度': '立即急诊', '依据': '测试'},
            {'通过': True, '风险提示': '', '就诊提示': [], '问题': ''}, '了解了。', '通过',
        ]
        status, result = self.call('triage/chat', {'text': '18'}, token)
        self.assertEqual(status, 200, result)
        self.assertEqual(result['data']['json']['就诊紧急度'], normalize.URGENCY_EMERGENCY)
        self.assertEqual(result['data']['json']['建议科室'], ['急诊科'])
        self.assertIn('立即', result['data']['reply'])

    def _abdominal_pain_intake(self):
        token = self.grant()
        self.script = [
            '医疗就医', '病情', '症状', {'年龄': [], '症状': ['肚子痛'], '时长': []},
            '症状', '否', '了解了。', '通过', '时长', '好的。', '通过',
        ]
        for text, question in [('我肚子痛', '持续多久'), ('一个小时', '年龄')]:
            status, result = self.call('triage/chat', {'text': text}, token)
            self.assertEqual(status, 200, result)
            self.assertIn(question, result['data']['reply'])
        return token

    def test_correct_and_review_once_without_repeating_intake(self):
        token = self._abdominal_pain_intake()
        self.script = [
            '年龄', {'科室': '内科', '紧急度': '常规门诊即可', '依据': '测试'},
            {'通过': False, '风险提示': '', '就诊提示': [], '问题': '模拟复核：分流等级不合适'},
            {'科室': '外科', '紧急度': '立即急诊／拨打１２０', '依据': '测试'},
            {'通过': True, '风险提示': '', '就诊提示': [], '问题': ''}, '了解了。', '通过',
        ]
        status, result = self.call('triage/chat', {'text':'78岁'}, token)
        self.assertEqual(status, 200, result)
        self.assertFalse(self.script)
        self.assertEqual(result['data']['json']['建议科室'], ['急诊科'])
        self.assertEqual(result['data']['json']['就诊紧急度'], normalize.URGENCY_EMERGENCY)
        self.assertIn('香港拨 999', result['data']['reply'])
        self.assertIn('内地拨 120', result['data']['reply'])
        self.assertNotIn('模拟复核', str(result))
        self.assertIn('急诊科', self.calls[-3]['messages'][-1]['content'])
        session = privacy.lookup(token).session
        self.assertEqual(session.clinical_ledger.turn, 3)
        self.assertEqual([f['text'] for f in session.verified_facts()], ['肚子痛','一个小时','78岁'])

    def test_rejected_urgent_report_is_not_published_or_downgraded(self):
        token = self._abdominal_pain_intake()
        self.script = [
            '年龄', {'科室': '急诊科', '紧急度': '尽快就医', '依据': '测试'},
            {'通过': False, '风险提示': '', '就诊提示': [], '问题': '模拟复核：请核实'},
            {'科室': '内科', '紧急度': '常规门诊即可', '依据': '测试'},
        ]
        status, result = self.call('triage/chat', {'text':'78岁'}, token)
        self.assertEqual((status,result['error']['code']), (503, 'REPORT_URGENT_UNVERIFIED'))
        self.assertIn('立即就近急诊', result['error']['message'])
        self.assertNotIn('data', result)
        self.assertNotIn('模拟复核', str(result))
        self.assertFalse(self.script)
        session = privacy.lookup(token).session
        self.assertIsNone(session.summary)
        self.assertEqual(session.missing_slots(), ['年龄'])
        self.assertEqual(session.clinical_ledger.turn, 2)

    def test_malformed_model_items_do_not_commit_or_leak(self):
        token = self.grant()
        self.script = ['医疗就医', '病情', '症状', {'年龄': [], '症状': ['头痛'], '时长': []},
                       '症状', '否', '好的。', '通过']
        self.assertEqual(self.call('triage/chat', {'text': '头痛'}, token)[0], 200)
        session = privacy.lookup(token).session
        for facts, purposes in [(['2天'], []), ([None], []), ([], [{'类型': '未知'}])]:
            self.script = ['医疗就医', '病情', '排除', '补充病程', '病情', '否', 'actual',
                           dict(意图='病情补充', 目的=purposes, 地区='未指定', 科室='未指定', 病种='',
                                医院='', 延续上文=True, 病情=facts, 澄清='')]
            status, result = self.call('triage/chat', {'text':'持续了2天左右'}, token)
            self.assertEqual((status, result['error']['code']), (503, 'MODEL_INVALID_INTAKE'))
            self.assertNotIn('2天', str(result))
            self.assertEqual([f['text'] for f in session.verified_facts()], ['头痛'])
        self.script = ['时长', '好的。', '通过']
        self.assertIn('年龄', self.call('triage/chat', {'text':'2天'}, token)[1]['data']['reply'])

    def test_unconfirmed_duration_and_interrupted_response(self):
        token = self.grant()
        self.script = ['医疗就医', '病情', '症状', {'年龄': [], '症状': ['头痛'], '时长': []},
                       '症状', '否', '好的。', '通过']
        self.assertEqual(self.call('triage/chat', {'text': '头痛'}, token)[0], 200)
        session = privacy.lookup(token).session
        def interrupted():
            raise http.client.IncompleteRead(b'private-test-content')
        self.script = ['时长', '好的。', interrupted]
        status, data = self.call('triage/chat', {'text': '2天'}, token)
        self.assertEqual(status, 503)
        self.assertEqual(data['error']['code'], 'MODEL_INTERRUPTED')
        self.assertNotIn('private-test-content', str(data))
        self.assertEqual(session.missing_slots(), ['时间', '年龄'])
        self.script = ['不确定', '好的。', '通过']
        status, data = self.call('triage/chat', {'text': '2天'}, token)
        self.assertEqual(status, 200, data)
        self.assertIn('持续', data['data']['reply'])
        self.assertEqual(session.missing_slots(), ['时间', '年龄'])

    def test_three_turn_intake_with_scripted_provider(self):
        token = self.grant()
        self.script = [
            '医疗就医', '病情', '症状', {'年龄': [], '症状': ['头痛'], '时长': []},
            '症状', '否', '了解了。', '通过',
            '时长', '好的。', '通过',
            '年龄',
            {'科室': '内科', '紧急度': '常规门诊即可', '依据': '模拟核验'},
            {'通过': True, '风险提示': '', '就诊提示': [], '问题': ''}, '了解了。', '通过'
        ]
        for text, expected in [('头痛', 'ask'), ('两天', 'ask'), ('28岁', 'summary')]:
            status, data = self.call('triage/chat', {'text': text}, token)
            self.assertEqual(status, 200, (data, len(self.calls)))
            self.assertEqual(data['data']['phase'], expected)
            self.assertFalse(set(data['data']) - {'phase', 'reply', 'json'})
        self.assertFalse(self.script)
        summary = data['data']['json']['病情摘要']
        for fact in ('头痛', '两天', '28岁'):
            self.assertIn(fact, summary)
        self.assertEqual(data['data']['json']['建议科室'], ['内科'])
        for call in self.calls:
            self.assertEqual(call['model'], self.model.id)
            if self.model.provider == 'deepseek':
                self.assertEqual(call['thinking'], {'type': 'disabled'})
                self.assertIn('max_tokens', call)
                self.assertFalse(set(call) & {'store', 'prompt_cache_options', 'reasoning_effort', 'max_completion_tokens'})
            else:
                self.assertIs(call['store'], False)
                self.assertEqual(call['prompt_cache_options'], {'mode': 'explicit'})
            self.assertNotIn(token, str(call))
            self.assertNotIn(self.model.key, str(call))
            self.assertNotIn('grammar', call)
        self.assertTrue(any(call.get('response_format') == {'type':'json_object'} for call in self.calls))
        other = self.grant()
        self.assertIsNone(privacy.lookup(other).session)
        previous = privacy.lookup(token)
        self.assertIsNotNone(previous.session)
        self.assertTrue(self.call('revoke', {}, token)[1]['data']['revoked'])
        self.assertIsNone(previous.session)
        self.assertEqual(self.call('triage/chat', {'text': '两天'}, token)[0], 403)
        self.assertIsNone(privacy.lookup(other).session)


class DeepSeekTests(GatewayTests):
    model = config.Model('deepseek', 'deepseek-flash', 'ds-synthetic-only')
    base = 'https://api.deepseek.com'
    metadata_path = '/models'

    def test_balance_failure_never_falls_back(self):
        def empty_balance():
            raise urllib.error.HTTPError('mock', 402, 'Payment', {}, response({'error':'private-content'}))
        self.script = [empty_balance]
        status, data = self.call('triage/chat', {'text':'虚构输入'}, self.grant())
        self.assertEqual(status, 503)
        self.assertEqual(data['error']['code'], 'MODEL_BALANCE')
        self.assertIn('DeepSeek', data['error']['message'])
        self.assertNotIn('private-content', str(data))
        self.assertEqual(len(self.calls), 1)

    def test_consent_bound_to_provider(self):
        token = self.grant()
        with patch.object(config, 'MODEL', GatewayTests.model):
            self.assertEqual(self.call('triage/chat', {'text':'测试输入'}, token)[0], 403)
            self.assertNotIn(token, privacy._grants)
            self.assertFalse(self.calls)


if __name__ == '__main__':
    unittest.main()
