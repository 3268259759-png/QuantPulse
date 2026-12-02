import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

import accounting
import funding
import lab
import quantpulse


def spec(**changes):
    return dict(instId='NVDA-USDT-SWAP', instType='SWAP', ctType='linear',
                settleCcy='USDT', ctValCcy='NVDA', ctVal='0.01', minSz='0.2',
                lotSz='0.1', tickSz='0.01', **changes)


class TestAccounting(unittest.TestCase):
    def test_sizing_rounds_down_and_respects_minimum_and_maximum(self):
        frozen = accounting.contract_spec(spec(), 'NVDA-USDT-SWAP')
        order = accounting.size_order(frozen, 100.03, 25)
        self.assertEqual(order['contracts'], '24.9')
        self.assertLessEqual(order['notional'], 25)
        self.assertAlmostEqual(order['base_quantity'], .249)
        frozen['minSz'] = '30'
        self.assertIsNone(accounting.size_order(frozen, 100, 25))
        frozen['minSz'] = '.2'
        frozen['maxMktSz'] = '.55'
        self.assertEqual(accounting.size_order(frozen, 100, 25)['contracts'], '0.5')

    def test_adverse_price_ticks(self):
        frozen = accounting.contract_spec(spec(), 'NVDA-USDT-SWAP')
        self.assertEqual(accounting.execution_price(100.001, 0, frozen, True), 100.01)
        self.assertEqual(accounting.execution_price(100.001, 0, frozen, False), 100)
        self.assertEqual(accounting.execution_price(100, .0002, frozen, True), 100.02)
        for value in ('nan', 'inf', 0, -1):
            with self.assertRaises(ValueError):
                accounting.execution_price(value, 0, frozen, True)

    def test_unsupported_or_mismatched_contracts_rejected(self):
        for changes in [dict(ctType='inverse'), dict(settleCcy='BTC'),
                        dict(ctValCcy='USD'), dict(ctMult='2'), dict(lotSz='0')]:
            with self.assertRaises(ValueError):
                accounting.contract_spec({**spec(), **changes}, 'NVDA-USDT-SWAP')

    def test_funding_uses_settlement_marks_signed_rates_and_boundaries(self):
        raw = dict(instrument='NVDA-USDT-SWAP', source='synthetic', coverage_start=0,
                   coverage_end=100, events=[dict(ts=10, realized_rate=1, mark_price=100),
                   dict(ts=20, realized_rate=-.001, mark_price=200),
                   dict(ts=30, realized_rate=.002, mark_price=150),
                   dict(ts=40, realized_rate=1, mark_price=100)])
        ledger = accounting.funding_ledger(raw, 'NVDA-USDT-SWAP', 'synthetic')
        self.assertAlmostEqual(accounting.funding_charge(ledger, 10, 30, 2), .2)
        with self.assertRaises(ValueError):
            accounting.funding_charge(ledger, 0, 101, 2)
        with self.assertRaises(ValueError):
            accounting.funding_ledger(raw, 'NVDA-USDT-SWAP', 'exchange')
        raw['events'].append(raw['events'][-1])
        with self.assertRaises(ValueError):
            accounting.funding_ledger(raw, 'NVDA-USDT-SWAP', 'synthetic')

    def test_backtest_funding_is_charged_once_without_hourly_double_count(self):
        rows = [dict(ts=60000 * (i + 1), open=100, high=100, low=100, close=100, volume=1)
                for i in range(100)]
        settings = lab.Settings(strategy='trend', fee=0, slippage=0, spread=0, stop=.5, target=.5)
        ledger = accounting.funding_ledger(dict(instrument=settings.instrument, source='synthetic',
            coverage_start=0, coverage_end=rows[-1]['ts'] + 60000,
            events=[dict(ts=rows[32]['ts'], realized_rate=.01, mark_price=120)]),
            settings.instrument, 'synthetic')
        with patch('lab.buy_signal', return_value=True):
            result = lab.simulate(rows, settings, ledger)
        self.assertAlmostEqual(result['funding'], .3)
        self.assertAlmostEqual(result['net_pnl'], -.3)
        with self.assertRaises(ValueError):
            lab.simulate(rows, replace(settings, funding_per_hour=.001), ledger)
        ledger['coverage_end'] -= 60000
        with self.assertRaises(ValueError):
            lab.simulate(rows, settings, ledger)

    def test_paper_contract_size_and_budget_gate(self):
        rows = quantpulse.demo(100)
        now = rows[-1]['ts'] + 60000
        ticker = dict(ts=str(now), bidPx='100', askPx='100.01')
        state = lab.fresh_state(lab.Settings(strategy='trend'))
        state['contract_spec'] = accounting.contract_spec(spec(), 'NVDA-USDT-SWAP')
        with patch('lab.buy_signal', return_value=True):
            self.assertEqual(lab.step(state, rows, ticker, now), 'paper_entry')
        self.assertLessEqual(state['position']['notional'], 25)
        self.assertIn('contracts', state['position'])
        self.assertEqual(state['position']['entry'], 100.04)
        state = lab.fresh_state(lab.Settings(strategy='trend'))
        state['contract_spec'] = {**accounting.contract_spec(spec(), 'NVDA-USDT-SWAP'), 'minSz': '1000'}
        with patch('lab.buy_signal', return_value=True):
            self.assertEqual(lab.step(state, rows, ticker, now), 'below_minimum_order')
        self.assertIsNone(state['position'])
        self.assertFalse(state['entries'])

    def test_backtest_contract_quantities_and_ticks_match_sizing_rules(self):
        rows = [dict(ts=60000 * (i + 1), open=100.001, high=100.01, low=100,
                     close=100.001, volume=1) for i in range(100)]
        settings = lab.Settings(strategy='trend', spread=0, slippage=0)
        with patch('lab.buy_signal', return_value=True):
            result = lab.simulate(rows, settings, contract_spec=spec())
            skipped = lab.simulate(rows, settings, contract_spec={**spec(), 'minSz': '1000'})
        self.assertGreater(result['trades'], 0)
        for trade in result['trades_log']:
            self.assertEqual(trade['entry'], 100.01)
            self.assertEqual(trade['exit'], 100)
            self.assertEqual(trade['contracts'], '24.9')
            self.assertLessEqual(trade['notional'], 25)
        self.assertEqual(skipped['trades'], 0)

    def test_paper_spec_frozen_across_restart(self):
        with tempfile.TemporaryDirectory() as directory, patch('lab.public_api', side_effect=RuntimeError('offline')):
            lab.paper(lab.Settings(), directory, 5, True, contract_spec=spec())
            lab.paper(lab.Settings(), directory, 5, True, contract_spec=spec())
            with self.assertRaises(ValueError):
                lab.paper(lab.Settings(), directory, 5, True)
            with self.assertRaises(ValueError):
                lab.paper(lab.Settings(), directory, 5, True, contract_spec={**spec(), 'lotSz': '1'})


