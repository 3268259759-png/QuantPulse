import json
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

import lab
import paper_funding as pf


def ledger(events):
    return dict(instrument=lab.Settings().instrument, source='exchange', complete=True,
                coverage_start=0, coverage_end=2 * pf.DAY_MS, events=events,
                mark_price_model='confirmed_1m_mark_candle_open_at_nominal_settlement')


def event(ts, rate='.01'):
    return dict(ts=ts, realized_rate=rate, mark_price='120')


class PaperFundingTests(unittest.TestCase):
    def test_signed_cost_boundary_legacy_quantity_and_open_position(self):
        start = pf.DAY_MS
        end = start + pf.DAY_MS
        state = lab.fresh_state(lab.Settings(funding_per_hour=.001))
        state['trades'] = [dict(entry_ts=start-60000, exit_ts=start, entry=100, notional=20),
                           dict(entry_ts=start, exit_ts=start+3600000, entry=100, notional=25)]
        state['position'] = dict(entry_ts=start+3600000, entry=100, notional=25, base_quantity=.25)
        marks = ledger([event(start), event(start+3600000, '-.02'), event(end-60000), event(end)])
        result = pf.reconcile(state, marks, start, end)
        self.assertEqual([Decimal(e['cost_usdt']) for e in result['events']],
                         [Decimal('.24'), Decimal('-.6'), Decimal('.3')])
        self.assertEqual(Decimal(result['reconstructed_cost_usdt']), Decimal('-.06'))
        self.assertEqual(Decimal(result['hourly_cost_usdt']), Decimal('.6'))
        self.assertEqual(Decimal(result['difference_usdt']), Decimal('-.66'))

    def test_empty_account_requires_complete_settlements_before_zero(self):
        state = lab.fresh_state(lab.Settings())
        raw = ledger([event(60000)])
        for change in [dict(complete=False), dict(coverage_end=60000), dict(source='synthetic'),
                       dict(events=[event(60000), event(60000)]), dict(mark_price_model='forecast')]:
            with self.assertRaises(ValueError):
                pf.reconcile(state, dict(raw, **change), 0, pf.DAY_MS)
        self.assertEqual(pf.reconcile(state, raw, 0, pf.DAY_MS)['reconstructed_cost_usdt'], '0')

    def test_overlapping_positions_fail_closed(self):
        state = lab.fresh_state(lab.Settings())
        state['trades'] = [dict(entry_ts=1000, exit_ts=2000, notional=10, entry=1)]
        state['position'] = dict(entry_ts=1500, notional=10, entry=1)
        with self.assertRaisesRegex(ValueError, 'overlapping'):
            pf.reconcile(state, ledger([]), 0, pf.DAY_MS)

    def test_retries_then_offline_replay_without_modifying_account(self):
        day = date(1970, 1, 2)
        start = pf.DAY_MS
        state = lab.fresh_state(lab.Settings())
        state['monitor'] = dict(started_at=start-1, last_attempt=start+pf.DAY_MS)
        state['trades'] = [dict(entry_ts=start-1, exit_ts=start, notional=25, entry=100)]
        with tempfile.TemporaryDirectory() as directory, patch('funding.time.sleep'):
            folder = Path(directory)
            dbpath = folder / 'paper.sqlite'
            with lab.connect(dbpath) as db:
                db.execute('INSERT INTO state VALUES(1,?)', (json.dumps(state),))
                db.execute('INSERT INTO decisions(received, body) VALUES(?,?)', (start, '{}'))
            original = dbpath.read_bytes()
            rates = [dict(instId=lab.Settings().instrument, fundingTime=str(start), realizedRate='-.001')]
            api = Mock(side_effect=[rates, RuntimeError('offline')])
            partial = pf.generate(folder, day, api)
            self.assertEqual(partial['status'], 'incomplete')
            self.assertNotIn('reconstructed_cost_usdt', partial)
            api = Mock(return_value=[[start, '120', '121', '119', '120', '1']])
            result = pf.generate(folder, day, api)
            self.assertEqual(api.call_count, 1)
            self.assertEqual(result['status'], 'complete')
            self.assertEqual(Decimal(result['reconstructed_cost_usdt']), Decimal('-.03'))
            self.assertEqual(result['recorded_polls'], 1)
            self.assertEqual(pf.generate(folder, day, Mock(side_effect=AssertionError('network'))), result)
            self.assertEqual(dbpath.read_bytes(), original)
            self.assertIn('模拟持仓资金费核算', (folder/'funding-audit'/str(day)/'index.html').read_text(encoding='utf-8'))

    def test_no_reported_zero_before_the_observer_existed(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            state = lab.fresh_state(lab.Settings())
            state['monitor'] = dict(started_at=1, last_attempt=pf.DAY_MS)
            with lab.connect(folder/'paper.sqlite') as db:
                db.execute('INSERT INTO state VALUES(1,?)', (json.dumps(state),))
            api = Mock()
            result = pf.generate(folder, date(1970,1,1), api)
            self.assertEqual(result['status'], 'incomplete')
            self.assertNotIn('events', result)
            api.assert_not_called()
