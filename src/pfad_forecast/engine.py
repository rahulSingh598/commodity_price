from __future__ import annotations

import csv
import json
import math
import logging
import time
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from .backtest import BacktestResult, rolling_backtest, select_champion
from .config import SeriesSpec, Settings
from .data import Observation, load_all_series
from .google_sheets import append_rows, reconcile_history_sheet, replace_worksheet
from .models import FORECASTERS, MODEL_NAMES, safe_forecast
from .scenarios import BASE, BULLISH, WEAK, FX_BASE, labels_for, make_scenarios

HORIZON_LABELS = {65: "3 Months", 130: "6 Months", 252: "12 Months"}
CURRENCIES = ("USD/MT", "INR/MT")
HISTORY_HEADERS = [
    "Run_ID", "Generated_At_IST", "Trigger", "Series_Key", "Commodity", "Series_Type",
    "Horizon", "Horizon_Sessions", "Latest_Actual_Date", "Forecast_Target_Date_Estimated",
    "Target_Observation_Index", "Scenario", "Currency", "Forecast_Price", "Model",
    "Backtest_MAPE_pct", "Validation_Strength", "Scenario_Spread_pct",
    "FX_Assumption_USDINR", "FX_Assumption_Method", "Realized_Date", "Realized_Price",
    "Absolute_Error", "Absolute_Percent_Error", "Realization_Status", "Realized_As_Of_Date",
]


def future_weekdays(start: date, count: int) -> list[date]:
    """Weekday calendar proxy; public/commodity-market holidays are not removed."""
    result: list[date] = []
    cursor = start + timedelta(days=1)
    while len(result) < count:
        if cursor.weekday() < 5:
            result.append(cursor)
        cursor += timedelta(days=1)
    return result


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _ist_now() -> str:
    return datetime.now(ZoneInfo("Asia/Kolkata")).replace(microsecond=0).isoformat()


