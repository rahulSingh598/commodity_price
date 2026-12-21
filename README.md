# Commodity Price Forecast Engine — Phase 1

A small, statistically disciplined, open-source forecasting engine for daily commodity prices. Python performs validation, rolling-origin back-tests, model selection, forecasting, scenario construction, output publishing, run logging and forecast-history tracking. Looker Studio is only the presentation layer.

## Configured series

The supplied `Daily_Data` structure is supported without changing the code:

| Display name | Source column (whitespace-normalised) | Native quote unit |
|---|---|---|
| PFAD | `PFAD (CNF $)` | USD/MT |
| Soyabean | `Soyabean (CNF $)` | USD/MT |
| Sunflower CNF - Russia | `Sunflower- (CNF $) (Russia)` | USD/MT |
| Sunflower CNF - Argentina | `Sunflower - (CNF $) (Argentina)` | USD/MT |
| CPO | `CPO (CNF $)` | USD/MT |
| Castor Oil - Sunvin | `Castor Oil Sunvin- Rs/MT` (9th column) | INR/MT |
| USD/INR | `Currency USD RBI` | INR per USD |

The 8th-column Castor Oil NCDEX series is deliberately not selected. The 9th-column Castor Oil Sunvin series is selected, as requested. Additional columns already present in the input CSV (Rice Bran Oil, Rapeseed Oil, Castor NCDEX, Reference, etc.) are not yet modelled.

Commodity series are forecast in their native quoted currency. USD/INR is forecast as a separate selectable market series. The dashboard outputs both USD/MT and INR/MT for commodities:

- Historical conversions use the same-date USD/INR observation. If the rate is missing, the converted historical value remains blank.
- Future conversions use the **Base USD/INR forecast** for the same horizon/date. The latest FX observation is used only as a fallback if dates do not align.
- For INR-quoted Castor Oil, conversion to USD/MT divides by the FX rate. For USD-quoted commodities, conversion to INR/MT multiplies by it.
- The FX instrument is shown in `INR per USD`, not USD/MT or INR/MT.

## Forecast methodology

Candidate models:

1. Naïve / random-walk benchmark.
2. Log-ETS with damped trend.
3. Log-ARIMA(1,1,1).

Each series is back-tested independently at 65, 130 and 252 observed-session horizons (approximately 3, 6 and 12 months). Rolling-origin folds are spaced by `BACKTEST_STEP` (default 5 observed rows). Fold windows can overlap, so fold counts are not independent statistical samples.

The operational champion is selected separately by series and horizon. A more complex model must beat the simpler model by the configured relative MAPE tolerance; otherwise the simpler model is retained. When there are no complete test windows for a horizon, the engine uses Naïve for the point forecast and marks validation as `Insufficient`. Its scenario spread is proxied from the nearest horizon that could be tested, scaled by the square root of the horizon ratio, and explicitly labelled as a proxy. It is not presented as a validated interval.

Commodity scenarios:

- `Bullish demand / tighter supply`
- `Normal market conditions`
- `Weak demand / oversupply`

USD/INR scenarios:

- `Higher USD/INR`
- `Base USD/INR`
- `Lower USD/INR`

Phase-1 scenario paths are empirical statistical stress paths derived from historical absolute endpoint forecast errors. They are not causal demand/supply forecasts and are not guaranteed prediction intervals. A market-holiday calendar is not configured; future date labels are weekday-only estimates while model horizons are counted in observed sessions.

## Google Sheets tabs

The engine reads only `Daily_Data`. It writes or maintains these tabs:

| Worksheet | Behaviour | Purpose |
|---|---|---|
| `Daily_Data` | Read only | Your original manually updated source data |
| `Dashboard_Chart` | Replaced every successful run | Main chart dataset: actual history + all three scenario paths, series, horizon and currency dimensions |
| `Forecast_Output` | Replaced every successful run | Full daily forecast paths for audit/export and other consumers |
| `Model_Performance` | Replaced every successful run | Candidate model back-test metrics and operational champion flags |
| `Forecast_History` | Append-only snapshots; actual columns later reconciled | One forecast endpoint per series, horizon, scenario and output currency per run |
| `Run_Log` | One row per execution, updated from RUNNING to final status | Run date/time, success/failure, source date, counts and error details |

### Why Forecast_History stores endpoint snapshots

It stores the terminal forecast for each requested horizon (3M/6M/12M), rather than every daily point in every forecast path. The detailed daily path remains in `Forecast_Output`, which is refreshed every run. This keeps the audit history compact. With six commodities and USD/INR, one complete run adds 117 endpoint rows (108 commodity rows + 9 FX rows).

