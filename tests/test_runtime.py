import json
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import lab
import quantpulse
from runtime import coverage, observe, single_instance


def raw(rows):
    return [[str(r['ts']), str(r['open']), str(r['high']), str(r['low']),
             str(r['close']), str(r['volume']), '0', '0', '1'] for r in reversed(rows)]


class TestRuntime(unittest.TestCase):
    def test_status_distinguishes_errors_stale_heartbeat_and_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            state = lab.fresh_state(lab.Settings())
            state['process'] = dict(pid=123, status='running')
            state['last_error'] = 'offline'
            observe(state, 100000, 10, False)
            lab.write_report(state, folder, 100000)
            quantpulse.save_json(folder / 'runner.json', dict(pid=123))
            with single_instance(folder):
                with patch('lab.time.time', return_value=100):
                    self.assertEqual(lab.paper_status(folder)['status'], 'data_error')
                with patch('lab.time.time', return_value=220):
                    self.assertEqual(lab.paper_status(folder)['status'], 'unresponsive')
                quantpulse.save_json(folder / 'runner.json', dict(pid=456))
                self.assertEqual(lab.paper_status(folder)['status'], 'starting')
            self.assertEqual(lab.paper_status(folder)['status'], 'stopped')
            self.assertEqual(lab.paper_status(folder)['process']['status'], 'stopped')

    def test_resume_skips_missing_ledger_and_honors_manual_stop(self):
        with tempfile.TemporaryDirectory() as directory, patch('lab.public_api', side_effect=RuntimeError('offline')) as api:
            folder = Path(directory)
            lab.paper(lab.Settings(), folder, 5, True, resume=True)
            self.assertFalse((folder / 'paper.sqlite').exists())
            lab.paper(lab.Settings(), folder, 5, True)
            stop = folder / 'stop.request'
            stop.touch()
            lab.paper(lab.Settings(), folder, 5, True, resume=True)
            self.assertTrue(stop.exists())
            self.assertEqual(api.call_count, 1)
            lab.paper(lab.Settings(), folder, 5, True)
            self.assertFalse(stop.exists())
            lab.paper(lab.Settings(), folder, 5, True, resume=True)
            with lab.connect(folder / 'paper.sqlite') as db:
                decisions = [json.loads(row[0]) for row in db.execute('SELECT body FROM decisions ORDER BY id')]
            self.assertEqual(len(decisions), 3)
            self.assertTrue(all(d['first_after_start'] for d in decisions))
            self.assertEqual(decisions[-1]['equity'], 50)

    def test_resume_cannot_initialize_an_empty_account(self):
        with tempfile.TemporaryDirectory() as directory, patch('lab.public_api') as api:
            folder = Path(directory)
            with lab.connect(folder / 'paper.sqlite'):
                pass
            with self.assertRaisesRegex(ValueError, 'no saved account'):
                lab.paper(lab.Settings(), folder, 5, True, resume=True)
            api.assert_not_called()
            self.assertFalse((folder / 'runner.json').exists())

    def test_drawdown_tracks_open_position_equity_peak(self):
        state = lab.fresh_state(lab.Settings(target=.9, stop=.9, hold_minutes=1000))
        state['position'] = dict(entry_ts=0, entry=100, notional=25)
        lab.step(state, [], dict(ts='1000', bidPx='140', askPx='140.01'), 1000)
        self.assertGreater(state['peak'], 59)
        lab.step(state, [], dict(ts='2000', bidPx='110', askPx='110.01'), 2000)
        self.assertTrue(state['halted'])
        self.assertIsNotNone(state['position'])

    def test_connection_closed_on_success_and_exception(self):
        with tempfile.TemporaryDirectory() as directory:
            db = lab.connect(Path(directory) / 'test.sqlite')
            with db:
                db.execute('SELECT 1')
            with self.assertRaises(sqlite3.ProgrammingError):
                db.execute('SELECT 1')
            db = lab.connect(Path(directory) / 'test.sqlite')
            with self.assertRaises(ValueError):
                with db:
                    raise ValueError('abort')
            with self.assertRaises(sqlite3.ProgrammingError):
                db.execute('SELECT 1')

    def test_lock_excludes_another_process_and_recovers_after_crash(self):
        with tempfile.TemporaryDirectory() as directory:
            child = subprocess.Popen([sys.executable, '-u', '-c',
                'import sys,time; from runtime import single_instance; '
                'lock=single_instance(sys.argv[1]); lock.__enter__(); print("ready"); time.sleep(30)',
                directory], cwd=Path(lab.__file__).parent, stdout=subprocess.PIPE, text=True)
            try:
                self.assertEqual(child.stdout.readline().strip(), 'ready')
                with self.assertRaises(RuntimeError):
                    with single_instance(directory):
                        self.fail('duplicate process admitted')
            finally:
                child.terminate()
                child.wait(timeout=5)
                child.stdout.close()
            with single_instance(directory):
                pass

    def test_coverage_excludes_failures_gaps_and_splits_midnight(self):
        state = {}
        midnight = 1767312000000
        observe(state, midnight - 10000, 10, True)
        observe(state, midnight + 10000, 10, True)
        self.assertEqual([d['observed_ms'] for d in state['monitor']['days'].values()], [10000, 10000])
        observe(state, midnight + 20000, 10, False)
        observe(state, midnight + 30000, 10, True)
        observe(state, midnight + 300000, 10, True)
        self.assertEqual(coverage(state, midnight + 300000)['observed_seconds'], 20)
        observe(state, midnight + 310000, 10, True)
        self.assertEqual(coverage(state, midnight + 310000)['observed_seconds'], 30)

    def test_three_poll_recovery_and_restart_keep_ledger(self):
        now = int(time.time() * 1000)
        rows = quantpulse.demo(100)
        offset = (now // 60000 - 100) * 60000 - rows[0]['ts']
        rows = [dict(r, ts=r['ts'] + offset) for r in rows]
        ticker = dict(ts=str(now), bidPx='100', askPx='100.01')
        with tempfile.TemporaryDirectory() as directory:
            responses = [RuntimeError('offline'), raw(rows), [ticker], raw(rows), [ticker]]
            with patch('lab.public_api', side_effect=responses), patch('lab.time.monotonic', side_effect=[0, 6, 0, 6]):
                lab.paper(lab.Settings(), directory, 5, False, max_polls=3)
            with lab.connect(Path(directory) / 'paper.sqlite') as db:
                state = json.loads(db.execute('SELECT body FROM state').fetchone()[0])
                self.assertEqual(db.execute('SELECT COUNT(*) FROM decisions').fetchone()[0], 3)
            self.assertEqual(state['monitor']['days'][quantpulse.day(now)]['attempts'], 3)
            self.assertEqual(state['errors'], 1)
            self.assertEqual(sum(state['polls'].values()), 2)
            self.assertIsNone(state['last_error'])
            self.assertEqual(state['equity'], 50)
            self.assertEqual(lab.paper_status(directory)['status'], 'stopped')
            self.assertIsNone(state['monitor']['last_usable'])
            with patch('lab.public_api', side_effect=[raw(rows), [ticker]]):
                lab.paper(lab.Settings(), directory, 5, True)
            with lab.connect(Path(directory) / 'paper.sqlite') as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM decisions').fetchone()[0], 4)
            report = json.loads((Path(directory) / 'latest.json').read_text(encoding='utf-8'))
            self.assertEqual(report['cumulative_realized_balance'], 50)
            self.assertEqual(report['process']['status'], 'stopped')
            self.assertFalse(report['live_approved'])

    def test_history_resume_and_source_guard(self):
        rows = quantpulse.demo(200)
        with tempfile.TemporaryDirectory() as directory:
            with patch('lab.public_api', side_effect=[raw(rows[100:]), RuntimeError('offline')]), patch('lab.time.sleep'):
                first = lab.fetch_history(lab.Settings(), directory, 200)
            self.assertEqual(first['rows'], 100)
            self.assertFalse(first['complete'])
            self.assertEqual(first['error'], 'offline')
            with patch('lab.public_api', return_value=raw(rows[:100])) as request, patch('lab.time.sleep'):
                second = lab.fetch_history(lab.Settings(), directory, 200)
            self.assertEqual(request.call_args.kwargs['after'], rows[100]['ts'])
            self.assertTrue(second['complete'])
            self.assertFalse(second['gaps'])
            self.assertIsNone(second['error'])
            self.assertEqual(quantpulse.load_csv(Path(directory) / 'candles.csv'), rows)
            with self.assertRaises(ValueError):
                lab.fetch_history(replace(lab.Settings(), instrument='BTC-USDT-SWAP'), directory, 200)

    def test_stuck_pagination_stops_with_partial_quality(self):
        rows = raw(quantpulse.demo(100))
        with tempfile.TemporaryDirectory() as directory:
            with patch('lab.public_api', return_value=rows), patch('lab.time.sleep'):
                quality = lab.fetch_history(lab.Settings(), directory, 200)
            self.assertFalse(quality['complete'])
            self.assertIn('did not advance', quality['error'])
            self.assertEqual(quality['rows'], 100)


if __name__ == '__main__':
    unittest.main()
