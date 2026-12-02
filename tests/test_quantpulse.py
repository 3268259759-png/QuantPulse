import unittest
import quantpulse as q

class TestResearch(unittest.TestCase):
    def test_cost(self):
        net,fee=q.pnl(100,100.5,2500)
        self.assertAlmostEqual(net,9.99375); self.assertAlmostEqual(fee,2.50625)
    def test_deterministic(self):
        self.assertEqual(q.backtest(q.demo()),q.backtest(q.demo()))
    def test_no_lookahead(self):
        rows=q.demo(30)
        self.assertEqual(q.signal(rows[:6]),q.signal(rows[:6]+[]))
        for t in q.backtest(q.demo()):
            self.assertLessEqual(t['exit_ts']-t['entry_ts'],300000)
            self.assertLessEqual(t['notional'],q.MAX_NOTIONAL)
    def test_paper_stale(self):
        state=q.new_state()
        with self.assertRaises(ValueError): q.paper_step(state,[],dict(ts='1',bidPx='100',askPx='101'),40000)
        self.assertIsNone(state['position'])
    def test_paper_timeout(self):
        state=q.new_state(); now=600000
        state['position']=dict(entry_ts=now-300000,entry=100,notional=25)
        q.paper_step(state,[],dict(ts=str(now),bidPx='100',askPx='100.01'),now)
        self.assertIsNone(state['position']); self.assertEqual(state['trades'][0]['reason'],'timeout'); self.assertLess(state['equity'],50)
    def test_empty(self): self.assertEqual(q.stats([])['ending_equity'],50)

if __name__=='__main__': unittest.main()
