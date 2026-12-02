import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import lab
import quantpulse


class TestLab(unittest.TestCase):
    def test_split_and_cash(self):
        rows = quantpulse.demo(1000)
        result = lab.compare(rows, 'synthetic', lab.Settings())
        self.assertEqual(result['split_ts'], rows[700]['ts'])
        self.assertEqual(result['strategies']['cash']['holdout']['net_pnl'], 0)
        for strategy in result['strategies'].values():
            for trade in strategy['development']['trades_log']:
                self.assertLessEqual(trade['exit_ts'], rows[700]['ts'])
            for trade in strategy['holdout']['trades_log']:
                self.assertGreaterEqual(trade['entry_ts'], rows[731]['ts'])

    def test_gap_and_nan_rejected(self):
        rows = quantpulse.demo(100)
        with self.assertRaises(ValueError):
            lab.validate_bars(rows[:40] + rows[41:])
        rows[0]['volume'] = float('nan')
        with self.assertRaises(ValueError):
            lab.validate_bars(rows)

    def test_costs_are_counted_once(self):
        net, fees, funding = lab.net_pnl(100, 100, 25, 3600000, lab.Settings(funding_per_hour=.001))
        self.assertAlmostEqual(net, -.05)
        self.assertAlmostEqual(fees, .025)
        self.assertAlmostEqual(funding, .025)

    def test_quote_validation(self):
        state = lab.fresh_state(lab.Settings())
        for ticker in [dict(ts='0', bidPx='100', askPx='101'), dict(ts='100000', bidPx='nan', askPx='101')]:
            with self.assertRaises(ValueError):
                lab.step(state, [], ticker, 100000)
        self.assertIsNone(state['position'])

    def test_duplicate_poll_and_midnight_entry_counter(self):
        rows = quantpulse.demo(100)
        now = rows[-1]['ts'] + 60000
        state = lab.fresh_state(lab.Settings(strategy='momentum'))
        ticker = dict(ts=str(now), bidPx='100', askPx='100.01')
        with patch('lab.buy_signal', return_value=True):
            self.assertEqual(lab.step(state, rows, ticker, now), 'paper_entry')
            state['position'] = None
            self.assertEqual(lab.step(state, rows, ticker, now), 'already_processed')
        self.assertEqual(state['entries'][quantpulse.day(now)], 1)

    def test_exits_work_during_pause(self):
        state = lab.fresh_state(lab.Settings())
        state['halted'] = True
        state['position'] = dict(entry_ts=0, entry=100, notional=25)
        self.assertEqual(lab.step(state, [], dict(ts='3600000', bidPx='100', askPx='100.01'), 3600000), 'position_managed')
        self.assertIsNone(state['position'])
        self.assertEqual(state['trades'][0]['reason'], 'timeout')

    def test_minimum_order(self):
        spec = dict(ctValCcy='NVDA', baseCcy='NVDA', ctVal='0.01', minSz='2')
        self.assertEqual(lab.minimum_order(spec, 100), 2)
        spec['ctValCcy'] = 'USD'
        with self.assertRaises(ValueError):
            lab.minimum_order(spec, 100)

    def test_failure_persists_and_restart_validates_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch('lab.public_api', side_effect=RuntimeError('offline')):
                lab.paper(lab.Settings(), directory, 5, True)
                lab.paper(lab.Settings(), directory, 5, True)
            with lab.connect(Path(directory) / 'paper.sqlite') as db:
                state = json.loads(db.execute('SELECT body FROM state').fetchone()[0])
            self.assertEqual(state['errors'], 2)
            self.assertEqual(state['equity'], 50)
            self.assertTrue((Path(directory) / 'latest.html').exists())
            with self.assertRaises(ValueError):
                lab.paper(replace(lab.Settings(), strategy='trend'), directory, 5, True)


if __name__ == '__main__':
    unittest.main()
