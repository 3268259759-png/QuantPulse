# QuantPulse v0.3.0 — local research and paper observation

## v0.3 本机持续观察版

双击 `start-paper.cmd` 在后台启动**空仓观察**（50 USDT 虚拟本金），
双击 `status-paper.cmd` 查运行状态，`stop-paper.cmd` 请求停止。
也可在项目目录执行 `python manage.py start / status / stop`（每次选一个子命令）。
报告保存在 `reports/forward-cash-v03/latest.html`，流水为同目录的 `paper.sqlite`。
关闭终端不影响后台进程；关机/休眠会中断采样，开机后需再次启动。
本版不修改系统休眠设置，不安装开机服务。

空仓是延续 v0.2 的选择；本轮不根据更多历史结果自动切换策略。
活动策略仍可用 `lab.py paper --strategy ... --out 新目录` 单独研究。
实际资金费仍是未核实假设，Freqtrade 接入仍待完成。

```sh
python lab.py fetch --rows 10000 --out data/real-10000-v03
python lab.py compare --input data/real-10000-v03/candles.csv --source exchange --out reports/research-v03
python lab.py paper --strategy cash --out reports/bounded-check --poll 5 --max-polls 3
python lab.py status --out reports/bounded-check
```

下载按页提交到 `history.sqlite`，失败后重跑同一命令可续传。
每个目录固定一个来源和标的；想取新的截止时点，请使用新目录。
`quality.json` 记录请求数、实际根数、时间范围、缺口、CSV 校验值和错误；
不足请求数、存在缺口或下载失败均返回非零退出码。
扩展历史可能包含先前查看过的数据，不能自动当作全新的独立样本外证据。

持续观察使用操作系统进程锁防重复运行，异常退出后锁自动释放。
报告中的覆盖率是**观察覆盖估计**：只累计相邻有效采样之间、
不超过 `max(30秒, 3×轮询间隔)` 的时间；错误、长间隔和重启不补计。
它不证明两次采样之间行情始终可用。状态查询以锁和当前心跳年龄判断进程状态，
`data_error` 表示进程在运行但行情失败。停止请求要等正在执行的网络请求结束。
持仓按观测到的净清算权益更新回撤峰值；历史回测仍是平仓回撤。

行情使用 [OKX 官方 REST 域名](https://www.okx.com/docs-v5/en/#overview-production-trading-services)
`https://openapi.okx.com`，保持 HTTPS 证书校验。2026-12-02 本机请求遇到
`CERTIFICATE_VERIFY_FAILED: self-signed certificate`，因此本轮 10,000 根下载尚未成功，
3 次真实联网观察均记为错误，不能据此声称已完成有效的全天模拟。

## v0.1 baseline and earlier methodology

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

## v0.2.0 research and paper lab

Run from the project directory with Python 3.10+; no additional dependencies.

```sh
python -m unittest discover -s tests -v
python lab.py check
python lab.py fetch --rows 10000 --out data/public
python lab.py compare --input data/public/candles.csv --source exchange
python lab.py paper --strategy trend --out reports/trend --once
python lab.py paper --strategy trend --out reports/trend
```

For an offline pipeline check, use `python quantpulse.py demo`, then
`python lab.py compare --input data/synthetic.csv --source synthetic`.
Results from synthetic data only test software behavior. Select a strategy on
the development partition before inspecting the holdout. The lab compares cash,
the original momentum signal, a 20-minute breakout and a mean-reversion rule.
Each uses identical exits (1% stop, 2% target, 60-minute timeout) and costs.
These are fixed research candidates, not validated profitable settings.

Historical cost assumptions are 5 bps fee per side, 2 bps adverse slippage per
side and 4 bps full spread; the stress case triples slippage. Funding defaults
to an explicitly unverified zero scenario: set `--funding-per-hour` to a signed
hourly rate for scenario testing. Observed exchange funding integration remains
pending. OHLC exits use stop-first ambiguity handling, worse opening price for
stop gaps, and forced liquidation at the end of a partition. Drawdown in the
comparison is closed-trade drawdown. It omits intrabar equity excursions.

`check` writes contract metadata, minimum order notional and availability to
`reports/lab/health.json`. It returns exit code 2 on unavailable access. An API
access failure does not establish whether the instrument exists. Freqtrade's
specific NVDA contract compatibility remains unverified. This release uses the
existing standard-library simulator while that integration is pending.

Paper mode uses actual bid/ask quotes, one position, 50 virtual USDT, at most
25 USDT notional and 10 entries per UTC day. A realized daily loss of 1 USDT
pauses entries. The simulation also latches an entry pause at 10% observed
marked-equity drawdown; existing positions continue to follow their exit rules.
These are simulation settings. Quotes older than 30 seconds cannot execute.
Data gaps suspend entries. New experiments require a new output directory.
State and observed quotes/candles persist transactionally in `paper.sqlite`.
SQLite serializes updates; a second process can fail with a lock timeout.
Use one process per experiment. Interrupted polls leave the last committed
state intact. No missed trade is reconstructed after an offline period.

Open `reports/trend/latest.html` for the Chinese report; UTC daily JSON and MD
files are beside it. Transfer the report file to your phone to view it. A live
phone connection or message push is not included. Successful poll counts and
last quote age are shown; they are not claims of uninterrupted coverage.
Reports regenerate while the process runs, including on zero-trade days and
API errors. Reports cannot be generated while the machine is asleep/offline.
Keep the computer awake during the intended observation session.

On 2026-12-02 an initial OKX request returned HTTP 403. Later requests
succeeded: contract state was live, 1,000 confirmed minute bars downloaded,
and a real-quote paper poll persisted successfully. Minimum order notional at
the checked ask was about 1.5343 USDT. These are point-in-time observations.
The first short holdout was negative for all three active candidates; cash was
selected on the development segment. See DEVELOPMENT.md for measured results.
Implementation follows the project plan. Pending work: Freqtrade runtime
compatibility, exchange funding and quantity precision in paper fills,
continuous uptime measurement, validated real-data results, and exchange demo
order reconciliation. Real trading remains subject to a separate user decision.