def _write_csv(path: Path, rows: list[dict], headers: list[str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows and not headers:
        return
    fieldnames = list(dict.fromkeys(key for row in rows for key in row.keys())) if rows else headers
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _append_csv(path: Path, rows: list[dict], headers: list[str]) -> int:
    if not rows:
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    exists = path.exists() and path.stat().st_size > 0
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=headers)
        if not exists:
            writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def _append_local_run_log(path: Path, row: dict, headers: list[str]) -> None:
    _append_csv(path, [row], headers)


def _run_backtests(y: np.ndarray, settings: Settings) -> tuple[list[BacktestResult], dict[tuple[int, str], str]]:
    results: list[BacktestResult] = []
    failures: dict[tuple[int, str], str] = {}
    for horizon in settings.horizons:
        for model_name in MODEL_NAMES:
            try:
                result = rolling_backtest(
                    y, model_name, FORECASTERS[model_name], horizon,
                    settings.min_train, settings.backtest_step, settings.interval_level,
                )
                results.append(result)
            except Exception as exc:
                failures[(horizon, model_name)] = f"{type(exc).__name__}: {exc}"
    return results, failures


def _select_by_horizon(results: list[BacktestResult], settings: Settings) -> tuple[dict[int, BacktestResult | None], dict[int, BacktestResult | None]]:
    champions: dict[int, BacktestResult | None] = {}
    strict_best: dict[int, BacktestResult | None] = {}
    for horizon in settings.horizons:
        matching = [r for r in results if r.horizon == horizon]
        if not matching:
            champions[horizon] = None
            strict_best[horizon] = None
            continue
        champions[horizon] = select_champion(matching, settings.model_improvement_tolerance)[horizon]
        strict_best[horizon] = select_champion(matching, 0.0)[horizon]
    return champions, strict_best


def _spread_for_horizon(
    horizon: int,
    champion: BacktestResult | None,
    results: list[BacktestResult],
) -> tuple[float, str, str]:
    if champion is not None:
        return champion.abs_endpoint_error_q, champion.validation_strength, f"Back-test {HORIZON_LABELS[horizon]}"
    available = [r for r in results if r.folds > 0]
    if not available:
        return 0.0, "Insufficient", "No usable back-test window; zero spread is shown"
    # Use the nearest available horizon and scale the observed error envelope
    # by sqrt(horizon ratio). Mark it clearly as a proxy, not a validated interval.
    source = min(available, key=lambda r: abs(r.horizon - horizon))
    scaled = source.abs_endpoint_error_q * math.sqrt(horizon / source.horizon)
    return scaled, "Insufficient – proxy envelope", f"Proxy from {HORIZON_LABELS[source.horizon]}, sqrt(horizon ratio) scaling"


def _model_performance_rows(
    spec: SeriesSpec,
    results: list[BacktestResult],
    failures: dict[tuple[int, str], str],
    champions: dict[int, BacktestResult | None],
    strict_best: dict[int, BacktestResult | None],
    generated_at: str,
) -> list[dict]:
    rows: list[dict] = []
    for horizon in HORIZON_LABELS:
        for model in MODEL_NAMES:
            r = next((x for x in results if x.horizon == horizon and x.model == model), None)
            champion = champions.get(horizon)
            strict = strict_best.get(horizon)
            if r:
                if model == (strict.model if strict else None):
                    reason = "Strict best by MAPE"
                elif model == (champion.model if champion else None):
                    reason = "Simpler champion: strict MAPE winner did not clear improvement tolerance"
                else:
                    reason = "Challenger"
                rows.append({
                    "Commodity": spec.name,
                    "Series_Type": spec.series_type,
                    "Native_Unit": spec.native_unit,
                    "Horizon": HORIZON_LABELS[horizon],
                    "Horizon_Sessions": horizon,
                    "Model": model,
                    "Backtest_Folds": r.folds,
                    "MAE": round(r.mae, 6),
                    "RMSE": round(r.rmse, 6),
                    "MAPE_pct": round(r.mape, 6),
                    "SMAPE_pct": round(r.smape, 6),
                    "Coverage_Low_pct": round(r.coverage_low, 6),
                    "Coverage_High_pct": round(r.coverage_high, 6),
                    "Abs_Endpoint_Error_Quantile_pct": round(r.abs_endpoint_error_q, 6),
                    "Validation_Strength": r.validation_strength,
                    "Is_Strict_Best": model == (strict.model if strict else None),
                    "Is_Operational_Champion": model == (champion.model if champion else None),
                    "Selection_Reason": reason,
                    "Status": "TESTED",
                    "Error_Message": "",
                    "Generated_At_UTC": generated_at,
                })
            else:
                rows.append({
                    "Commodity": spec.name,
                    "Series_Type": spec.series_type,
                    "Native_Unit": spec.native_unit,
                    "Horizon": HORIZON_LABELS[horizon],
                    "Horizon_Sessions": horizon,
                    "Model": model,
                    "Backtest_Folds": 0,
                    "MAE": "", "RMSE": "", "MAPE_pct": "", "SMAPE_pct": "",
                    "Coverage_Low_pct": "", "Coverage_High_pct": "",
                    "Abs_Endpoint_Error_Quantile_pct": "",
                    "Validation_Strength": "Insufficient",
                    "Is_Strict_Best": False,
                    "Is_Operational_Champion": model == "Naive" and champion is None,
                    "Selection_Reason": "No complete rolling-origin test window",
                    "Status": "NOT_TESTED",
                    "Error_Message": failures.get((horizon, model), "Not enough observations for this horizon"),
                    "Generated_At_UTC": generated_at,
                })
    return rows


def _run_native_model(spec: SeriesSpec, observations: list[Observation], settings: Settings, generated_at: str):
    y = np.asarray([o.price for o in observations], dtype=float)
    results, failures = _run_backtests(y, settings)
    champions, strict_best = _select_by_horizon(results, settings)
    performance = _model_performance_rows(spec, results, failures, champions, strict_best, generated_at)
    model_by_horizon: dict[int, dict] = {}
    native_forecasts: dict[int, dict[str, dict[str, float]]] = {}
    dates_by_horizon: dict[int, list[date]] = {}

    for horizon in settings.horizons:
        champion = champions[horizon]
        model_name = champion.model if champion else "Naive"
        forecast, actual_model, fallback_reason = safe_forecast(model_name, y, horizon)
        if actual_model != model_name:
            fallback_reason = fallback_reason or "Champion failed; Naive fallback used."
        spread, validation, envelope_source = _spread_for_horizon(horizon, champion, results)
        labels = labels_for(spec.series_type)
        future_dates = future_weekdays(observations[-1].date, horizon)
        dates_by_horizon[horizon] = future_dates
        native_forecasts[horizon] = {}
        for i, fdate in enumerate(future_dates):
            scenario_point = make_scenarios(float(forecast[i]), spread)
            values = {
                labels[0]: scenario_point.high,
                labels[1]: scenario_point.base,
                labels[2]: scenario_point.low,
            }
            native_forecasts[horizon][fdate.isoformat()] = values
        model_by_horizon[horizon] = {
            "model": actual_model,
            "mape": round(champion.mape, 6) if champion else "",
            "mae": round(champion.mae, 6) if champion else "",
            "rmse": round(champion.rmse, 6) if champion else "",
            "folds": champion.folds if champion else 0,
            "validation": validation,
            "spread_pct": round(spread, 6),
            "envelope_source": envelope_source,
            "fallback_reason": fallback_reason or "",
            "selection_reason": (
                "Champion selected by rolling back-test"
                if champion else "Naive fallback: insufficient complete back-test window"
            ),
        }
    return {
        "observations": observations,
        "native_forecasts": native_forecasts,
        "dates_by_horizon": dates_by_horizon,
        "model_by_horizon": model_by_horizon,
        "performance": performance,
    }


def _fx_rate_for_date(horizon: int, fdate: str, fx_result: dict, latest_fx: float) -> tuple[float, str]:
    fx_path = fx_result["native_forecasts"].get(horizon, {}).get(fdate)
    if fx_path and FX_BASE in fx_path:
        return float(fx_path[FX_BASE]), "Base USD/INR forecast"
    return float(latest_fx), "Latest available USD/INR held flat (fallback)"


def _currency_price(spec: SeriesSpec, native_price: float, currency: str, fx: float | None) -> float | None:
    if currency == "USD/MT":
        if spec.quote_currency == "USD":
            return native_price
        if spec.quote_currency == "INR" and fx:
            return native_price / fx
    elif currency == "INR/MT":
        if spec.quote_currency == "INR":
            return native_price
        if spec.quote_currency == "USD" and fx:
            return native_price * fx
    return None


def _make_forecast_rows(spec: SeriesSpec, result: dict, fx_result: dict | None, latest_fx: float | None) -> list[dict]:
    rows: list[dict] = []
    observations = result["observations"]
    latest_obs = observations[-1]
    for horizon, date_values in result["native_forecasts"].items():
        meta = result["model_by_horizon"][horizon]
        for date_text, scenario_native in date_values.items():
            if spec.quote_currency == "FX":
                for scenario, price in scenario_native.items():
                    rows.append({
                        "Forecast_Date": date_text,
                        "Commodity": spec.name,
                        "Series_Key": spec.name,
                        "Series_Type": "FX",
                        "Horizon": HORIZON_LABELS[horizon],
                        "Scenario": scenario,
                        "Currency": "INR per USD",
                        "Forecast_Price": round(price, 8),
                        "Forecast_Price_Native": round(price, 8),
                        "Native_Unit": spec.native_unit,
                        "Native_Currency": "FX",
                        "Latest_Actual_Date": latest_obs.date.isoformat(),
                        "Latest_Actual_Price": latest_obs.price,
                        "Latest_Actual_Price_Native": latest_obs.price,
                        "FX_Assumption_USDINR": latest_obs.price,
                        "FX_Assumption_Method": "Not applicable – this is the FX series",
                        "Model": meta["model"],
                        "Backtest_MAPE_pct": meta["mape"],
                        "Backtest_MAE": meta["mae"],
                        "Backtest_RMSE": meta["rmse"],
                        "Backtest_Folds": meta["folds"],
                        "Validation_Strength": meta["validation"],
                        "Scenario_Spread_pct": meta["spread_pct"],
                        "Error_Envelope_Source": meta["envelope_source"],
                        "Fallback_Reason": meta["fallback_reason"],
                    })
                continue

            for scenario, native_price in scenario_native.items():
                fx_rate, fx_method = _fx_rate_for_date(horizon, date_text, fx_result or {}, latest_fx or latest_obs.fx or 1.0)
                for currency in CURRENCIES:
                    converted = _currency_price(spec, float(native_price), currency, fx_rate)
                    if converted is None:
                        continue
                    latest_actual = _currency_price(spec, latest_obs.price, currency, latest_obs.fx)
                    rows.append({
                        "Forecast_Date": date_text,
                        "Commodity": spec.name,
                        "Series_Key": spec.name,
                        "Series_Type": "Commodity",
                        "Horizon": HORIZON_LABELS[horizon],
                        "Scenario": scenario,
                        "Currency": currency,
                        "Forecast_Price": round(converted, 6),
                        "Forecast_Price_Native": round(float(native_price), 6),
                        "Native_Unit": spec.native_unit,
                        "Native_Currency": spec.quote_currency,
                        "Latest_Actual_Date": latest_obs.date.isoformat(),
                        "Latest_Actual_Price": round(latest_actual, 6) if latest_actual is not None else "",
                        "Latest_Actual_Price_Native": latest_obs.price,
                        "FX_Assumption_USDINR": round(fx_rate, 8),
                        "FX_Assumption_Method": fx_method,
                        "Model": meta["model"],
                        "Backtest_MAPE_pct": meta["mape"],
                        "Backtest_MAE": meta["mae"],
                        "Backtest_RMSE": meta["rmse"],
                        "Backtest_Folds": meta["folds"],
                        "Validation_Strength": meta["validation"],
                        "Scenario_Spread_pct": meta["spread_pct"],
                        "Error_Envelope_Source": meta["envelope_source"],
                        "Fallback_Reason": meta["fallback_reason"],
                    })
    return rows


def _historical_price(spec: SeriesSpec, obs: Observation, currency: str) -> float | None:
    if spec.quote_currency == "FX":
        return obs.price if currency == "INR per USD" else None
    return _currency_price(spec, obs.price, currency, obs.fx)


def _build_dashboard_rows(spec: SeriesSpec, result: dict, forecast_rows: list[dict]) -> list[dict]:
    observations = result["observations"]
    latest_obs = observations[-1]
    currencies = ["INR per USD"] if spec.quote_currency == "FX" else list(CURRENCIES)
    rows: list[dict] = []
    for horizon in HORIZON_LABELS:
        label = HORIZON_LABELS[horizon]
        meta = result["model_by_horizon"][horizon]
        for currency in currencies:
            historical = {o.date.isoformat(): _historical_price(spec, o, currency) for o in observations}
            forecast_lookup: dict[str, dict[str, float]] = {}
            for f in forecast_rows:
                if f["Horizon"] == label and f["Currency"] == currency:
                    forecast_lookup.setdefault(f["Forecast_Date"], {})[f["Scenario"]] = float(f["Forecast_Price"])
            all_dates = sorted(set(historical) | set(forecast_lookup))
            endpoint_date = max(forecast_lookup) if forecast_lookup else ""
            latest_actual = _historical_price(spec, latest_obs, currency)
            labels = labels_for(spec.series_type)
            for d in all_dates:
                actual = historical.get(d)
                fvals = forecast_lookup.get(d, {})
                is_forecast = bool(fvals)
                first_label, base_label, third_label = labels
                first_value = fvals.get(first_label)
                base_value = fvals.get(base_label)
                third_value = fvals.get(third_label)
                rows.append({
                    "Date": d,
                    "Commodity": spec.name,
                    "Series_Key": spec.name,
                    "Series_Type": spec.series_type,
                    "Horizon": label,
                    "Horizon_Sessions": horizon,
                    "Currency": currency,
                    "Historical_Actual": round(actual, 6) if actual is not None else "",
                    "Bullish_Forecast": round(first_value, 6) if first_value is not None and spec.series_type != "FX" else "",
                    "Base_Forecast": round(base_value, 6) if base_value is not None and spec.series_type != "FX" else "",
                    "Weak_Forecast": round(third_value, 6) if third_value is not None and spec.series_type != "FX" else "",
                    "Higher_USDINR_Forecast": round(first_value, 8) if first_value is not None and spec.series_type == "FX" else "",
                    "Base_USDINR_Forecast": round(base_value, 8) if base_value is not None and spec.series_type == "FX" else "",
                    "Lower_USDINR_Forecast": round(third_value, 8) if third_value is not None and spec.series_type == "FX" else "",
                    "Scenario_1_Label": first_label,
                    "Scenario_2_Label": base_label,
                    "Scenario_3_Label": third_label,
                    "Is_Forecast": is_forecast,
                    "Is_Latest_Actual": d == latest_obs.date.isoformat() and actual is not None,
                    "Is_Horizon_Endpoint": d == endpoint_date,
                    "Latest_Actual_Price": round(latest_actual, 6) if latest_actual is not None else "",
                    "Forecast_End_Date": endpoint_date,
                    "Forecast_Change_Scenario_1_pct": ((first_value / latest_actual - 1) * 100) if d == endpoint_date and first_value is not None and latest_actual else "",
                    "Forecast_Change_Base_pct": ((base_value / latest_actual - 1) * 100) if d == endpoint_date and base_value is not None and latest_actual else "",
                    "Forecast_Change_Scenario_3_pct": ((third_value / latest_actual - 1) * 100) if d == endpoint_date and third_value is not None and latest_actual else "",
                    "Model": meta["model"],
                    "Backtest_MAPE_pct": meta["mape"],
                    "Backtest_MAE": meta["mae"],
                    "Backtest_RMSE": meta["rmse"],
                    "Backtest_Folds": meta["folds"],
                    "Validation_Strength": meta["validation"],
                    "Scenario_Spread_pct": meta["spread_pct"],
                    "Error_Envelope_Source": meta["envelope_source"],
                    "FX_Assumption_USDINR": round(latest_obs.fx, 8) if spec.series_type == "Commodity" and latest_obs.fx else "",
                    "Latest_Actual_Date": latest_obs.date.isoformat(),
                    "Native_Unit": spec.native_unit,
                })
    return rows


def _actual_value_for_history(spec: SeriesSpec, observations: list[Observation], target_index: int, currency: str):
    if target_index < 0 or target_index >= len(observations):
        return None
    return _historical_price(spec, observations[target_index], currency)


def _build_forecast_history_rows(
    spec: SeriesSpec,
    result: dict,
    forecast_rows: list[dict],
    run_id: str,
    trigger: str,
    generated_at_ist: str,
) -> list[dict]:
    rows: list[dict] = []
    observations = result["observations"]
    latest_obs = observations[-1]
    for horizon in HORIZON_LABELS:
        hlabel = HORIZON_LABELS[horizon]
        meta = result["model_by_horizon"][horizon]
        hrows = [r for r in forecast_rows if r["Horizon"] == hlabel]
        if not hrows:
            continue
        endpoint_date = max(r["Forecast_Date"] for r in hrows)
        target_index = len(observations) - 1 + horizon
        endpoint_rows = [r for r in hrows if r["Forecast_Date"] == endpoint_date]
        for forecast in endpoint_rows:
            currency = forecast["Currency"]
            actual = _actual_value_for_history(spec, observations, target_index, currency)
            realized_date = observations[target_index].date.isoformat() if actual is not None else ""
            status = "REALIZED" if actual is not None else "PENDING"
            if target_index < len(observations) and actual is None:
                status = "PENDING_FX"
            predicted = float(forecast["Forecast_Price"])
            abs_error = abs(actual - predicted) if actual is not None else ""
            ape = abs_error / abs(actual) * 100 if actual not in (None, 0) else ""
            rows.append({
                "Run_ID": run_id,
                "Generated_At_IST": generated_at_ist,
                "Trigger": trigger,
                "Series_Key": spec.name,
                "Commodity": spec.name,
                "Series_Type": spec.series_type,
                "Horizon": hlabel,
                "Horizon_Sessions": horizon,
                "Latest_Actual_Date": latest_obs.date.isoformat(),
                "Forecast_Target_Date_Estimated": endpoint_date,
                "Target_Observation_Index": target_index,
                "Scenario": forecast["Scenario"],
                "Currency": currency,
                "Forecast_Price": predicted,
                "Model": forecast["Model"],
                "Backtest_MAPE_pct": forecast["Backtest_MAPE_pct"],
                "Validation_Strength": forecast["Validation_Strength"],
                "Scenario_Spread_pct": forecast["Scenario_Spread_pct"],
                "FX_Assumption_USDINR": forecast["FX_Assumption_USDINR"],
                "FX_Assumption_Method": forecast.get("FX_Assumption_Method", ""),
                "Realized_Date": realized_date,
                "Realized_Price": round(actual, 6) if actual is not None else "",
                "Absolute_Error": round(abs_error, 6) if abs_error != "" else "",
                "Absolute_Percent_Error": round(ape, 6) if ape != "" else "",
                "Realization_Status": status,
                "Realized_As_Of_Date": latest_obs.date.isoformat(),
            })
    return rows


def _reconcile_history_csv(path: Path, specs: list[SeriesSpec], observations_by_series: dict[str, list[Observation]], as_of_date: str) -> int:
    if not path.exists() or path.stat().st_size == 0:
        return 0
    with path.open("r", newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        headers = reader.fieldnames or []
        records = list(reader)
    spec_lookup = {s.name: s for s in specs}
    updates = 0
    touched = False
    for row in records:
        if row.get("Realization_Status") == "REALIZED":
            continue
        spec = spec_lookup.get(row.get("Series_Key", ""))
        if spec is None:
            continue
        try:
            idx = int(row.get("Target_Observation_Index", "-1"))
            forecast = float(row.get("Forecast_Price", ""))
        except (ValueError, TypeError):
            continue
        observations = observations_by_series.get(spec.name, [])
        actual = _actual_value_for_history(spec, observations, idx, row.get("Currency", ""))
        if actual is None:
            if idx < len(observations) and row.get("Realization_Status") != "PENDING_FX":
                row["Realization_Status"] = "PENDING_FX"
                touched = True
            continue
        obs = observations[idx]
        error = abs(actual - forecast)
        row["Realized_Date"] = obs.date.isoformat()
        row["Realized_Price"] = round(actual, 6)
        row["Absolute_Error"] = round(error, 6)
        row["Absolute_Percent_Error"] = round(error / abs(actual) * 100, 6) if actual else ""
        row["Realization_Status"] = "REALIZED"
        row["Realized_As_Of_Date"] = as_of_date
        updates += 1
        touched = True
    if touched:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=headers)
            writer.writeheader()
            writer.writerows(records)
    return updates


def run(settings: Settings, run_id: str, trigger: str, book=None, selected_series: list[str] | None = None) -> dict:
    logger = logging.getLogger("pfad_forecast")
    started_clock = time.monotonic()
    generated_at_utc = _utc_now()
    generated_at_ist = _ist_now()
    series_data, quality = load_all_series(settings, book=book)
    logger.info("Loaded %s configured series from source; source rows=%s", len(series_data), quality.get("input_rows"))
    specs = settings.series_specs
    if selected_series:
        missing = sorted(set(selected_series) - set(series_data))
        if missing:
            raise ValueError(f"Unknown series requested: {missing}. Available: {sorted(series_data)}")
        specs = [s for s in specs if s.name in selected_series]
        if not any(s.quote_currency == "FX" for s in specs):
            # Currency conversions still need the FX series even when a subset is requested.
            specs.append(settings.fx_spec)

    observations_by_series = series_data
    fx_spec = settings.fx_spec
    if fx_spec.name not in series_data:
        raise ValueError("USD/INR FX series is required for currency conversion.")
    fx_obs = series_data[fx_spec.name]
    latest_fx = float(fx_obs[-1].price)

    # Always model FX first so its base path can be used for forward currency conversion.
    ordered_specs = sorted(specs, key=lambda s: 0 if s.quote_currency == "FX" else 1)
    results_by_series: dict[str, dict] = {}
    forecast_rows_by_series: dict[str, list[dict]] = {}
    model_rows: list[dict] = []
    dashboard_rows: list[dict] = []
    history_rows: list[dict] = []
    series_errors: list[dict] = []
    for spec in ordered_specs:
        series_started = time.monotonic()
        logger.info("Starting series %s (%s observations)", spec.name, len(series_data[spec.name]))
        try:
            result = _run_native_model(spec, series_data[spec.name], settings, generated_at_utc)
            results_by_series[spec.name] = result
            model_rows.extend(result["performance"])
            fx_result = results_by_series.get(fx_spec.name) if spec.quote_currency != "FX" else None
            rows = _make_forecast_rows(spec, result, fx_result, latest_fx)
            forecast_rows_by_series[spec.name] = rows
            dashboard_rows.extend(_build_dashboard_rows(spec, result, rows))
            history_rows.extend(_build_forecast_history_rows(spec, result, rows, run_id, trigger, generated_at_ist))
            logger.info("Completed series %s in %.2fs; output rows=%s", spec.name, time.monotonic() - series_started, len(rows))
        except Exception as exc:
            logger.exception("Series %s failed", spec.name)
            series_errors.append({"Series": spec.name, "Error": f"{type(exc).__name__}: {exc}"})

    if fx_spec.name not in results_by_series:
        raise RuntimeError("USD/INR modelling failed; cannot safely produce INR conversion outputs.")
    if not forecast_rows_by_series:
        raise RuntimeError("No series produced forecasts. Check source data and model errors.")

    forecast_rows = [row for spec in ordered_specs for row in forecast_rows_by_series.get(spec.name, [])]
    if not forecast_rows:
        raise RuntimeError("Forecast output is empty.")

    quality["run_id"] = run_id
    quality["generated_at_ist"] = generated_at_ist
    quality["series_succeeded"] = sorted(results_by_series)
    quality["series_failed"] = series_errors
    quality["fx_conversion_method"] = "Base USD/INR forecast for future dates; latest observed FX fallback when a matching forecast date is unavailable."

    logger.info("Writing forecast output: %s rows", len(forecast_rows))
    _write_csv(settings.output_forecast_csv, forecast_rows)
    logger.info("Writing model performance: %s rows", len(model_rows))
    _write_csv(settings.output_model_csv, model_rows)
    logger.info("Writing dashboard chart: %s rows", len(dashboard_rows))
    _write_csv(settings.output_dashboard_csv, dashboard_rows)
    logger.info("Output CSV writing finished in %.2fs", time.monotonic() - started_clock)
    settings.output_data_quality_json.parent.mkdir(parents=True, exist_ok=True)
    settings.output_data_quality_json.write_text(json.dumps(quality, indent=2, ensure_ascii=False), encoding="utf-8")

    history_reconciled = 0
    if settings.source_type == "google_sheet":
        # Publish replaceable output tables first. Only after those writes succeed
        # do we append the immutable forecast snapshot to Forecast_History.
        replace_worksheet(book, settings.google_output_forecast_worksheet, _dict_rows_to_values(forecast_rows))
        replace_worksheet(book, settings.google_output_model_worksheet, _dict_rows_to_values(model_rows))
        replace_worksheet(book, settings.google_output_dashboard_worksheet, _dict_rows_to_values(dashboard_rows))
        history_reconciled = reconcile_history_sheet(
            book, settings.google_output_history_worksheet, HISTORY_HEADERS,
            observations_by_series, max(o.date for o in fx_obs).isoformat(), settings.series_specs,
        )
        append_rows(book, settings.google_output_history_worksheet, HISTORY_HEADERS, _dict_rows_to_values(history_rows)[1:])

    # Keep a local audit copy as well. History is appended only after successful
    # generation/publication so a failed engine run does not create a false snapshot.
    as_of_date = max(o.date for o in fx_obs).isoformat()
    _reconcile_history_csv(settings.output_history_csv, settings.series_specs, observations_by_series, as_of_date)
    _append_csv(settings.output_history_csv, history_rows, HISTORY_HEADERS)
    logger.info("Forecast history appended: %s rows", len(history_rows))

    return {
        "run_id": run_id,
        "trigger": trigger,
        "source_type": settings.source_type,
        "source_last_data_date": max(max(o.date for o in values) for values in series_data.values()).isoformat(),
        "series_configured": len(specs),
        "series_succeeded": len(results_by_series),
        "series_failed": len(series_errors),
        "series_errors": series_errors,
        "forecast_rows": len(forecast_rows),
        "dashboard_rows": len(dashboard_rows),
        "history_rows_added": len(history_rows),
        "history_rows_reconciled": history_reconciled,
        "successful_series": sorted(results_by_series),
        "latest_fx": latest_fx,
        "quality_report": str(settings.output_data_quality_json),
    }


def _dict_rows_to_values(rows: list[dict]) -> list[list[object]]:
    if not rows:
        return []
    headers = list(dict.fromkeys(key for row in rows for key in row.keys()))
    return [headers] + [[row.get(h, "") for h in headers] for row in rows]
