from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


# Format: Display name|quote currency=exact source column;...
# Headers are whitespace-normalised before matching, so embedded newlines in
# the original CSV/Google Sheet are supported.
DEFAULT_SERIES_COLUMNS = (
    "PFAD|USD=PFAD (CNF $);"
    "Soyabean|USD=Soyabean (CNF $);"
    "Sunflower CNF - Russia|USD=Sunflower- (CNF $) (Russia);"
    "Sunflower CNF - Argentina|USD=Sunflower - (CNF $) (Argentina);"
    "CPO|USD=CPO (CNF $);"
    "Castor Oil - Sunvin|INR=Castor Oil Sunvin- Rs/MT;"
    "USD/INR|FX=Currency USD RBI"
)


@dataclass(frozen=True)
class SeriesSpec:
    name: str
    source_column: str
    quote_currency: str  # USD, INR, or FX

    @property
    def series_type(self) -> str:
        return "FX" if self.quote_currency == "FX" else "Commodity"

    @property
    def native_unit(self) -> str:
        if self.quote_currency == "FX":
            return "INR per USD"
        return f"{self.quote_currency}/MT"


@dataclass(frozen=True)
class Settings:
    source_type: str = os.getenv("SOURCE_TYPE", "csv").strip().lower()
    source_path: Path = Path(os.getenv("SOURCE_PATH", "sample_data/current_daily_data.csv"))
    google_sheet_url: str = os.getenv("GOOGLE_SHEET_URL", "").strip()
    google_worksheet: str = os.getenv("GOOGLE_WORKSHEET", "Daily_Data").strip()
    google_service_account_file: Path = Path(os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "credentials/service_account.json"))

    google_output_forecast_worksheet: str = os.getenv("GOOGLE_FORECAST_WORKSHEET", "Forecast_Output").strip()
    google_output_model_worksheet: str = os.getenv("GOOGLE_MODEL_WORKSHEET", "Model_Performance").strip()
    google_output_dashboard_worksheet: str = os.getenv("GOOGLE_DASHBOARD_WORKSHEET", "Dashboard_Chart").strip()
    google_output_history_worksheet: str = os.getenv("GOOGLE_HISTORY_WORKSHEET", "Forecast_History").strip()
    google_output_runlog_worksheet: str = os.getenv("GOOGLE_RUNLOG_WORKSHEET", "Run_Log").strip()

    date_column: str = os.getenv("DATE_COLUMN", "Date").strip()
    fx_column: str = os.getenv("FX_COLUMN", "Currency USD RBI").strip()
    series_columns: str = os.getenv("SERIES_COLUMNS", DEFAULT_SERIES_COLUMNS).strip()

    min_train: int = int(os.getenv("MIN_TRAIN", "120"))
    backtest_step: int = int(os.getenv("BACKTEST_STEP", "5"))
    horizons: tuple[int, ...] = (65, 130, 252)  # approx. 3M / 6M / 12M observed sessions
    interval_level: float = float(os.getenv("INTERVAL_LEVEL", "0.80"))
    model_improvement_tolerance: float = float(os.getenv("MODEL_IMPROVEMENT_TOLERANCE", "0.0025"))

    output_forecast_csv: Path = Path(os.getenv("OUTPUT_FORECAST_CSV", "output/forecast_output.csv"))
    output_model_csv: Path = Path(os.getenv("OUTPUT_MODEL_CSV", "output/model_performance.csv"))
    output_dashboard_csv: Path = Path(os.getenv("OUTPUT_DASHBOARD_CSV", "output/dashboard_chart.csv"))
    output_history_csv: Path = Path(os.getenv("OUTPUT_HISTORY_CSV", "output/forecast_history.csv"))
    output_data_quality_json: Path = Path(os.getenv("OUTPUT_DATA_QUALITY_JSON", "output/data_quality_report.json"))
    output_run_log_csv: Path = Path(os.getenv("OUTPUT_RUN_LOG_CSV", "logs/run_log.csv"))
    log_file: Path = Path(os.getenv("LOG_FILE", "logs/engine.log"))

    @property
    def series_specs(self) -> list[SeriesSpec]:
        specs: list[SeriesSpec] = []
        for item in self.series_columns.split(";"):
            item = item.strip()
            if not item:
                continue
            if "=" not in item or "|" not in item.split("=", 1)[0]:
                raise ValueError(
                    "Invalid SERIES_COLUMNS entry. Expected 'Display Name|USD=Source column' "
                    "with entries separated by semicolons."
                )
            left, source_column = item.split("=", 1)
            name, quote_currency = left.rsplit("|", 1)
            quote_currency = quote_currency.strip().upper()
            if quote_currency not in {"USD", "INR", "FX"}:
                raise ValueError(f"Unsupported quote currency {quote_currency!r} for {name!r}.")
            specs.append(SeriesSpec(name.strip(), source_column.strip(), quote_currency))
        if not specs:
            raise ValueError("SERIES_COLUMNS does not contain any configured series.")
        names = [s.name for s in specs]
        if len(names) != len(set(names)):
            raise ValueError("SERIES_COLUMNS contains duplicate display names.")
        if sum(s.quote_currency == "FX" for s in specs) != 1:
            raise ValueError("Configure exactly one FX series (USD/INR).")
        return specs

    @property
    def fx_spec(self) -> SeriesSpec:
        return next(s for s in self.series_specs if s.quote_currency == "FX")
