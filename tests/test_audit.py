import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import audit_bot


class AuditTests(unittest.TestCase):
    def test_group_subquestions_are_separate_and_duplicate_posts_are_removed(self):
        post = {'id': 1, 'group_of_questions': {'questions': [
            {'id': 11, 'type': 'binary', 'my_forecasts': {'history': [{}]}},
            {'id': 12, 'type': 'numeric'}]}}
        rows = audit_bot.question_rows([post, post], {1})
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[0]['forecasted'])
        self.assertFalse(rows[1]['forecasted'])

    def test_conditional_audit_includes_both_submission_branches(self):
        post = {'id': 1, 'conditional': {'question_yes': {'id': 11, 'type': 'binary'},
                                       'question_no': {'id': 12, 'type': 'binary'}}}
        self.assertEqual(len(audit_bot.question_rows([post], set())), 2)

    def test_preflight_exposes_pending_queue_and_effective_credit(self):
        now = datetime.now(timezone.utc)
        post = {'id': 1, 'question': {'id': 11, 'type': 'binary', 'status': 'open',
                'open_time': (now-timedelta(minutes=1)).isoformat(),
                'scheduled_close_time': (now+timedelta(hours=2)).isoformat()}}
        with tempfile.TemporaryDirectory() as folder:
            output = str(Path(folder)/'audit.json')
            github_output = str(Path(folder)/'outputs')
            with patch.dict(os.environ, {'BOT_AUDIT_OUTPUT': output, 'GITHUB_OUTPUT': github_output, 'GITHUB_STEP_SUMMARY': ''}), \
                 patch.object(audit_bot, 'get_json', side_effect=[{'data': {'usage': 0, 'effective_budget': {'remaining_usd': 99.47, 'spend_usd': .53}}}, {'id': 308654}]), \
                 patch.object(audit_bot, 'list_posts', side_effect=[[post], [], [], []]), redirect_stdout(StringIO()):
                report = audit_bot.main(preflight=True)
            self.assertEqual(len(report['pending_open']), 1)
            self.assertEqual(json.loads(Path(output).read_text())['budget']['spend_usd'], .53)
            self.assertIn('has_pending=true', Path(github_output).read_text())

    def test_wrong_bot_token_is_a_failed_check(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.dict(os.environ, {'BOT_AUDIT_OUTPUT': str(Path(folder)/'audit.json'), 'GITHUB_OUTPUT': '', 'GITHUB_STEP_SUMMARY': ''}), \
                 patch.object(audit_bot, 'get_json', side_effect=[{'data': {}}, {'id': 123}]), redirect_stdout(StringIO()):
                with self.assertRaises(SystemExit):
                    audit_bot.main(preflight=True)

    def test_preflight_continues_if_one_series_is_unavailable(self):
        now = datetime.now(timezone.utc)
        post = {'id': 1, 'question': {'id': 11, 'status': 'open',
                'open_time': (now-timedelta(minutes=1)).isoformat(),
                'scheduled_close_time': (now+timedelta(hours=2)).isoformat()}}
        for responses in [[[post], [], RuntimeError()], [RuntimeError(), [post], []]]:
            with tempfile.TemporaryDirectory() as folder:
                with patch.dict(os.environ, {'BOT_AUDIT_OUTPUT': str(Path(folder)/'audit.json'), 'GITHUB_OUTPUT': '', 'GITHUB_STEP_SUMMARY': ''}), \
                     patch.object(audit_bot, 'get_json', side_effect=[{'data': {}}, {'id': 308654}]), \
                     patch.object(audit_bot, 'list_posts', side_effect=responses), redirect_stdout(StringIO()):
                    report = audit_bot.main(preflight=True)
                self.assertEqual(len(report['pending_open']), 1)
                self.assertEqual(report['errors'][0]['area'], 'metaculus_project')

    def test_both_series_unavailable_fails_preflight(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.dict(os.environ, {'BOT_AUDIT_OUTPUT': str(Path(folder)/'audit.json'), 'GITHUB_OUTPUT': '', 'GITHUB_STEP_SUMMARY': ''}), \
                 patch.object(audit_bot, 'get_json', side_effect=[{'data': {}}, {'id': 308654}]), \
                 patch.object(audit_bot, 'list_posts', side_effect=RuntimeError()), redirect_stdout(StringIO()):
                with self.assertRaises(SystemExit):
                    audit_bot.main(preflight=True)

    def test_rate_limited_project_keeps_full_audit_red_and_allows_independent_review(self):
        limited = RuntimeError("rate limited")
        limited.http_status = 429
        for responses, partial in (([[], [], limited], True), ([limited, limited], False)):
            with self.subTest(partial=partial), tempfile.TemporaryDirectory() as folder:
                report_path, outputs = Path(folder)/'audit.json', Path(folder)/'outputs'
                with patch.dict(os.environ, {'BOT_AUDIT_OUTPUT': str(report_path), 'GITHUB_OUTPUT': str(outputs),
                                             'GITHUB_STEP_SUMMARY': ''}), \
                     patch.object(audit_bot, 'get_json', side_effect=[{'data': {}}, {'id': 308654}]), \
                     patch.object(audit_bot, 'list_posts', side_effect=responses), redirect_stdout(StringIO()):
                    with self.assertRaises(SystemExit) as error:
                        audit_bot.main()
                self.assertEqual(error.exception.code, 1)
                self.assertEqual(json.loads(report_path.read_text())['errors'][0]['http_status'], 429)
                self.assertIn(f'partial_project_read={str(partial).lower()}\n', outputs.read_text())

    def test_throttled_get_waits_for_seconds_or_http_date_and_recovers(self):
        url = 'https://www.metaculus.com/api/posts/'
        for hint, expected in [('38', 38), ('Thu, 01 Jan 1970 00:00:28 GMT', 28), ('invalid', 15)]:
            with self.subTest(hint=hint):
                error = HTTPError(url, 429, 'Too Many Requests', {'Retry-After': hint}, None)
                with patch.object(audit_bot, 'urlopen', side_effect=[error, BytesIO(b'{}')]) as request, \
                     patch.object(audit_bot.time, 'time', return_value=0), patch.object(audit_bot.time, 'sleep') as sleep:
                    self.assertEqual(audit_bot.get_json(url, 'fake', 'Token'), {})
                sleep.assert_called_once_with(expected)
                self.assertEqual(request.call_count, 2)

    def test_excessive_retry_after_defers_instead_of_retrying_early(self):
        url = 'https://www.metaculus.com/api/posts/'
        errors = [HTTPError(url, 429, 'Too Many Requests', {'Retry-After': '60'}, None) for _ in range(2)]
        with patch.object(audit_bot, 'urlopen', side_effect=errors) as request, patch.object(audit_bot.time, 'sleep') as sleep:
            with self.assertRaises(RuntimeError) as caught:
                audit_bot.get_json(url, 'fake', 'Token')
        self.assertEqual(caught.exception.http_status, 429)
        self.assertEqual(request.call_count, 2)
        sleep.assert_called_once_with(60)

    def test_transient_read_error_is_retried_but_auth_failure_is_not(self):
        from io import BytesIO
        from urllib.error import HTTPError
        transient = HTTPError('https://www.metaculus.com/api/posts/', 503, 'Unavailable', {}, None)
        with patch.object(audit_bot, 'urlopen', side_effect=[transient, BytesIO(b'{"results": []}')]) as request, \
             patch.object(audit_bot.time, 'sleep') as sleep:
            self.assertEqual(audit_bot.get_json('https://www.metaculus.com/api/posts/', 'fake', 'Token'), {'results': []})
            self.assertEqual(request.call_count, 2)
            sleep.assert_called_once()
        denied = HTTPError('https://www.metaculus.com/api/posts/', 401, 'Denied', {}, None)
        with patch.object(audit_bot, 'urlopen', side_effect=denied) as request, \
             patch.object(audit_bot.time, 'sleep') as sleep:
            with self.assertRaises(RuntimeError) as context:
                audit_bot.get_json('https://www.metaculus.com/api/posts/', 'fake', 'Token')
            self.assertEqual(context.exception.http_status, 401)
            request.assert_called_once()
            sleep.assert_not_called()
