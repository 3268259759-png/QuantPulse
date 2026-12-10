import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import audit
import lab
from runtime import data_health, error_category, single_instance


def decision(ts, good=True, **extra):
    return ts, dict(action='no_signal' if good else 'data_error', usable=good, poll_seconds=10,
                    error=None if good else 'CERTIFICATE_VERIFY_FAILED',
                    quote=dict(ts=ts, bid=100, ask=100.01), **extra)


class TestAudit(unittest.TestCase):
    def test_errors_long_gaps_and_tail_are_not_observed_time(self):
        rows = [decision(0), decision(10000), decision(20000, False),
                decision(30000), decision(100000), decision(110000)]
        result = audit.window_audit(rows, 0, 120000, hours=120 / 3600)
        self.assertEqual(result['observed_seconds'], 20)
        self.assertEqual(result['usable_samples'], 5)
        self.assertEqual(result['longest_outage_seconds'], 90)
        self.assertEqual(result['error_categories']['tls_verification'], 1)
        self.assertEqual(result['sampled_but_unusable_seconds'], 20)
        self.assertEqual(result['without_adjacent_polls_seconds'], 80)

    def test_restart_splits_even_short_intervals_and_clips_window(self):
        rows = [decision(10000), decision(20000, first_after_start=True), decision(30000),
                decision(40000, False)]
        result = audit.window_audit(rows, 0, 45000, hours=30 / 3600)
        self.assertEqual(result['observed_seconds'], 10)
        self.assertEqual(result['sampled_but_unusable_seconds'], 10)
        self.assertEqual(result['without_adjacent_polls_seconds'], 10)

    def test_empty_window_is_entirely_without_adjacent_polls(self):
        result = audit.window_audit([decision(0)], 0, 86400001)
        self.assertEqual(result['attempts'], 0)
        self.assertEqual(result['without_adjacent_polls_seconds'], 86400)
        self.assertEqual(result['sampled_but_unusable_seconds'], 0)

    def test_rolling_boundary_clips_predecessor_and_legacy_is_conservative(self):
        rows = [decision(9000), decision(19000)]
        result = audit.window_audit(rows, 0, 25000, hours=10 / 3600)
        self.assertEqual(result['observed_seconds'], 4)
        self.assertEqual(result['attempts'], 1)
        legacy = []
        for ts in (0, 40000):
            _, body = decision(ts)
            del body['usable']
            del body['poll_seconds']
            legacy.append((ts, body))
        result = audit.window_audit(legacy, 0, 40000)
        self.assertEqual(result['observed_seconds'], 0)
        self.assertEqual(result['legacy_samples'], 2)

    def test_clock_rollback_does_not_double_count_and_future_records_are_flagged(self):
        rows = [decision(ts) for ts in (0, 10000, 5000, 15000, 30000)]
        result = audit.window_audit(rows, 0, 20000)
        self.assertEqual(result['observed_seconds'], 15)
        self.assertEqual(result['clock_reversals'], 1)
        self.assertEqual(result['future_records'], 1)

    def test_old_quote_cannot_be_declared_usable(self):
        ts, body = decision(100000)
        body['quote']['ts'] = 0
        self.assertFalse(audit.sample_usable(body, ts))
        body['quote']['ts'] = ts
        body['usable'] = 'false'
        self.assertFalse(audit.sample_usable(body, ts))
        state = dict(quote=dict(ts=0), last_action='no_signal', last_error=None)
        self.assertEqual(data_health(state, ts)['status'], 'stale')
        self.assertFalse(data_health(state, ts)['quote_fresh'])
        state['last_error'] = 'SSL: certificate verify failed'
        self.assertEqual(data_health(state, ts)['error_category'], 'tls_verification')

    def test_short_session_and_stopped_runner_cannot_pass_acceptance(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'paper.sqlite'
            state = lab.fresh_state(lab.Settings())
            state['quote'] = dict(ts=10000, bid=100, ask=100.01)
            with lab.connect(path) as db:
                db.execute('INSERT INTO state VALUES(1,?)', (json.dumps(state),))
                for ts, body in (decision(0), decision(10000)):
                    db.execute('INSERT INTO decisions(received,body) VALUES(?,?)', (ts,json.dumps(body)))
            before = path.read_bytes()
            with single_instance(directory):
                result = audit.standard_snapshot(directory, 10000)
            self.assertEqual(result['observation_coverage_pct'], 100)
            self.assertFalse(result['checks']['window_elapsed'])
            self.assertFalse(result['passed'])
            self.assertEqual(path.read_bytes(), before)
            stopped = audit.standard_snapshot(directory, 10000, hours=10 / 3600)
            self.assertFalse(stopped['checks']['runner_active'])
            self.assertFalse(stopped['passed'])

    def test_acceptance_requires_latest_usable_sample_even_with_fresh_quote(self):
        with tempfile.TemporaryDirectory() as directory:
            state = lab.fresh_state(lab.Settings())
            state['quote'] = dict(ts=10000, bid=100, ask=100.01)
            with lab.connect(Path(directory) / 'paper.sqlite') as db:
                db.execute('INSERT INTO state VALUES(1,?)', (json.dumps(state),))
                for ts, body in (decision(0), decision(5000), decision(10000, False)):
                    db.execute('INSERT INTO decisions(received,body) VALUES(?,?)', (ts,json.dumps(body)))
            with single_instance(directory):
                result = audit.standard_snapshot(directory, 10000, hours=10 / 3600, minimum_coverage=0)
            self.assertTrue(result['checks']['quote_fresh'])
            self.assertFalse(result['checks']['latest_sample_usable'])
            self.assertFalse(result['passed'])

    def test_freqtrade_heartbeat_does_not_establish_market_freshness(self):
        with tempfile.TemporaryDirectory() as directory:
            now = int(datetime(2026,12,2,10,tzinfo=timezone.utc).timestamp()*1000)
            path = Path(directory)
            (path/'freqtrade.log').write_text("2026-12-02 10:00:00,000 - worker - Bot heartbeat. state='RUNNING'\n",encoding='utf-8')
            result = audit.freqtrade_snapshot(path, now, inspect=lambda:dict(running=True))
            self.assertTrue(result['heartbeat_fresh'])
            self.assertEqual(result['market_data_freshness'], 'not_measured')
            stale = audit.freqtrade_snapshot(path, now+180000, inspect=lambda:dict(running=True))
            self.assertFalse(stale['heartbeat_fresh'])

    def test_freqtrade_candle_requires_recent_close_from_current_run(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            opened = 180000
            closed = opened + 60000
            seen = closed + 5000
            path = folder / 'quantpulse-candle.json'
            candle = dict(pair='NVDA/USDT:USDT', timeframe='1m', open_ms=opened,
                          observed_at_ms=seen, close=151.25, volume=10)
            path.write_text(json.dumps(candle), encoding='utf-8')
            def check(now, started=opened, running=True):
                state = dict(running=running, started_at=datetime.fromtimestamp(started/1000, timezone.utc).isoformat())
                return audit.freqtrade_snapshot(folder, now, inspect=lambda: state)['market_data_freshness']
            self.assertEqual(check(closed + 120000), 'fresh')
            self.assertEqual(check(closed + 120001), 'stale')
            self.assertEqual(check(seen, started=seen + 1), 'previous_session')
            self.assertEqual(check(seen, running=False), 'session_unconfirmed')
            self.assertEqual(check(seen - 1), 'invalid')
            path.write_text(json.dumps(dict(candle, volume=0)), encoding='utf-8')
            self.assertEqual(check(seen), 'no_volume')

    def test_bad_freqtrade_candle_preserves_standard_report(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            path = folder / 'quantpulse-candle.json'
            valid = dict(pair='NVDA/USDT:USDT', timeframe='1m', open_ms=180000,
                         observed_at_ms=241000, close=150.0, volume=1.0)
            for change in [dict(pair='BTC/USDT'), dict(timeframe='5m'), dict(close=float('nan')),
                           dict(volume=-1), dict(open_ms=180001), dict(observed_at_ms=239999)]:
                path.write_text(json.dumps(dict(valid, **change)), encoding='utf-8')
                self.assertEqual(audit.freqtrade_candle(folder, 245000, {})['market_data_freshness'], 'invalid')
            path.write_text('{', encoding='utf-8')
            with patch('audit.standard_snapshot', return_value=dict(passed=False, source_error='no paper ledger')):
                result = audit.generate(folder, freqtrade_folder=folder, now=245000)
            self.assertEqual(result['freqtrade']['market_data_freshness'], 'invalid')
            self.assertIn('记录无效', (folder / 'audit/latest.md').read_text(encoding='utf-8'))

    def test_missing_or_corrupt_sources_fail_closed_and_render_report(self):
        with tempfile.TemporaryDirectory() as directory, patch('audit.freqtrade_snapshot', return_value=dict(running=None,heartbeat_fresh=False)):
            root = Path(directory)
            result = audit.generate(root, now=100000)
            self.assertFalse(result['standard']['passed'])
            self.assertFalse(result['live_approved'])
            self.assertTrue((root/'audit/latest.html').exists())
            with lab.connect(root/'paper.sqlite') as db:
                db.execute('INSERT INTO state VALUES(1,?)', ('broken json',))
            result = audit.generate(root, now=100000)
            self.assertIn('source_error', result['standard'])
            with lab.connect(root/'paper.sqlite') as db:
                db.execute('UPDATE state SET body=?',('[]',))
            result = audit.generate(root, now=100000)
            self.assertIn('source_error', result['standard'])

    def test_error_categories(self):
        self.assertEqual(error_category('OKX HTTP 403'), 'http_forbidden')
        self.assertEqual(error_category('OKX HTTP 429'), 'rate_limit')
        self.assertEqual(error_category('request timed out'), 'timeout')

    def test_engineering_pass_does_not_authorize_trading(self):
        with tempfile.TemporaryDirectory() as directory, patch('audit.freqtrade_snapshot', return_value=dict(running=True,heartbeat_fresh=True)):
            state = lab.fresh_state(lab.Settings())
            state['quote'] = dict(ts=10000,bid=100,ask=100.01)
            with lab.connect(Path(directory)/'paper.sqlite') as db:
                db.execute('INSERT INTO state VALUES(1,?)',(json.dumps(state),))
                for ts,body in (decision(0),decision(5000),decision(10000)):
                    db.execute('INSERT INTO decisions(received,body) VALUES(?,?)',(ts,json.dumps(body)))
            with single_instance(directory):
                result=audit.generate(directory,now=10000,hours=10/3600)
            self.assertTrue(result['standard']['passed'])
            self.assertFalse(result['live_approved'])

    def test_audit_failure_does_not_interrupt_paper_state_commit(self):
        with tempfile.TemporaryDirectory() as directory, patch('lab.public_api',side_effect=RuntimeError('offline')), patch('audit.generate',side_effect=TypeError('report unavailable')) as generate:
            lab.paper(lab.Settings(),directory,5,True,audit_reports=True)
            with lab.connect(Path(directory)/'paper.sqlite') as db:
                state=json.loads(db.execute('SELECT body FROM state').fetchone()[0])
            self.assertEqual(state['equity'],50)
            self.assertEqual(state['errors'],1)
            self.assertEqual(state['process']['status'],'stopped')
            self.assertEqual(generate.call_count,2)


if __name__ == '__main__':
    unittest.main()
