from __future__ import annotations

import warnings

import numpy as np
from statsmodels.tsa.arima.model import ARIMA
from statsmodels.tsa.holtwinters import ExponentialSmoothing
from statsmodels.tools.sm_exceptions import ConvergenceWarning

MODEL_NAMES = ("Naive", "Log-ETS-Damped", "Log-ARIMA(1,1,1)")


def forecast_naive(train: np.ndarray, horizon: int) -> np.ndarray:
    return np.repeat(float(train[-1]), horizon)


def forecast_log_ets_damped(train: np.ndarray, horizon: int) -> np.ndarray:
    log_y = np.log(np.asarray(train, dtype=float))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", ConvergenceWarning)
        warnings.simplefilter("ignore", RuntimeWarning)
        warnings.simplefilter("ignore", UserWarning)
        fit = ExponentialSmoothing(
            log_y,
            trend="add",
            damped_trend=True,
            seasonal=None,
            initialization_method="estimated",
        ).fit(optimized=True, use_brute=True)
    return np.exp(np.asarray(fit.forecast(horizon), dtype=float))


def forecast_log_arima(train: np.ndarray, horizon: int) -> np.ndarray:
    log_y = np.log(np.asarray(train, dtype=float))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", ConvergenceWarning)
        warnings.simplefilter("ignore", RuntimeWarning)
        warnings.simplefilter("ignore", UserWarning)
        fit = ARIMA(
            log_y,
            order=(1, 1, 1),
            enforce_stationarity=True,
            enforce_invertibility=True,
        ).fit()
    return np.exp(np.asarray(fit.forecast(horizon), dtype=float))


FORECASTERS = {
    "Naive": forecast_naive,
    "Log-ETS-Damped": forecast_log_ets_damped,
    "Log-ARIMA(1,1,1)": forecast_log_arima,
}


def safe_forecast(model_name: str, train: np.ndarray, horizon: int) -> tuple[np.ndarray, str, str | None]:
    """Forecast with a safe Naive fallback if the candidate model fails."""
    try:
        forecast = FORECASTERS[model_name](train, horizon)
        if not np.all(np.isfinite(forecast)) or np.any(forecast <= 0):
            raise ValueError("Model produced non-finite or non-positive forecasts.")
        return forecast, model_name, None
    except Exception as exc:
        fallback = forecast_naive(train, horizon)
        return fallback, "Naive", f"{model_name} failed: {exc}"
