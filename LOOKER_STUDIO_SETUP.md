# Looker Studio — Phase 1 field and chart setup

Connect the Google Sheets worksheet `Dashboard_Chart` as the primary report data source. Do not connect `Daily_Data` to the first dashboard page; the Python engine already prepares historical and forecast values.

## Report controls

Create these controls in the report. Label the first selector **Commodity / Market Series** because USD/INR is also an available modelled series:

| Control | Field / parameter | Initial selection |
|---|---|---|
| Commodity | `Commodity` | PFAD |
| Forecast horizon | `Horizon` | 3 Months |
| Currency | `Currency` | USD/MT |
| Commodity scenario highlight | Text parameter `pScenario` | Normal market conditions |
| FX scenario highlight (FX page only) | Text parameter `pFXScenario` | Base USD/INR |

Available series are PFAD, Soyabean, Sunflower CNF - Russia, Sunflower CNF - Argentina, CPO, Castor Oil - Sunvin and USD/INR. For the USD/INR series, currency is `INR per USD` and the FX scenario line names differ from commodity scenarios. Use a separate FX page/control so users do not see commodity supply/demand labels for an exchange-rate chart.

## Main chart

Use a time-series chart with:

- Dimension: `Date` (Date type)
- Breakdown dimension: none
- Metrics: `Historical_Actual`, `Bullish_Forecast`, `Base_Forecast`, `Weak_Forecast`
- Filter/control fields: `Commodity`, `Horizon`, `Currency`

All three commodity scenario metrics remain visible simultaneously. The scenario selector is intended to emphasize a chosen line through a separate overlay metric, not filter the dataset down to one scenario.

For the FX series, use `Historical_Actual`, `Higher_USDINR_Forecast`, `Base_USDINR_Forecast`, `Lower_USDINR_Forecast` as the chart metrics on a separate FX page so labels remain clear.

## Parameter for highlighting selected scenario

Create a text parameter `pScenario` with permitted values:

- Bullish demand / tighter supply
- Normal market conditions
- Weak demand / oversupply
- Higher USD/INR
- Base USD/INR
- Lower USD/INR

Create a calculated field `Selected_Scenario_Forecast`:

```sql
CASE
  WHEN Series_Type = "Commodity" AND pScenario = "Bullish demand / tighter supply" THEN Bullish_Forecast
  WHEN Series_Type = "Commodity" AND pScenario = "Normal market conditions" THEN Base_Forecast
  WHEN Series_Type = "Commodity" AND pScenario = "Weak demand / oversupply" THEN Weak_Forecast
  WHEN Series_Type = "FX" AND pScenario = "Higher USD/INR" THEN Higher_USDINR_Forecast
  WHEN Series_Type = "FX" AND pScenario = "Base USD/INR" THEN Base_USDINR_Forecast
  WHEN Series_Type = "FX" AND pScenario = "Lower USD/INR" THEN Lower_USDINR_Forecast
  ELSE NULL
END
```

Add this metric to a second overlay time-series chart with the same dimension and controls. Place it over the main chart or use an identical chart with transparent background. Style this overlay with a thicker line. Keep the three underlying lines visible in the main chart. Depending on the current Looker Studio chart styling interface, exact overlay layering may require duplicating the chart and aligning the two charts.

An alternative, easier to maintain, is to use the main chart for all three forecast paths and a scorecard for the selected scenario endpoint, using a calculated field with the same CASE logic and `Is_Horizon_Endpoint = true`.

## FX page scenario parameter

Create a text parameter `pFXScenario` with these permitted values:

- Higher USD/INR
- Base USD/INR
- Lower USD/INR

Create `Selected_FX_Scenario_Forecast`:

```sql
CASE
  WHEN pFXScenario = "Higher USD/INR" THEN Higher_USDINR_Forecast
  WHEN pFXScenario = "Base USD/INR" THEN Base_USDINR_Forecast
  WHEN pFXScenario = "Lower USD/INR" THEN Lower_USDINR_Forecast
  ELSE NULL
END
```

Use this as the thick-line overlay on the FX page. Keep all three FX lines visible in the underlying chart.

## KPI scorecards

Use a chart filter `Is_Latest_Actual = true` for the latest actual price, and `Is_Horizon_Endpoint = true` for terminal forecast metrics. `Latest_Actual_Price` is already repeated on chart rows; use MAX aggregation. Use `Forecast_Change_Base_pct` or scenario change fields for the expected percentage change.

The dashboard dataset has one row per commodity, horizon, currency and date. For KPI scorecards, add a chart-level filter to the latest-actual or horizon-endpoint flag to avoid aggregating the whole time series.

Useful fields:

- `Model`
- `Backtest_MAPE_pct`
- `Backtest_MAE`
- `Backtest_RMSE`
- `Backtest_Folds`
- `Validation_Strength`
- `Scenario_Spread_pct`
- `Error_Envelope_Source`
- `Latest_Actual_Date`
- `Forecast_End_Date`
- `FX_Assumption_USDINR`
- `Native_Unit`

## Performance page (optional)

Connect `Model_Performance` as a second source. Use `Commodity`, `Horizon`, `Model`, `MAPE_pct`, `MAE`, `RMSE`, `Backtest_Folds`, `Validation_Strength`, `Is_Operational_Champion`, and `Selection_Reason` to show how the operational model was selected.

## Disclaimer wording

> Forecasts are statistical estimates based on available historical prices and rolling-origin back-testing. Scenario paths are historical-error-based stress paths, not causal demand/supply forecasts or guaranteed prediction intervals. Actual prices may differ materially. Commodity forecasts converted to INR/MT or USD/MT use the model's base USD/INR forecast for future dates; the exchange rate is not conditioned on the selected commodity scenario. Forecast dates are weekday-only estimates and do not apply a commodity-market holiday calendar. Validation may be limited, particularly for 12-month horizons or series with shorter histories.

## Additional pages (recommended after the main forecast page)

**Forecast History & Realisation:** connect `Forecast_History`. Display `Generated_At_IST`, `Commodity`, `Horizon`, `Forecast_Target_Date_Estimated`, `Scenario`, `Currency`, `Forecast_Price`, `Realized_Date`, `Realized_Price`, `Absolute_Error`, `Absolute_Percent_Error` and `Realization_Status`. This makes it possible to compare forecasts saved on earlier runs with the actual price when the target observation arrives.

**Run Status & Diagnostics:** connect `Run_Log`. Show the latest `Started_At_IST`, `Finished_At_IST`, `Status`, `Source_Last_Data_Date`, `Series_Succeeded`, `Series_Failed`, `Duration_Seconds`, `Error_Message` and `GitHub_Run_URL`. A row left at `RUNNING` means the runner did not complete its final status update.