As later source observations arrive, the engine matches pending history records back to the actual observation index that the forecast targeted. It fills `Realized_Date`, `Realized_Price`, absolute error and absolute percentage error; it does not delete or replace the original forecast value.

## Run logging and failure visibility

Every run records:

- Unique Run ID and trigger (`manual` or `scheduled`).
- Start and finish timestamps in Asia/Kolkata.
- Status (`RUNNING`, `SUCCESS`, `PARTIAL_SUCCESS` or `FAILED`).
- Source type, source worksheet/file and latest source data date.
- Series succeeded/failed, number of output rows and duration.
- Error message and traceback (bounded in the Google Sheet row).
- GitHub Actions run URL when applicable.

Local files:

- `logs/engine.log` — detailed timestamped application log.
- `logs/run_log.csv` — one summary row per local execution.

GitHub Actions also uploads `logs/` and `output/` as a run artifact (30-day retention). If Google authentication fails before the engine can write to `Run_Log`, the failure is still visible in the GitHub job log/artifact or local files; the engine cannot write to a Google Sheet it cannot authenticate to.

## Run manually on Windows

1. Install Python 3.11 or later.
2. Open Command Prompt in this project folder.
3. Create and activate an environment:

   ```bat
   py -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   ```

4. Copy `.env.example` to `.env`.
5. For a CSV test, keep `SOURCE_TYPE=csv` and place the source CSV at `SOURCE_PATH`.
6. For the live Google Sheet, configure:

   ```text
   SOURCE_TYPE=google_sheet
   GOOGLE_SHEET_URL=https://docs.google.com/spreadsheets/d/YOUR_SPREADSHEET_ID/edit
   GOOGLE_WORKSHEET=Daily_Data
   GOOGLE_SERVICE_ACCOUNT_FILE=credentials/service_account.json
   ```

7. Create a Google service account, enable Google Sheets API and Google Drive API for the project, download its JSON key to `credentials/service_account.json`, and share the spreadsheet with the service-account email with Editor access. Keep this JSON private and never commit it.
8. Run either:

   ```bat
   python run_forecast.py --trigger manual --source google_sheet
   ```

   or double-click `run_manual.bat` (it uses the `SOURCE_TYPE` configured in `.env`).

For a local CSV test:

```bat
python run_forecast.py --trigger manual --source csv
```

An optional `--series "PFAD,Soyabean"` argument runs only selected display names; USD/INR is still loaded for currency conversion.

## Run manually in GitHub Actions

After pushing the project and workflow to a GitHub repository:

1. Add repository Actions secrets `GOOGLE_SHEET_URL` and `GOOGLE_SERVICE_ACCOUNT_JSON`.
2. Open the repository's **Actions** tab.
3. Select **Daily Commodity Forecast**.
4. Click **Run workflow**.
5. Check the `Run_Log` tab in Google Sheets, or open the job output/artifact for logs.

The workflow also runs on weekdays at 12:30 PM India time (07:00 UTC). Adjust the cron schedule to match the time you normally complete the manual data entry.

## Expand or change input series without changing Python modules

Edit `SERIES_COLUMNS` in `.env` / workflow environment. Format:

```text
Display name|USD=Exact source column;Display name|INR=Exact source column;USD/INR|FX=Currency USD RBI
```

Quote currency must be `USD`, `INR`, or `FX`. Source headers are whitespace-normalised, so embedded line breaks are okay. Keep a single FX series named `USD/INR` (or update the display name consistently) because it is used for conversions.

## Looker Studio

Connect `Dashboard_Chart` as the primary data source. Main chart series for commodities are `Historical_Actual`, `Bullish_Forecast`, `Base_Forecast` and `Weak_Forecast`. For USD/INR use `Historical_Actual`, `Higher_USDINR_Forecast`, `Base_USDINR_Forecast` and `Lower_USDINR_Forecast`. Controls should filter `Commodity`, `Horizon` and `Currency`; the scenario selector should be a report parameter/calculated field that highlights the selected line without filtering out the other two.

See `LOOKER_STUDIO_SETUP.md` for field definitions and recommended calculated fields.

## Security and cost

The engine uses Python, NumPy, statsmodels, gspread and Google authentication libraries. No paid forecasting API is used. Do not put service-account JSON files or `.env` secrets in Git. GitHub Actions execution is subject to the repository plan's included minutes/usage limits.
