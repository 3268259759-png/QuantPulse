# QuantPulse development record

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
