# cloud-cost-sentinel

[![CI](https://github.com/tenalisriharsha/cloud-cost-sentinel/actions/workflows/ci.yml/badge.svg)](https://github.com/tenalisriharsha/cloud-cost-sentinel/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A FinOps sentinel for AWS spend. It ingests AWS Cost and Usage Report (CUR)
data, detects spending anomalies with statistical methods, forecasts next
month's spend with Prophet, and sends budget-drift alerts to Slack — with a
dashboard to tie it all together.

## Preview

The Streamlit dashboard running against the sample CUR fixtures. These
images are captured from the running app and a real `ccs` run by
`scripts/capture_dashboard_screenshots.py` and
`scripts/render_cli_screenshot.py`:

![Dashboard overview — metrics, daily spend trend, forecast vs. budget, and alerts](docs/screenshots/01-overview.png)

<details>
<summary>More views</summary>

**Daily spend & anomalies** — total daily spend with the detected outlier marked:

![Daily spend trend with an anomaly marked](docs/screenshots/02-metrics-and-trend.png)

**Anomaly detail** — the rolling-IQR detector's output for the flagged day:

![Anomaly detail table](docs/screenshots/03-anomaly-detail.png)

**Forecast vs. budget** — Prophet's daily forecast against the configured monthly budget, spread evenly over the forecast's days:

![Forecast vs budget chart](docs/screenshots/04-forecast-vs-budget.png)

**Alerts** — formatted anomaly and budget-drift alerts, expandable:

![Alerts section with one alert expanded](docs/screenshots/05-alerts.png)

**CLI** — the same pipeline, end to end, from the terminal:

![ccs running the full pipeline: ingest, detect, forecast, alert](docs/screenshots/06-cli-pipeline.png)

</details>

## Features

- **Ingestion** — load AWS CUR-format billing data from a local CSV or an S3
  bucket (works against real AWS S3 or a LocalStack endpoint).
- **Anomaly detection** — flag unusual daily/service spend with two
  statistical methods: a whole-series z-score and a rolling-window IQR
  detector, so their output can be compared.
- **Forecasting** — project daily spend forward with Prophet, and compare
  the forecast total against the configured monthly budget.
- **Alerting** — format anomaly and budget-drift alerts and post them to
  Slack, with a throttle that dedupes repeat alerts within a TTL window;
  set `CCS_ALERT_THROTTLE_PATH` to persist that state to disk so scheduled
  `ccs` runs dedupe across invocations, not just within one process.
- **CLI** — a single `ccs` command chains ingestion, anomaly detection,
  forecasting, and alerting into one end-to-end run.
- **Dashboard** — a Streamlit app visualizing daily spend trends with
  anomalies marked, and a forecast-vs-budget chart, built on the exact same
  functions as the CLI and test suite.

## Getting started

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

`pip install -e ".[dev]"` also pulls in `boto3` + `moto` (via the `aws`
extra), `prophet` (via the `forecast` extra), `slack-sdk` (via the `alerts`
extra), and `streamlit` + `plotly` (via the `dashboard` extra), so the S3
ingestion path, the forecasting path, the Slack alerting path, and the
dashboard are all testable without a real AWS account, LocalStack, a real
Slack workspace, or a browser.

## Running it

```bash
ccs                       # runs the full pipeline against the sample CUR fixtures
streamlit run src/cloud_cost_sentinel/dashboard/app.py   # interactive dashboard
```

`ccs` prints a text report: anomalies found, the forecast vs. budget, and how
many alerts were sent, skipped, or failed (no Slack webhook is configured by
default, so alerts are formatted but not actually posted — set
`CCS_SLACK_WEBHOOK_URL` to send for real). Pass `--anomaly-data` /
`--forecast-data` to point either step at a different CUR CSV; see
`ccs --help`. The default fixture paths are relative, so run `ccs` from the
repository root. A missing or malformed CUR file, forecast data with fewer
than 14 days of history, or running `ccs` without the `forecast` extra
installed, prints `ccs: error: ...` and exits 1.

**Exit codes and alerting.** An alert that's skipped because no webhook is
configured, or because an `AlertThrottle` already saw it this run, is not a
failure — both are expected, intentional states — so it doesn't affect the
exit code. An alert that `ccs` *tried* to send (a webhook is configured and
the alert wasn't throttled) but that the webhook rejected or couldn't reach
is a delivery failure: it's logged as a warning, counted separately from
the skipped alerts in the report, and makes `ccs` print an error to stderr
and exit 1 — otherwise a cron job could have every alert fail to send and
still report success. See `run_pipeline`'s `PipelineResult.alerts_failed`
below for the programmatic form.

## Usage

```python
from cloud_cost_sentinel.ingestion.cur_loader import load_cost_dataframe
from cloud_cost_sentinel.analysis.anomaly import (
    detect_anomalies_zscore,
    detect_anomalies_rolling_iqr,
)

df = load_cost_dataframe("data/sample/sample_cur.csv")

# Flags a day where a service's cost is an outlier vs. its own history.
zscore_anomalies = detect_anomalies_zscore(df, threshold=2.5)

# Flags a day where cost breaks out of the preceding window's IQR range.
rolling_anomalies = detect_anomalies_rolling_iqr(df, window=5)
```

Or load the same CUR format from S3 / LocalStack:

```python
from cloud_cost_sentinel.ingestion.s3_loader import load_cost_dataframe_from_s3

df = load_cost_dataframe_from_s3(
    bucket="my-cur-bucket",
    key="reports/cur.csv",
    endpoint_url="http://localhost:4566",  # omit for real AWS S3
)
```

### A note on the two anomaly detectors

The z-score detector compares each day against that service's *entire*
history. On a small sample with a single large outlier, that outlier
inflates its own standard deviation enough to cap its z-score near (but
under) the classic threshold of 3.0 — a known "masking" limitation of
z-score outlier detection on small samples. The rolling-IQR detector
compares each day only against the *preceding* window, so it isn't affected
by masking and reliably catches the same spike. Both are kept so their
output can be compared; see `tests/test_anomaly.py` for a worked example
against the sample CUR fixture's deliberate EC2 spike.

### Forecasting and budget drift

```python
from cloud_cost_sentinel.forecasting.prophet_forecast import (
    calculate_budget_drift,
    forecast_daily_costs,
)

from cloud_cost_sentinel.ingestion.cur_loader import load_cost_dataframe

# Needs at least 14 days of history, so use the 45-day forecast fixture.
forecast_df = load_cost_dataframe("data/sample/sample_cur_forecast.csv")

# One ForecastPoint per day, summed across every service, `periods` days
# beyond the input history's last day (defaults to Settings.forecast_horizon_days).
forecast = forecast_daily_costs(forecast_df, periods=30)

# Compares the forecast's total against Settings.monthly_budget_usd,
# prorated to the forecast's horizon (see below).
drift = calculate_budget_drift(forecast)
print(drift.over_budget, drift.drift_usd, drift.drift_pct)
```

The forecast period is a rolling window of `Settings.forecast_horizon_days`
days starting right after the input history's last day — not a calendar
month. `Settings.monthly_budget_usd` is a flat per-30-day figure, so
`calculate_budget_drift` scales it by `forecast_horizon_days / 30` before
comparing it against the horizon's total: a 90-day forecast is checked
against 3x the monthly budget, a 15-day forecast against half of it, and
the default 30-day horizon against the monthly figure unchanged.
`drift.budget_usd` reports this scaled figure (the budget for the forecast
period being reported), not the raw monthly setting.

`forecast_daily_costs` fits a fresh Prophet model on total daily spend
(`ds`/`y` shaped, summed across services) and requires at least 14 days of
history — Prophet will technically fit on less, but the forecast isn't
meaningful enough to act on, so the function raises `ValueError` instead.
The 10-day `sample_cur.csv` fixture is intentionally too short for this (it's
tuned for the anomaly-detection walkthrough above instead); a separate
45-day `data/sample/sample_cur_forecast.csv` fixture exists purely to give
`forecast_daily_costs` enough history for a meaningful demo forecast, and is
what the CLI and dashboard forecast against by default. Forecast unit tests
build their own longer synthetic series inline instead of using either
fixture (see `tests/test_forecast.py`).

### Alerting

```python
from cloud_cost_sentinel.alerting import (
    AlertThrottle,
    format_anomaly_alert,
    format_budget_drift_alert,
    send_alert,
)

throttle = AlertThrottle()  # in-memory only; create once and reuse across calls

for anomaly in rolling_anomalies:
    alert = format_anomaly_alert(anomaly)
    send_alert(alert, throttle=throttle)  # reads CCS_SLACK_WEBHOOK_URL

if drift.over_budget:
    send_alert(format_budget_drift_alert(drift), throttle=throttle)
```

`format_anomaly_alert` and `format_budget_drift_alert` turn an `Anomaly` or
`BudgetDrift` into a `BudgetAlert` — a formatted message plus a `dedup_key`
(`service`/`usage_date`/`method` for anomalies, a constant key for budget
drift since only one monthly-budget forecast is ever in flight). `send_alert`
posts that message to the Slack webhook
configured via `CCS_SLACK_WEBHOOK_URL`, returning `False` without making a
network call if no webhook is configured or if an `AlertThrottle` has
already seen that `dedup_key` within its TTL — so the same condition
doesn't re-page on every run. It also returns `False` (and logs a warning)
if the webhook is unreachable or rejects the message. `slack_sdk` is
imported lazily inside `send_alert`, so formatting and throttling work
without the `alerts` extra installed; pass a `webhook_client` directly to
`send_alert` to test against a fake client instead of a real Slack
workspace (see `tests/test_slack.py`).

By default `AlertThrottle()` keeps its dedup state in memory, so it only
dedupes within the process that holds it — fine for a single script, but a
scheduled `ccs` run starts a new process every time, so a fresh in-memory
throttle re-pages on every invocation. Pass `path=...` (or set
`CCS_ALERT_THROTTLE_PATH`, which `run_pipeline`/`ccs` read automatically) to
persist the dedup keys and their last-sent timestamps as JSON, so separate
runs that point at the same file share throttle state:

```python
throttle = AlertThrottle(path="/var/lib/ccs/alert_throttle.json")
```

A key stops being throttled once `ttl_seconds` have passed since it was
last sent (default 86400, i.e. 24h; override via the constructor or
`CCS_ALERT_THROTTLE_TTL_SECONDS`), so a persistent condition still re-pages
eventually instead of being silenced forever.

### CLI

```python
from cloud_cost_sentinel.cli import run_pipeline, format_report

result = run_pipeline()  # anomaly_data_path/forecast_data_path default to the sample fixtures
print(format_report(result))
```

`run_pipeline` is what the `ccs` command wraps: it loads the anomaly-data
CUR CSV and runs `detect_anomalies_rolling_iqr` on it (rather than the
z-score detector, since z-score's own masking effect means it misses the
sample fixture's deliberate spike at the default threshold), loads the
forecast-data CUR CSV and runs `forecast_daily_costs` + `calculate_budget_drift`
on it, then formats and dispatches a `BudgetAlert` for every anomaly and
(only if `drift.over_budget`) one for the budget drift — accepting the same
`throttle` and `webhook_client` injection points as `send_alert`, so it's
tested with a fake client (see `tests/test_cli.py`) exactly like
`alerting/slack.py` is. Each dispatched alert lands in exactly one of
`PipelineResult.alerts_sent`, `.alerts_skipped` (no webhook configured, or
throttled), or `.alerts_failed` (a webhook was configured, the alert wasn't
throttled, and the send still failed) — `main` exits 1 when `alerts_failed`
is non-empty.

### Dashboard

```bash
streamlit run src/cloud_cost_sentinel/dashboard/app.py
```

The dashboard calls `run_pipeline()` for its numbers and reloads the same
two CUR fixtures to build two charts: a daily-spend line with anomaly days
marked, and a forecast line (with its uncertainty band) against a flat
budget-per-day reference line (the monthly budget divided by the forecast's
days), plus the anomalies table and the sent/skipped alert
list. The chart-building functions (`build_daily_trend_frame`,
`build_trend_figure`, `build_forecast_figure`) are plain pandas/plotly and
importable without Streamlit itself, so they're unit-tested directly;
`tests/test_dashboard.py` also drives the whole app through
`streamlit.testing.v1.AppTest` as an end-to-end smoke test.

## Project layout

```
src/cloud_cost_sentinel/
  config.py             # environment-driven settings
  models.py              # core domain models (CostRecord, Anomaly, ForecastPoint, BudgetDrift, ...)
  ingestion/              # CUR CSV / S3 (LocalStack-compatible) loaders
  analysis/                # anomaly detection (z-score, rolling IQR)
  forecasting/              # Prophet-based daily spend forecast + budget drift
  alerting/                 # Slack alert formatting, throttling, and sending
  cli.py                    # `ccs` entrypoint chaining ingestion -> analysis -> forecasting -> alerting
  dashboard/                # Streamlit app visualizing the same pipeline
data/sample/               # sample CUR data used by tests and local runs
tests/                      # pytest suite
.github/workflows/         # CI: lint (ruff) + test (pytest) against pinned deps, plus a min-versions job
constraints.txt            # pinned dependency versions installed by the main CI job
constraints-min.txt        # core dependencies pinned to the floors declared in pyproject.toml
```

## Status

Complete at version 0.1. The phase-by-phase build history is in [PROGRESS.md](PROGRESS.md) and known limitations and ideas for next steps are in [DAILY_REPORT.md](DAILY_REPORT.md).

## License

MIT — see [LICENSE](LICENSE).
