# QuantPulse v0.1.0 — 5-minute quantitative research lab

**Research only. Local paper trading; no API keys, real orders, leverage or funds.**

A reproducible baseline for NVDA-USDT-SWAP using Python 3.10+ standard library. It fetches public market candles, simulates a long-only momentum baseline, and can run a local forward paper loop with bid/ask observations, state persistence and daily UTC JSON reports. Not a validated profitable strategy; not yet an ML model.

## Quick start (Windows / Linux / macOS)

```sh
python -m unittest discover -s tests -v
python quantpulse.py demo
python quantpulse.py backtest --input data/synthetic.csv --source synthetic
```

Synthetic results verify the pipeline only, not market performance. For real market research, in a jurisdiction where access is permitted:

```sh
python quantpulse.py fetch --rows 10000
python quantpulse.py backtest --input data/nvda.csv --source exchange
python quantpulse.py paper --out reports/paper --poll 10
```

Stop the loop with Ctrl+C. Restart with the same output folder to resume the local state. Do not run multiple instances in one folder. Keep the computer awake and connected. The paper loop writes each day's UTC report and a cumulative summary as observations arrive. No trades are sent to OKX. The paper balance starts at 50 fictional USDT; notional is at most 25 USDT, no leverage. The bot can choose not to trade.

## Method and limitations

- Signal: 5-minute close return >= 0.15%; baseline chosen for illustration, not optimized. Backtest enters at next minute open, with adverse slippage. Stops/targets are ±0.5%, timeout 5 minutes. When both barriers are hit in one OHLC bar, stop wins. Gaps through stops use the worse opening price. Candles must be continuous; missing minutes fail validation rather than being silently interpolated.
- Costs: illustrative 5 bps taker fee each side and 2 bps slippage each side; funding, market impact and exchange-specific fees not modeled. Paper uses observed bid/ask plus adverse slippage; 10-second polling may miss intraperiod moves. No execution guarantee. Contract size and minimum order quantity not enforced in this local simulator.
- Risk: no more than 10 entries per day and no new entries after 1 USDT realized daily loss; these are entry gates, not guaranteed loss caps. Exits can cross midnight. Stale/invalid quotes prevent new activity, and open positions remain simulated until fresh data resumes. Reports use realized drawdown, not intratrade mark-to-market drawdown.
- Backtest and forward paper are different execution models. No statistical out-of-sample result yet. No test result implies future profits. No API availability or product eligibility verified in the development environment.

## Roadmap / release gate

1. Obtain contract-specific real data, trades and order-book snapshots; validate data and fees.
2. Add time-ordered train/validation/test with purge of overlapping 5-minute labels; compare no-trade and simple baselines with logistic regression/gradient boosting. Report out-of-sample metrics, uncertainty, net return and drawdown.
3. Run local forward paper and, if eligible and supported, exchange demo separately. Audit reconnects, timeouts, order sizes, execution quality and daily reports. Do not use leverage to compensate for weak signals.
4. Only consider a separate real-money deployment after independent validation, eligibility, account and API risk review. No live adapter in v0.1.

## 中文说明

本项目第一版为研究原型，自动获取公开行情、运行无杠杆本地模拟交易、记录信号和成交并输出每日 UTC 报告。50 USDT 为虚拟本金，不能充值或真实下单。先用合成数据验证程序，再用真实数据回测与样本外验证。实际收益未经验证，不应在简历中将模拟盈利写成实盘盈利。

Official API documentation: https://www.okx.com/docs-v5/en/  
Fee reference: https://www.okx.com/help/stock-perpetuals-faq

MIT license. No affiliation with OKX or NVIDIA.
