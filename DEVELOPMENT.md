# QuantPulse development record

## v0.3.7 paper funding reconciliation — 2026-12-10

- Added an on-demand, read-only daily reconciliation of closed and open paper positions against public realized rates and confirmed minute mark opens. The daily HTML and JSON reports show signed costs, the time-apportioned hourly scenario, and the difference. Partial public data produces an incomplete report. The simulation balance still uses its configured hourly rate.
- The December 7 and December 9 UTC paper ledgers held zero exposure at all six reported settlements. December 7 contained 925 recorded polls, December 9 contained none. Both dates reconstructed zero cost from the saved account. The latter day does not establish market availability.
- Offline cross-checks used two archived strategy backtest days with nonzero funding of opposite signs. Ten simulated trades on each day reproduced the archived funding totals to within 1e-15 USDT. [Daily results and cross-checks](evidence/paper-funding-v037.json)

## v0.3.6 Freqtrade candle freshness — 2026-12-10

- Restored the existing dry-run container after finding its engine offline and an earlier exit during market loading. The cash strategy records the latest completed one-minute bar it analyzed, including the observation time, pair, close and volume. It skips writing during backtests.
- The host audit checks both the close time and the observation against the current container session. It displays missing, invalid, prior-session, unconfirmed, stale and zero-volume records separately. Current status requires positive volume and a close no more than 120 seconds old. This metric measures the latest analyzed bar.
- All 67 standard-library tests passed locally. Offline verification in the pinned Freqtrade 2026.11 image exercised the strategy callback, rejected live mode, and confirmed zero signals across 100 fixture candles.
- The [live dry-run observations](evidence/freqtrade-v036-candles.json) captured two successive minute closes in one container session with zero orders and trades. At the second check the main observer had 50 virtual USDT and 0.2854% rolling 24-hour quote coverage.

## v0.3.5 Windows sign-in recovery — 2026-12-10

- Before recovery the observer lock was free, the last heartbeat was about 45 hours old, and the preceding 24 hours contained zero recorded attempts. Windows had since restarted. The cause of the original interruption was undetermined.
- Added a current-user Startup shortcut targeting the existing cash account. Sign-in honors the persistent manual stop request. A missing ledger is skipped and an empty account cannot be initialized by automatic resume.
- On the deployment PC, invoking the installed shortcut resumed the existing ledger. Invoking it again retained the same observer PID. After a cooperative stop the shortcut preserved the pause. Explicit start resumed sampling with 50 virtual USDT and zero trades. These checks exercised the installed shortcut directly during the current Windows session.
- The audit now partitions evaluated time into valid observation, closely spaced attempts with unusable data, and time lacking closely spaced attempts. It excludes marked restart boundaries even for a short interruption. Old records have no explicit restart marker.
- 65 local tests passed. The [deployment snapshot](evidence/logon-v035-recovery.json) contains the before/after measurements, including five usable samples and five failed TLS polls after recovery. The 24-hour engineering threshold remained unmet.

## v0.3.4 fixed-window follow-up research — 2026-12-06

- Fixed the evaluation period to the next 4,320 minutes after the archived v0.3.1 sample. All four candidates use the reference settings and contract specification, with baseline and triple-slippage runs and the existing settled-funding reconstruction.
- The runner reads confirmed candles from a matching local paper archive in a read-only transaction. It fills only missing minutes from verified public history and checkpoints completed pages. A partial candle or funding dataset produces an incomplete report. The paper account runs independently.
- The first local run recovered 1,602 distinct minutes from the observer. The public history request failed TLS verification with 2,718 minutes outstanding. No follow-up P&L was available at that checkpoint.
- When fresh verified quotes returned, the runner filled all 2,718 remaining minutes and reconstructed nine funding settlements. A second, offline evaluation reproduced every strategy metric from the archived inputs. See [the completed result](evidence/followup-v034-result.json).

| Candidate | Base net (virtual USDT) | Triple-slippage net (virtual USDT) | Base trades |
|---|---:|---:|---:|
| Cash | 0.000000 | 0.000000 | 0 |
| Momentum | -2.143726 | -2.839852 | 39 |
| Trend breakout | -2.840117 | -3.418056 | 34 |
| Mean reversion | -2.620737 | -2.935362 | 31 |

