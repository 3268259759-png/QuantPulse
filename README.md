# QuantPulse v0.3.7 — local research and paper observation

## v0.3.7 模拟账本每日资金费核算

`python manage.py funding-audit` 核算上一个已结束的 UTC 日。指定日期可用 `python manage.py funding-audit --day 2026-12-09`。结果保存在模拟账本目录的 `funding-audit/YYYY-MM-DD/index.html` 和 `reconciliation.json`。运行日报会链接前一个 UTC 日已生成的报告。

程序读取该账户的平仓流水和未平仓头寸，按公开已结算费率与结算分钟标记价开盘价重建费用，逐笔列出基础资产数量、费用以及全日与小时模型的差额。结算时刻满足“入场时间 < 结算时间 ≤ 离场时间”的多头持仓计费；UTC 零点结算归新的一天。正数为支付，负数为收取。合约取整的持仓使用保存的基础资产数量，旧持仓用入场名义金额除以入场价。

这份报告只读模拟账本。余额和原有风控继续使用小时模型，交易所私人账户账单尚未核对。采样次数单列，便于识别停机日。缺少公开费率或确认标记价时可重跑同一命令续采，报告显示资料不完整。

## v0.3.6 Freqtrade 分钟线核验

在空仓模拟的运行验收报告中，可以看到 Freqtrade 策略最近读取的 `NVDA/USDT:USDT` 已收盘分钟线及其距收盘的秒数。当前容器须在运行中，记录须来自本次启动、收盘后被策略读取、价格和成交量为正，且在报告生成时距收盘不超过 120 秒，报告才显示“有效”。零成交量单列，避免把引擎填充的空分钟当作成交证据。

