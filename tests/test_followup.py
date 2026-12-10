import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import followup
import lab
import quantpulse


def page(rows):
    return [[str(r[k]) for k in ('ts', 'open', 'high', 'low', 'close', 'volume')] + ['0', '0', '1']
            for r in reversed(rows)]


class TestFollowup(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.rows = quantpulse.demo(320)
        self.end = self.rows[-1]['ts'] + 60000
        self.reference = json.loads(followup.REFERENCE.read_bytes())
        self.reference['last_ts'] = self.rows[0]['ts'] - 60000
        self.ledger = dict(complete=True, instrument=lab.Settings().instrument, source='exchange',
                           coverage_start=self.rows[0]['ts'], coverage_end=self.end, events=[],
                           mark_price_model=self.reference['funding_mark_price_model'])

    def fetch(self, observed=()):
        return lab.fetch_history(lab.Settings(), self.folder, len(self.rows), end_before=self.end,
                                 observed_rows=observed)

    def test_partial_holes_resume_and_report(self):
        observed = self.rows[:100] + self.rows[150:280]
        with patch('lab.public_api', side_effect=[page(self.rows[280:]), RuntimeError('offline')]) as api, patch('lab.time.sleep'):
            partial = self.fetch(observed)
            self.assertEqual([(c.kwargs['after'], c.kwargs['limit']) for c in api.call_args_list],
                             [(self.end, 40), (self.rows[150]['ts'], 50)])
        self.assertFalse(partial['complete'])
        self.assertEqual(partial['rows'], 270)
        with patch('lab.public_api', return_value=page(self.rows[100:150])) as api, patch('lab.time.sleep'):
            complete = self.fetch(observed)
            self.assertEqual(api.call_count, 1)
        self.assertEqual(complete['from_observer'], 230)
        self.assertEqual(quantpulse.load_csv(self.folder / 'candles.csv'), self.rows)
        with patch('lab.public_api', side_effect=AssertionError('unexpected request')):
            self.assertTrue(self.fetch()['complete'])
        with self.assertRaisesRegex(ValueError, 'window changed'):
            lab.fetch_history(lab.Settings(), self.folder, 319, end_before=self.end)
        with self.assertRaisesRegex(ValueError, 'Conflicting'):
            self.fetch([dict(self.rows[0], volume=0)])

    def test_unconfirmed_missing_minute_cannot_complete(self):
        response = page(self.rows)
        response[1][-1] = '0'
        with patch('lab.public_api', return_value=response):
            quality = self.fetch(self.rows[:-3])
        self.assertFalse(quality['complete'])
        self.assertIn('Missing confirmed minute', quality['error'])
        self.assertEqual(quality['rows'], 317)

    def test_observer_read_only_and_source_guard(self):
        path = self.folder / 'paper.sqlite'
        self.assertEqual(followup.observed_minutes(path, 'OTHER', 0, self.end), [])
        self.assertFalse(path.exists())
        with lab.connect(path) as db:
            state = dict(settings=dict(instrument=lab.Settings().instrument), transport=dict(origin=lab.API_BASE))
            db.execute('INSERT INTO state VALUES (1,?)', (json.dumps(state),))
            db.executemany('INSERT INTO bars VALUES (?,?)', [(r['ts'], json.dumps(r)) for r in self.rows[:2]])
        self.assertEqual(followup.observed_minutes(path, lab.Settings().instrument, self.rows[1]['ts'], self.end),
                         self.rows[1:2])
        with self.assertRaisesRegex(ValueError, 'instrument or public origin'):
            followup.observed_minutes(path, 'OTHER', 0, self.end)

    def test_same_window_each_strategy_and_no_reselection(self):
        with patch('followup.MINUTES', len(self.rows)):
            result = followup.evaluate(self.reference, self.rows, self.ledger)
            self.assertEqual(result['selected_in_reference'], 'cash')
            expected = lab.simulate(self.rows, lab.Settings(strategy='trend'), self.ledger, self.reference['contract_spec'])
            self.assertEqual(result['strategies']['trend']['base']['net_pnl'], expected['net_pnl'])
            self.assertEqual(result['strategies']['cash']['stressed']['net_pnl'], 0)
            with self.assertRaisesRegex(ValueError, 'complete window'):
                followup.evaluate(dict(self.reference, last_ts=self.rows[0]['ts']), self.rows, self.ledger)
            with self.assertRaisesRegex(ValueError, 'Complete exchange funding'):
                followup.evaluate(self.reference, self.rows, dict(self.ledger, complete=False))

    def test_run_withholds_results_until_funding_is_complete(self):
        reference = self.folder / 'reference.json'
        quantpulse.save_json(reference, self.reference)
        out = self.folder / 'output'
        with patch('followup.REFERENCE', reference), patch('followup.MINUTES', len(self.rows)), patch(
                'followup.observed_minutes', return_value=self.rows), patch('lab.public_api', side_effect=RuntimeError('offline')):
            result = followup.run(out)
            self.assertEqual(result['stage'], 'rates')
            self.assertNotIn('strategies', result)
            self.assertIn('已结算费率', (out / 'followup.md').read_text(encoding='utf-8'))
            with patch('lab.public_api', return_value=[dict(instId=lab.Settings().instrument,
                       fundingTime=str(self.rows[0]['ts'] - 60000), realizedRate='0.0001')]):
                result = followup.run(out)
        self.assertEqual(result['status'], 'complete')
        self.assertEqual(result['funding_events'], 0)
        self.assertIn('三倍滑点', (out / 'followup.md').read_text(encoding='utf-8'))
        self.assertEqual(json.loads((out / 'followup.json').read_bytes()), result)