- Local validation passed 61 tests, including disjoint gap recovery, repeat runs, mismatched sources and overlapping windows, unconfirmed bars and incomplete funding.

## v0.3.3 bounded public-request recovery — 2026-12-02

- Added a standard-library public GET client fixed to the official API origin, with default verified HTTPS and no HTTP redirects. No mirror failover, custom CA, verification bypass or global network setting changes.
- Up to three attempts use a 20-second retry window and at most 10 seconds per socket blocking operation, with 0.5/1-second default delays. Transient network/TLS and selected HTTP failures can retry; permanent forbidden responses, invalid envelopes and oversized bodies fail. Socket-operation timeouts do not provide an OS-level hard wall-clock deadline for streaming responses.
- Retry-After delays are honored. Origin cooldowns persist across logical requests within the same process, so a long rate-limit delay is not ignored by the next poll.
- Persisted per-poll request/attempt/recovery/failure counters separately from poll outcome. Reports retain failed attempts even when recovery yields usable data. Historical records without request metrics remain explicitly uncounted in those metrics.
- Report-generation exceptions are isolated from the committed paper state; malformed persisted source structures fail acceptance rather than being interpreted as healthy data.
- 56 local tests passed, covering bounded TLS retries with no accepted unverified response, fixed-origin GETs, redirect rejection, HTTP 403 fail-fast, Retry-After cooldown, budget exhaustion, envelope/size rejection, statistics isolation, and persistence of failed attempts on recovered polls.
- Short real-market smoke: eight requests returned eight fresh quotes, each on its first attempt. This exercises real trusted connectivity but does not establish retry effectiveness or longer-term coverage improvement. Evidence includes the smoke and subsequent live process metrics in `evidence/transport-v033-smoke.json`.
- Production restart acceptance retained 50 fictional USDT and earlier poll errors/observations. Fourteen logical requests and fourteen attempts across seven polls were observed in both persisted state and the rolling audit; no retries were needed in that short production snapshot. Engineering acceptance remained false.

## v0.3.2 observation acceptance — 2026-12-02

- Added a read-only SQLite audit of the requested rolling window, clipping predecessor intervals at the boundary, excluding errors/stale quotes/long gaps, and merging overlaps caused by clock rollback. Legacy decisions use conservative inference and a 30-second adjacency cap; new decisions explicitly persist usability and poll interval.
- Added window duration, estimated coverage, ten longest outages, categorized failures, process-lock/heartbeat and quote checks. Defaults are a 24-hour window and 95% minimum estimated coverage, configurable engineering scenarios only. Passing never authorizes trading or changes strategy.
- Added a combined Chinese JSON/Markdown/HTML report, updated once per minute when launched by `manage.py start`; the daily report links to it. Audit failures do not abort state commits or paper observation. Ledger/database reads are read-only.
- Freqtrade's container state, UTC heartbeat age and dry-run trade/order counts are inspected separately. Its market-data freshness remains unmeasured; process heartbeats do not contribute to quote coverage or local-simulator acceptance.
- Daily reports and status now expose quote freshness, consecutive unusable polls and error category. Usable sample counts are distinguished from quote-only success counts.
- Validation: 45 local tests passed, including no false pass on short/stopped/stale sessions, interval clipping and clock reversal, read-only source preservation, heartbeat/data distinction and isolation of report-write failures from the paper ledger.
- Real-record check at 19:46 Beijing time: approximately 5.42 hours elapsed, 2.75 hours estimated observed, 50.73% coverage, 881 usable samples out of 1,773 attempts, longest outage approximately 2,419 seconds. Failures were 891 TLS verification errors and one timeout. Engineering acceptance correctly remained false. These are timestamped snapshots, not full-day results or strategy performance claims.
- The running local observer is restarted with the audit option, preserving 50 fictional USDT and all earlier observations/errors. Freqtrade remains a separate cash observation process. No global network, power or security settings are changed.
- Live refresh acceptance observed two automatically generated reports 64.698 seconds apart; daily-report navigation and HTML outage tables were present. The virtual balance remained 50 USDT and earlier error counts were retained. Evidence: `evidence/observation-v032-snapshot.json`.