策略每次分析新分钟线时更新 `reports/freqtrade/quantpulse-candle.json`。这一项检验分钟线是否更新。主模拟器的报价覆盖率仍从自己的逐次采样记录计算。[Freqtrade 对策略数据和收盘分钟线的说明](https://www.freqtrade.io/en/stable/strategy-customization/#dataframe)

## v0.3.5 Windows 登录后恢复空仓模拟

在项目目录的 PowerShell 中运行 `./startup-paper.ps1 -Action Install`，即可为当前 Windows 用户添加登录启动项。它使用原有模拟账本。首次建立模拟账户仍用 `python manage.py start`。可用 `./startup-paper.ps1 -Action Status` 查看安装情况，用 `./startup-paper.ps1 -Action Remove` 移除启动项。

双击 `stop-paper.cmd` 后，即使重新登录也会保持暂停，直到手动运行 `start-paper.cmd`。电脑关机、休眠和登录前的时段仍会出现行情缺口。验收报告分别列出有效观察、相邻采样之间行情不可用、以及缺少相邻采样记录的时长。新版本在每次进程启动后的首条记录标注边界。

## v0.3.4 三天样本外回放

`python followup.py` 检验上次 10,000 根分钟线之后紧接的三天（UTC 2026-12-02 10:13 至 12-05 10:12，含首尾）。窗口由已提交的 `evidence/research-v031-summary.json` 固定。四套方案沿用原策略、参数和合约规格，分别从 50 虚拟 USDT 开始回放，同时计算三倍滑点场景。

程序只读本机空仓模拟库中的已确认分钟线，并向交易所补采窗口内缺少的分钟。中断后重复同一命令即可续采。收齐 4,320 根连续分钟线、已结算费率和对应分钟的标记价后生成盈亏。部分数据、缺口数量和最近失败原因可在 `reports/followup-v034/followup.md` 查看，机器可读结果在同目录的 `followup.json`。历史补采只供研究，全天运行验收仍使用模拟进程实际记录的有效采样。

## v0.3.3 有限安全重试

标准库 `lab.py` 的公开请求现在最多尝试3次，重试窗口20秒，单次阻塞操作的超时
不超过10秒，默认等待0.5秒、1秒。网络异常和部分暂时HTTP错误可以重试；
403、无效JSON/业务响应和超大响应立即失败。HTTP限流或服务错误的
`Retry-After` 会被遵守，过长等待保留在当前进程的后续请求冷却中。
这是请求重试预算，不是操作系统级硬实时超时，慢速响应读取仍可能延长总耗时。

每次尝试仍校验证书，只访问固定的官方公开接口域名；拒绝HTTP重定向，
不自动改用备用域名或放宽TLS验证。持续返回无效证书时，仍拒绝数据。
策略、虚拟余额和成本设置均不因此改变。Freqtrade使用自身客户端，未改动它的请求行为。

每次采样记录逻辑请求数、连接尝试、重试恢复、最终失败和失败尝试分类。
日报显示本次进程统计；持续观察报告按窗口汇总已记录的新版本采样。
重试中出现的TLS/网络错误即使最终恢复也会保留，不与失败采样计数直接相加。
旧记录不补造请求统计。报告渲染出现非预期异常也会隔离，不中断已提交的模拟状态。

8次真实报价联通检查全部取得新鲜数据，这批请求没有发生重试；
重试恢复、持续证书失败、限流冷却、预算耗尽和状态落盘由故障测试验证。
短时检查不能证明长期覆盖率已改善。仍需继续累计真实运行记录。
实现使用 [Python标准HTTPS请求机制](https://docs.python.org/3/library/urllib.request.html)
和 [OKX官方公开接口](https://www.okx.com/docs-v5/en/#overview-production-trading-services)。

## v0.3.2 持续观察验收

`python manage.py start` 现在会每约一分钟自动更新中文验收报告（接口等待会延迟刷新），入口在原来的
`reports/forward-cash-v03/latest.html` 日报中，也可直接打开
`reports/forward-cash-v03/audit/latest.html`。
已有运行进程需正常停止后重新启动，账本和此前失败记录保留。
按需生成报告或调整工程验收条件：

```sh
python manage.py audit
python manage.py audit --hours 24 --min-coverage 95
```

报告只读本地SQLite与日志，列出有效采样、观察覆盖率、最长中断时段及错误分类。
新决策记录显式保存采样是否有效和轮询间隔；旧记录按报价、动作和错误推断，
只累计不超过30秒的相邻有效间隔。错误、长间隔和过期报价不计入覆盖；
时钟回退的重叠区间合并去重并标记异常。

默认工程检查为完整24小时窗口、至少95%观察覆盖、进程与采样心跳有效、
最新报价和采样有效、记录时钟顺序正常。95%是可配置工程阈值，不是已验证的投资标准。
不足24小时时仅展示已运行时段的覆盖率，并保持时长检查未通过。
报告达标不会改变策略或授权实盘。Freqtrade进程、心跳和交易数单独显示，
新版报告同时核验策略实际读取的分钟线，心跳不计入行情覆盖。

普通 `lab.py paper` 仍只更新自身日报；加 `--audit` 才每分钟汇总验收报告。
汇总失败会记录错误并继续采样。日报现在明确显示行情过期/异常，
区分尝试次数、可用采样与有效报价次数。报告是带生成时间的本地文件，未提供远程推送。

## v0.3.1 合约精度与结算资金费

```sh
python lab.py check --out reports/contract
python lab.py fetch --rows 10000 --out data/real-10000-v03
python lab.py funding --input data/real-10000-v03/candles.csv --with-mark-candles --out data/real-10000-v03-funding
python lab.py compare --input data/real-10000-v03/candles.csv --source exchange --funding-ledger data/real-10000-v03-funding/funding-ledger.json --contract-spec reports/contract/instrument.json --out reports/research-v031-contract-settled
python lab.py paper --strategy cash --contract-spec reports/contract/instrument.json --out reports/cash-contract-v031 --once
```

`check` 同时保存原始合约规格 `instrument.json`。选择合约规格后，
回测和前向模拟均按数量步长向下取整，并执行最小数量、最大市价数量和价格精度约束。
仅支持基础资产计价、乘数为1的线性USDT合约；不支持的合约拒绝运行。
同一前向实验的规格不能变更，重启需提供同一份规格。
不传 `--contract-spec` 会沿用旧版的可分割数量估算，报告明确标识数量模型。
冻结的当前规格不能证明历史规格一直相同。

资金费下载保留交易所的 `realizedRate`（实际结算费率），不以预测费率替代。
`--with-mark-candles` 取得结算分钟的已确认标记价K线开盘价，生成完整后才能用于回测的
`funding-ledger.json`。任一费率或标记价缺失均保留错误，不默认为零；中断后可续传。
计费为基础资产数量×输入标记价×实际费率，正费率记支出、负费率记收入。
研究中约定 `entry_ts < settlement_ts <= exit_ts`；真实评估时刻可能跨过名义时刻，
分钟开盘价也不等于实际结算瞬间标记价，因此这是资金费重建，不是账户账单对账。
详见 [OKX资金费规则](https://www.okx.com/help/perps-funding-fee-mechanism) 和
[历史费率接口](https://www.okx.com/docs-v5/en/#public-data-rest-api-get-funding-rate-history)。
回测逐笔重建与 `--funding-per-hour` 小时费率假设互斥；前向模拟仍使用小时假设，尚未接入逐笔真实结算。

本机已成功取得真实行情，但仍有间歇连接错误。已下载10,000根连续真实分钟线并重建21次名义结算。
三套活动策略在留出段扣费后仍亏损，开发段选择空仓。
正式记录见 `evidence/research-v031-summary.json`；本机中文报告为
`reports/research-v031-contract-settled/comparison.html`。
这是扩展历史研究，可能包含此前查看过的数据，不能自动当作新的独立样本外验证。

### 可选 Freqtrade 空仓观察适配器

本机已用官方 Freqtrade 2026.11 镜像实测加载 `QuantPulseCash`，配置校验通过，
100根测试行情均不开仓，真实交易模式被拒绝。镜像按摘要固定在
`docker-compose.freqtrade.yml`，标准库程序不依赖这个镜像。
本机完整引擎也已实际进入 `RUNNING` 并连续输出心跳；模拟数据库为0笔交易、0笔订单。
这只是空仓模拟启动验收，尚未证明全天稳定性；证据见 `evidence/freqtrade-v031-runtime.json`。

```sh
docker compose -f docker-compose.freqtrade.yml pull
python freqtrade_check.py
python freqtrade_check.py --market
```

第一条为无网络容器内的真实依赖验证；第二条额外检查公开市场能否识别
`NVDA/USDT:USDT`，结果和日志保存在 `reports/freqtrade-check/`。
该市场检查不加载全交易所杠杆档位，也不证明完整交易循环已经启动。
完整引擎首次启动仍需加载杠杆档位和行情，可能耗时数分钟。
只有市场检查通过后，再按需执行：

```sh
docker compose -f docker-compose.freqtrade.yml up -d
docker compose -f docker-compose.freqtrade.yml logs --tail 30
docker compose -f docker-compose.freqtrade.yml stop
```

此适配器只观察空仓，不是三套活动策略的盈利验证，也不替代原有本地日报。
不需要交易密钥，不启用RPC/Telegram，不发布端口。运行状态和交易记录与标准库模拟器分开保存。
官方参考：[Docker运行方式](https://www.freqtrade.io/en/stable/docker_quickstart/)、
[OKX交易所说明](https://www.freqtrade.io/en/stable/exchanges/#okx)。

## v0.3 本机持续观察版

双击 `start-paper.cmd` 在后台启动**空仓观察**（50 USDT 虚拟本金），
双击 `status-paper.cmd` 查运行状态，`stop-paper.cmd` 请求停止。
也可在项目目录执行 `python manage.py start / status / stop`（每次选一个子命令）。
报告保存在 `reports/forward-cash-v03/latest.html`，流水为同目录的 `paper.sqlite`。
关闭终端后模拟器继续运行。启用上方登录启动项可在重新登录时续跑，未启用时可双击启动脚本。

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
`https://openapi.okx.com`，保持 HTTPS 证书校验。v0.3初次验收时本机请求遇到
`CERTIFICATE_VERIFY_FAILED: self-signed certificate`，当时10,000根下载未成功，
3次联网观察均记为错误。后续恢复情况见上方v0.3.1记录；仍未验证整天有效采样。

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
