"""Exercise launcher storage decisions without contacting a provider or user vault."""
import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import start_local
from hfa_gateway import config, credentials, llm_client, server


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.vault = {}
        self.log = io.StringIO()
        self.checks = []

        def verify():
            m = config.MODEL
            self.checks.append((m.provider, m.id))
            if m.key == 'synthetic-invalid':
                return False, {'code': 'MODEL_AUTH_ERROR', 'message': '密钥无效'}
            return True, {'model': m.id}

        for mock in (patch.object(config, 'MODEL', config.Model('openai', config.GPT_DEFAULT)),
                     patch.object(server, '_status', None),
                     patch.object(credentials, 'load', side_effect=lambda provider: self.vault.get(provider, '')),
                     patch.object(credentials, 'save', side_effect=self.vault.__setitem__),
                     patch.object(credentials, 'remove', side_effect=lambda p: bool(self.vault.pop(p, None))),
                     patch.object(llm_client, 'model_identity', side_effect=verify)):
            mock.start()
            self.addCleanup(mock.stop)

    def launch(self, choices, entered=None):
        with redirect_stdout(self.log), patch('builtins.input', side_effect=choices), \
                patch.object(start_local, 'prompt', side_effect=[] if entered is None else [entered]):
            start_local.configure(*start_local.choose_start())
        self.assertNotIn('synthetic-', self.log.getvalue())
        return config.MODEL

    def test_reuse_and_isolation(self):
        self.launch(['2'], 'synthetic-ds')
        self.assertEqual(self.launch(['3']).key, 'synthetic-ds')
        self.launch(['1', ''], 'synthetic-oa')
        self.assertEqual(self.launch(['1', '']).key, 'synthetic-oa')
        self.assertEqual(self.launch(['2']).key, 'synthetic-ds')
        self.assertEqual(self.checks[1], ('deepseek', config.DS_PRO))
        self.assertEqual(self.vault, {'openai': 'synthetic-oa', 'deepseek': 'synthetic-ds'})

    def test_replacement_forces_validation_before_overwrite(self):
        self.launch(['2'], 'synthetic-initial')
        with self.assertRaisesRegex(RuntimeError, '未保存'):
            self.launch(['4', '1', '2'], 'synthetic-invalid')
        self.assertEqual(self.launch(['2']).key, 'synthetic-initial')
        self.launch(['4', '1', '3'], 'synthetic-new')
        self.assertEqual(self.launch(['2']).key, 'synthetic-new')

    def test_removal_and_preview(self):
        self.vault.update(openai='synthetic-oa', deepseek='synthetic-ds')
        self.assertFalse(self.launch(['4', '2', '2', '0']).key)
        self.assertEqual(self.vault, {'openai': 'synthetic-oa'})
        credentials.load.assert_not_called()
        self.assertFalse(self.launch(['2'], '').key)
        self.assertFalse(self.checks)
        credentials.save.assert_not_called()

    def test_unavailable_store_never_overwrites(self):
        credentials.load.side_effect = PermissionError()
        self.assertEqual(self.launch(['2'], 'synthetic-temporary').key, 'synthetic-temporary')
        credentials.save.assert_not_called()
        self.assertIn('只在当前窗口', self.log.getvalue())
