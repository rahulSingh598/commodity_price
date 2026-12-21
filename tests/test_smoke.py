from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from pfad_forecast.config import SeriesSpec, Settings
from pfad_forecast.data import load_all_series, parse_date
from pfad_forecast.engine import _currency_price, _spread_for_horizon
from pfad_forecast.backtest import BacktestResult
from pfad_forecast.models import forecast_naive


def test_load_all_configured_series():
    settings = Settings(source_type="csv", source_path=ROOT / "sample_data/current_daily_data.csv")
    series, quality = load_all_series(settings)
    assert set(series) == {
        "PFAD", "Soyabean", "Sunflower CNF - Russia", "Sunflower CNF - Argentina",
        "CPO", "Castor Oil - Sunvin", "USD/INR",
    }
    assert len(series["PFAD"]) == 419
    assert series["PFAD"][-1].date.isoformat() == "2026-11-23"
    assert series["PFAD"][-1].price == 935
    assert series["USD/INR"][-1].price == 92.8
    assert len(series["Castor Oil - Sunvin"]) == 279
    assert series["Castor Oil - Sunvin"][-1].price == 161500
    assert quality["series"]["Castor Oil - Sunvin"]["source_column"] == "Castor Oil Sunvin- Rs/MT"


def test_date_parser():
    assert parse_date("April 1, 2025").isoformat() == "2025-04-01"
    assert parse_date("2026-11-23").isoformat() == "2026-11-23"


def test_native_currency_conversion():
    usd_spec = SeriesSpec("PFAD", "PFAD (CNF $)", "USD")
    inr_spec = SeriesSpec("Castor Oil - Sunvin", "Castor Oil Sunvin- Rs/MT", "INR")
    assert _currency_price(usd_spec, 100.0, "INR/MT", 90.0) == 9000.0
    assert _currency_price(inr_spec, 9000.0, "USD/MT", 90.0) == 100.0
    assert _currency_price(usd_spec, 100.0, "USD/MT", 90.0) == 100.0
    assert _currency_price(inr_spec, 9000.0, "INR/MT", 90.0) == 9000.0


def test_short_series_horizon_uses_explicit_proxy():
    shorter = BacktestResult(
        model="Naive", horizon=130, folds=6, mae=100, rmse=120, mape=6, smape=6,
        coverage_low=-5, coverage_high=5, abs_endpoint_error_q=8, validation_strength="Limited",
    )
    spread, validation, source = _spread_for_horizon(252, None, [shorter])
    assert spread > 8
    assert validation.startswith("Insufficient")
    assert "Proxy from 6 Months" in source


def test_naive():
    import numpy as np
    pred = forecast_naive(np.array([100.0, 101.0]), 3)
    assert pred.tolist() == [101.0, 101.0, 101.0]


def test_forecast_history_reconciliation_updates_actual_in_place(tmp_path):
    import csv
    from pfad_forecast.engine import HISTORY_HEADERS, _reconcile_history_csv

    settings = Settings(source_type="csv", source_path=ROOT / "sample_data/current_daily_data.csv")
    series, _ = load_all_series(settings)
    history_path = tmp_path / "forecast_history.csv"
    row = {name: "" for name in HISTORY_HEADERS}
    row.update({
        "Run_ID": "test-run", "Series_Key": "PFAD", "Currency": "USD/MT",
        "Target_Observation_Index": len(series["PFAD"]) - 1,
        "Forecast_Price": 900, "Realization_Status": "PENDING",
    })
    with history_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=HISTORY_HEADERS)
        writer.writeheader()
        writer.writerow(row)

    updated = _reconcile_history_csv(history_path, settings.series_specs, series, "2026-11-23")
    with history_path.open(encoding="utf-8-sig", newline="") as f:
        reconciled = next(csv.DictReader(f))
    assert updated == 1
    assert reconciled["Realization_Status"] == "REALIZED"
    assert reconciled["Realized_Date"] == "2026-11-23"
    assert float(reconciled["Realized_Price"]) == 935


def test_local_run_log_running_row_is_updated(tmp_path):
    from dataclasses import replace
    from run_forecast import RUN_LOG_HEADERS, append_local_run_log, build_run_log_row, update_local_run_log

    settings = replace(Settings(), output_run_log_csv=tmp_path / "run_log.csv")
    running = build_run_log_row("test-run", "manual", "2026-11-25T10:00:00+05:30", "RUNNING", settings)
    append_local_run_log(settings, running)
    finished = build_run_log_row(
        "test-run", "manual", "2026-11-25T10:00:00+05:30", "SUCCESS", settings,
        finished_at="2026-11-25T10:01:00+05:30", duration=60,
    )
    update_local_run_log(settings, "test-run", finished)
    import csv
    with settings.output_run_log_csv.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 1
    assert rows[0]["Status"] == "SUCCESS"
    assert rows[0]["Finished_At_IST"] == "2026-11-25T10:01:00+05:30"
