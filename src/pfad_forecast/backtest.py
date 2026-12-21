from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Callable

import numpy as np


@dataclass(frozen=True)
class BacktestResult:
    model: str
    horizon: int
    folds: int
    mae: float
    rmse: float
    mape: float
    smape: float
    coverage_low: float
    coverage_high: float
    abs_endpoint_error_q: float
    validation_strength: str


def _metrics(actual: np.ndarray, predicted: np.ndarray) -> tuple[float, float, float, float]:
    err = actual - predicted
    mae = float(np.mean(np.abs(err)))
    rmse = float(np.sqrt(np.mean(err**2)))
    mape = float(np.mean(np.abs(err / actual)) * 100)
    smape = float(np.mean(2 * np.abs(err) / (np.abs(actual) + np.abs(predicted))) * 100)
    return mae, rmse, mape, smape


def rolling_backtest(
    y: np.ndarray,
    model_name: str,
    forecast_fn: Callable[[np.ndarray, int], np.ndarray],
    horizon: int,
    min_train: int,
    step: int,
    interval_level: float,
) -> BacktestResult:
    origins = list(range(min_train, len(y) - horizon + 1, step))
    if not origins:
        raise ValueError(f"Not enough observations for horizon={horizon} with min_train={min_train}.")

    all_actual: list[float] = []
    all_pred: list[float] = []
    endpoint_pct_errors: list[float] = []
    fold_metrics: list[tuple[float, float, float, float]] = []

    for origin in origins:
        train = y[:origin]
        actual = y[origin : origin + horizon]
        predicted = forecast_fn(train, horizon)
        fold_metrics.append(_metrics(actual, predicted))
        all_actual.extend(actual.tolist())
        all_pred.extend(predicted.tolist())
        endpoint_pct_errors.append(float((actual[-1] - predicted[-1]) / predicted[-1]))

    actual_arr = np.asarray(all_actual)
    pred_arr = np.asarray(all_pred)
    mae, rmse, mape, smape = _metrics(actual_arr, pred_arr)

    alpha = 1.0 - interval_level
    low_q, high_q = alpha / 2.0, 1.0 - alpha / 2.0
    ep = np.asarray(endpoint_pct_errors)
    low = float(np.quantile(ep, low_q) * 100)
    high = float(np.quantile(ep, high_q) * 100)
    abs_endpoint_error_q = float(np.quantile(np.abs(ep), interval_level) * 100)

    if len(origins) >= 50:
        strength = "Good"
    elif len(origins) >= 20:
        strength = "Moderate"
    else:
        strength = "Limited"

    return BacktestResult(
        model=model_name,
        horizon=horizon,
        folds=len(origins),
        mae=mae,
        rmse=rmse,
        mape=mape,
        smape=smape,
        coverage_low=low,
        coverage_high=high,
        abs_endpoint_error_q=abs_endpoint_error_q,
        validation_strength=strength,
    )


def select_champion(results: list[BacktestResult], relative_improvement_tolerance: float = 0.0025) -> dict[int, BacktestResult]:
    by_horizon: dict[int, list[BacktestResult]] = {}
    for r in results:
        by_horizon.setdefault(r.horizon, []).append(r)

    champions: dict[int, BacktestResult] = {}
    complexity = {"Naive": 0, "Log-ETS-Damped": 1, "Log-ARIMA(1,1,1)": 2}
    for horizon, candidates in by_horizon.items():
        ranked = sorted(candidates, key=lambda r: (r.mape, r.rmse, r.mae))
        strict_best = ranked[0]
        simplest = min(candidates, key=lambda r: complexity.get(r.model, 99))
        relative_gain = (simplest.mape - strict_best.mape) / simplest.mape if simplest.mape else 0.0
        champions[horizon] = strict_best if relative_gain > relative_improvement_tolerance else simplest
    return champions