## v0.3.1 settlement reconstruction and contract sizing — 2026-12-02

Continued from local commit `a1d2a73`. Trusted HTTPS requests succeeded during this run, with intermittent network/certificate errors still observed; certificate verification and system network settings were not weakened.

- Downloaded **10,000 confirmed real minute candles**, zero missing minutes, from 2026-11-25 11:33 to 2026-12-02 10:12 UTC. CSV SHA-256: `2219393cafe4656c8acce2feb253e63251517199a484214cce1cc606aa7c25e6`.
- Archived **21 actual settled funding rates** from OKX `realizedRate`, then fetched the corresponding confirmed 1-minute mark-price candle opens. Missing or unknown rates/marks fail explicitly and can resume from checkpoints.
- Historical funding now supports discrete settlement reconstruction rather than only a constant hourly assumption. Positive rates debit long positions and negative rates credit them. Boundary convention: entry strictly before settlement; exit at settlement included. Actual assessment may occur later than nominal timestamps, and minute mark opens approximate the settlement mark; this is not private-account bill reconciliation.
- Both backtest and paper can enforce a frozen public instrument snapshot: contract-size conversion, quantity-step rounding down, minimum quantity, maximum market size, and adverse price-tick rounding. Unsupported inverse/multiplier contracts fail. Backtest sizing uses a present snapshot, not a verified history of changing instrument rules.
- Public contract check succeeded. At that check `ctVal=1`, `minSz=0.01`, `lotSz=0.01`, `tickSz=0.01`; minimum notional was approximately 1.5301 USDT. A real-quote cash poll with this snapshot persisted successfully and closed cleanly.
- **34 local tests passed**, including signed settlement charges, no double counting, coverage/source guards, mark-data resumption, unknown-rate handling and rounded backtest/paper fills. GitHub Actions records CI acceptance separately.
- Added Chinese research Markdown/HTML output and a compact committed evidence summary at `evidence/research-v031-summary.json`.

Measured comparison, with 50 fictional USDT per partition, 5 bps fee/side, 2 bps slippage/side, 4 bps full spread, current instrument sizing and reconstructed settlement costs:

| Strategy | Development net USDT | Holdout net USDT | Triple-slippage holdout | Holdout trades |
|---|---:|---:|---:|---:|
| cash | 0.000000 | 0.000000 | 0.000000 | 0 |
| momentum | -2.378740 | -0.955529 | -1.365269 | 30 |
| trend | -2.612166 | -0.625224 | -1.072247 | 26 |
| reversion | -2.238494 | -0.362180 | -1.170069 | 26 |

Cash still wins the development segment; no automatic strategy switch. This expanded history can overlap previously inspected data and does not establish a new independent holdout or profitability. Forward paper remains a separate observation experiment, with earlier connection failures retained in the coverage denominator. A full day of valid observations has not yet been verified. Forward funding still uses the explicit hourly scenario; the new settlement ledger currently applies to historical research.

Optional Freqtrade adapter: the pinned official image actually ran Freqtrade 2026.11 / CCXT 4.5.94. Offline strategy loading and schema validation passed; 100 changing test candles produced no entries, and live-mode startup was rejected. A public-market probe through Freqtrade validated `NVDA/USDT:USDT` as an active linear USDT swap, with contract size 1 and amount/price precision 0.01. This targeted probe intentionally excludes leverage-tier loading and the trading loop; see `evidence/freqtrade-v031-verification.json`.

Separate full-engine acceptance succeeded: after leverage-tier initialization and wallet sync, the cash adapter entered `RUNNING` at 10:32:39 UTC and emitted successive running heartbeats at 10:32:49 and 10:33:51 UTC. The local dry-run SQLite database contained zero trades and zero orders. The virtual wallet is configured at 50 USDT, with no API keys or public service ports. `evidence/freqtrade-v031-runtime.json` records this short runtime acceptance. The Docker cash observer and standard-library cash observer remain separate, active local experiments. The standard observer had 615 usable observations and approximately 6,930 seconds of estimated observation coverage at the recorded check, while retaining earlier errors; this is not full-day uptime.