class TestFundingArchive(unittest.TestCase):
    def test_mark_candle_reconstruction_resumes_and_preserves_price_model(self):
        archive = dict(instrument='NVDA-USDT-SWAP', coverage_start=0, coverage_end=180000,
                       complete=True, error=None,
                       rates=[dict(ts=60000, realized_rate='.001'), dict(ts=120000, realized_rate='-.001')])
        with tempfile.TemporaryDirectory() as directory, patch('funding.time.sleep'):
            api = Mock(side_effect=[[[60000, '100', '101', '99', '100', '1']], RuntimeError('offline')])
            first = funding.build_ledger(api, archive, directory)
            self.assertFalse(first['complete'])
            self.assertFalse((Path(directory) / 'funding-ledger.json').exists())
            api = Mock(return_value=[[120000, '110', '111', '109', '110', '1']])
            ledger = funding.build_ledger(api, archive, directory)
            self.assertEqual(api.call_count, 1)
            self.assertTrue(ledger['complete'])
            validated = accounting.funding_ledger(ledger, 'NVDA-USDT-SWAP', 'exchange')
            self.assertIn('mark_candle_open', validated['mark_price_model'])
            self.assertAlmostEqual(accounting.funding_charge(validated, 0, 180000, 1), -.01)
            with self.assertRaises(ValueError):
                accounting.funding_ledger(first, 'NVDA-USDT-SWAP', 'exchange')

    def test_unconfirmed_or_missing_mark_is_never_substituted(self):
        archive = dict(instrument='NVDA-USDT-SWAP', coverage_start=0, coverage_end=120000,
                       complete=True, error=None, rates=[dict(ts=60000, realized_rate='.001')])
        with tempfile.TemporaryDirectory() as directory:
            result = funding.build_ledger(Mock(return_value=[[60000, '100', '101', '99', '100', '0']]), archive, directory)
            self.assertFalse(result['complete'])
            self.assertIn('Missing confirmed', result['error'])
            self.assertFalse((Path(directory) / 'funding-ledger.json').exists())

    def test_resume_uses_actual_rate_and_original_cursor(self):
        def row(ts):
            return dict(instId='NVDA-USDT-SWAP', fundingTime=str(ts),
                        fundingRate='99', realizedRate='.001')
        with tempfile.TemporaryDirectory() as directory, patch('funding.time.sleep'):
            api = Mock(side_effect=[[row(300), row(200)], RuntimeError('offline')])
            first = funding.archive_rates(api, 'NVDA-USDT-SWAP', 100, 400, directory)
            self.assertFalse(first['complete'])
            self.assertEqual(first['rates'][0]['realized_rate'], '0.001')
            api = Mock(return_value=[row(100)])
            second = funding.archive_rates(api, 'NVDA-USDT-SWAP', 100, 400, directory)
            self.assertEqual(api.call_args.kwargs['after'], 200)
            self.assertTrue(second['complete'])
            self.assertEqual(len(second['rates']), 3)
            self.assertIsNone(second['error'])
            with self.assertRaises(ValueError):
                funding.archive_rates(api, 'NVDA-USDT-SWAP', 0, 400, directory)

    def test_unknown_realized_rate_and_empty_history_do_not_become_zero(self):
        for page in [[], [dict(instId='NVDA-USDT-SWAP', fundingTime='200', fundingRate='.1', realizedRate='')]]:
            with tempfile.TemporaryDirectory() as directory:
                result = funding.archive_rates(Mock(return_value=page), 'NVDA-USDT-SWAP', 100, 400, directory)
                self.assertFalse(result['complete'])
                self.assertTrue(result['error'])
                self.assertEqual(result['rates'], [])
                stored = json.loads((Path(directory) / 'funding-rates.json').read_text(encoding='utf-8'))
                self.assertEqual(result, stored)


if __name__ == '__main__':
    unittest.main()
