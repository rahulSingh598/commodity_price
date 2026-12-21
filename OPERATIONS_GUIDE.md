# Operations Guide — Daily Commodity Forecast Engine

## What gets updated on each successful run

The Python engine reads `Daily_Data` and refreshes these replaceable output tabs:

- `Dashboard_Chart`
- `Forecast_Output`
- `Model_Performance`

It then reconciles actual values for older pending entries in `Forecast_History` and appends one new endpoint snapshot for each commodity/FX series, horizon, scenario and output unit. `Forecast_History` is not cleared.

It creates a `Run_Log` row at the start with status `RUNNING`; after the engine completes, it updates the same row to `SUCCESS`, `PARTIAL_SUCCESS` or `FAILED` with timestamps, row counts and an error message/traceback summary.

## How to run manually from Windows

1. Extract the project ZIP to a folder.
2. Install Python 3.11 or later.
3. Open `.env.example`, save a copy as `.env`.
4. For a live run, set `SOURCE_TYPE=google_sheet`, paste your Google Sheet URL, and set the service-account JSON path.
5. Put the service-account key at `credentials/service_account.json`. Share the Google Sheet with the service-account email as an Editor.
6. Install packages once:

   ```bat
   py -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   ```

7. Double-click `run_manual.bat`, or run:

   ```bat
   python run_forecast.py --trigger manual --source google_sheet
   ```

For a CSV-only test, keep `SOURCE_TYPE=csv` and run:

```bat
python run_forecast.py --trigger manual --source csv
```

The command window displays progress by series. It returns a non-zero exit code if the run fails or if any configured series has a partial failure.

## How to run manually from GitHub

Once this folder is pushed to a GitHub repository and the two repository secrets are added:

- `GOOGLE_SHEET_URL`
- `GOOGLE_SERVICE_ACCOUNT_JSON`

Open **Actions → Daily Commodity Forecast → Run workflow**. GitHub Actions runs the same Python entry point and records the trigger as `manual`. It also uploads the run log and generated output files as an artifact, including when the workflow fails.

The scheduled workflow runs Monday-Friday at 12:30 PM India time. To change the time, edit the cron line in `.github/workflows/daily_forecast.yml` (cron uses UTC).

## Where to check status

| Location | What it tells you |
|---|---|
| Google Sheet `Run_Log` | Persistent status, start/end IST, source date, success/failure counts and error message |
| Local `logs/engine.log` | Detailed timestamped progress and traceback |
| Local `logs/run_log.csv` | One row per local run; a forced termination can leave the latest row as `RUNNING` |
| GitHub Actions job log | Step-by-step execution and failure location |
| GitHub Actions artifact | Downloadable `logs/` and `output/` files from that run |

If Google authentication fails before a connection is established, the engine cannot write to the Google `Run_Log` tab. In that case the local log or GitHub job log/artifact records the error. A row left at `RUNNING` indicates that the final status update did not complete (for example, the job was cancelled or the runner stopped unexpectedly).

## Common error messages

- `Missing source column`: check that the header in `Daily_Data` matches `SERIES_COLUMNS` in `.env` / the GitHub workflow. Header line breaks and repeated spaces are normalised.
- `Google service-account JSON not found`: check `GOOGLE_SERVICE_ACCOUNT_FILE` and that the key file exists locally.
- `The caller does not have permission`: share the spreadsheet with the service-account email as Editor; enable Google Sheets API and Google Drive API in the service account's Cloud project.
- `Forecast_History already exists but has a different header`: do not let the engine erase an audit history. Back up and rename the old tab, then rerun to let the new tab be created with the required header.
- `PARTIAL_SUCCESS`: inspect the `Error_Message` field in `Run_Log` and the per-series details in `logs/engine.log`; successful series outputs are still refreshed, while the failing series is not included in that run's forecast output.

## Run-log fields

The run log records Run ID, trigger, Started/Finished IST, status, input source, latest source data date, configured/successful/failed series counts, forecast/dashboard/history row counts, duration, runner, GitHub run URL, error message and traceback excerpt.