Delivery uses the `codex/v03-continuous-paper` development branch; check its GitHub Actions runs for current CI results. Older delivery blockers below describe earlier checkpoints. Windows Computer Use was stopped when it could not reliably identify the browser URL; no further UI input was attempted.

## v0.3.0 local observation development — 2026-12-02

Continued from main `3bf055b66375cb2ad0294322a0b93625be2a4374` on Windows / Python 3.11.9.

- Fixed a reproduced Windows failure in the original 14-test suite: SQLite context exit committed but did not close the handle. Connections now close on success and exceptions.
- Added process-lifetime OS locking, bounded paper runs, cooperative stop, dynamic heartbeat status, and a hidden background launcher with Windows start/status/stop shortcuts. No boot service or power-policy changes.
- Added conservative observation coverage: adjacent usable polls within max(30 seconds, 3 poll intervals), split at UTC midnight. Failed polls, long gaps and clean restarts do not add coverage. It is an estimate, not measured continuous API availability.
- Added SQLite download checkpoints, resumption, source/instrument guards, CSV hashes, partial-dataset/error metadata and nonzero exit codes for incomplete downloads.
- Corrected the forward risk pause to retain open-position net-equity peaks. Historical backtest drawdown still measures closed trades.
- Updated the public REST base to the domain currently documented by OKX: https://www.okx.com/docs-v5/en/#overview-production-trading-services . TLS verification remains enabled.
- Local validation: all 22 tests pass, including process exclusion/crash release, heartbeat/status, recovery without ledger reset, checkpoint resumption, stuck pagination and marked-equity drawdown. CI now includes Ubuntu and Windows; CI results are separate from local results.
- Manual process acceptance: start, duplicate start (same PID), stop, confirmed stopped, restart (new PID); persisted 50 virtual USDT, zero trades.
- Delivery: committed locally. GitHub connector writes returned 403 and local Git has no credentials. An authenticated browser created the development branch, but upload is blocked by the extension's file-URL access permission; the changed files have not been published and new CI has not run.

**Real-data blocker:** both the previous and documented REST hosts return `CERTIFICATE_VERIFY_FAILED: self-signed certificate` on this PC. The 10,000-bar request exported zero bars and `complete=false`; a bounded three-poll network smoke run recorded three errors and zero usable observations. This does not refresh or reproduce the v0.2 real-market comparison. No expanded-data performance result or full-day stability claim is available.

The default background experiment remains **cash**; it can retry failed public requests, but successful forward observation requires working trusted HTTPS access first. Report: `reports/forward-cash-v03/latest.html`; inspect with `python manage.py status`, stop with `python manage.py stop`.

Pending: trusted local market connectivity, 10,000+ bar research, sustained valid observations, actual exchange funding accounting, contract-quantity enforcement, Freqtrade compatibility and exchange-demo reconciliation. Real orders remain unavailable.

## v0.2.0 development result

Implemented public contract diagnosis, paginated OHLCV download, quality checks, three fixed strategy candidates plus cash, chronological holdout, slippage stress, SQLite paper state and decision log, Chinese daily JSON/Markdown/HTML reports.

14 unit tests passed. The existing v0.1.0 remains available.

Real-data smoke test: 1000 minutes, 0 gaps. Contract state live; minimum order approximately 1.5343 USDT at the checked ask.

| Strategy | Development net USDT | Holdout net USDT | Holdout trades |
|---|---:|---:|---:|
| cash | 0.000000 | 0.000000 | 0 |
| momentum | -1.006077 | -0.390793 | 4 |
| trend | -0.988879 | -0.250134 | 2 |
| reversion | -0.498062 | -0.502365 | 4 |

Selection used only the first 70% of the data. Cash won that segment. The last 30% starts a fresh virtual account and warmup period. These are a short real-data pipeline check, not evidence of strategy profitability. Fees, historical spread, slippage and funding are scenario assumptions; funding defaults to zero. The comparison includes end-of-period liquidation.

The planned Freqtrade adapter is pending verification. This version continues the existing local simulator. No continuously hosted process or user-PC installation is included. Live quote acquisition was exercised once and error/restart recovery is covered by tests. Continuous observation and exchange demo execution remain next steps.

The 10% pause is a configurable-code simulation default adopted from the plan. Public commits should use noreply identities.
