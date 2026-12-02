# QuantPulse v0.2.0 development result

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
