from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import sys
import traceback
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from pfad_forecast.config import Settings
from pfad_forecast.engine import run
from pfad_forecast.google_sheets import append_run_log, open_book, update_run_log

RUN_LOG_HEADERS = [
    "Run_ID", "Trigger", "Started_At_IST", "Finished_At_IST", "Status",
    "Source_Type", "Source_Worksheet", "Source_Last_Data_Date",
    "Series_Configured", "Series_Succeeded", "Series_Failed", "Forecast_Rows",
    "Dashboard_Rows", "History_Rows_Added", "History_Rows_Reconciled",
    "Duration_Seconds", "Runner", "GitHub_Run_URL", "Error_Message", "Error_Detail",
]


def now_ist() -> str:
    return datetime.now(ZoneInfo("Asia/Kolkata")).replace(microsecond=0).isoformat()


def now_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def configure_logging(settings: Settings) -> logging.Logger:
    settings.log_file.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("pfad_forecast")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")
    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(formatter)
    file_handler = logging.FileHandler(settings.log_file, encoding="utf-8")
    file_handler.setFormatter(formatter)
    logger.addHandler(stream)
    logger.addHandler(file_handler)
    return logger


def build_run_log_row(
    run_id: str, trigger: str, started_at: str, status: str, settings: Settings,
    *, finished_at: str = "", result: dict | None = None, duration: float = 0,
    error_message: str = "", error_detail: str = "",
) -> list[object]:
    result = result or {}
    return [
        run_id, trigger, started_at, finished_at, status,
        settings.source_type,
        settings.google_worksheet if settings.source_type == "google_sheet" else str(settings.source_path),
        result.get("source_last_data_date", ""),
        result.get("series_configured", len(settings.series_specs)),
        result.get("series_succeeded", ""),
        result.get("series_failed", ""),
        result.get("forecast_rows", ""),
        result.get("dashboard_rows", ""),
        result.get("history_rows_added", ""),
        result.get("history_rows_reconciled", ""),
        round(duration, 2),
        "GitHub Actions" if os.getenv("GITHUB_ACTIONS") == "true" else "Local",
        _github_run_url(),
        error_message[:1000],
        error_detail[-4000:],
    ]


def _github_run_url() -> str:
    server = os.getenv("GITHUB_SERVER_URL", "").rstrip("/")
    repository = os.getenv("GITHUB_REPOSITORY", "")
    run_id = os.getenv("GITHUB_RUN_ID", "")
    return f"{server}/{repository}/actions/runs/{run_id}" if server and repository and run_id else ""


def write_github_summary(row: list[object]) -> None:
    summary_path = os.getenv("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    headers = RUN_LOG_HEADERS
    values = dict(zip(headers, row))
    with open(summary_path, "a", encoding="utf-8") as f:
        f.write(f"## Commodity Forecast Engine — {values['Status']}\n\n")
        f.write(f"- **Run ID:** `{values['Run_ID']}`\n")
        f.write(f"- **Trigger:** {values['Trigger']}\n")
        f.write(f"- **Started (IST):** {values['Started_At_IST']}\n")
        f.write(f"- **Finished (IST):** {values['Finished_At_IST']}\n")
        f.write(f"- **Source last date:** {values['Source_Last_Data_Date']}\n")
        f.write(f"- **Series:** {values['Series_Succeeded']} succeeded / {values['Series_Failed']} failed\n")
        f.write(f"- **Forecast rows:** {values['Forecast_Rows']}\n")
        if values['Error_Message']:
            f.write(f"\n**Error:** {values['Error_Message']}\n")


def append_local_run_log(settings: Settings, row: list[object]) -> None:
    settings.output_run_log_csv.parent.mkdir(parents=True, exist_ok=True)
    exists = settings.output_run_log_csv.exists() and settings.output_run_log_csv.stat().st_size > 0
    with settings.output_run_log_csv.open("a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if not exists:
            writer.writerow(RUN_LOG_HEADERS)
        writer.writerow(row)


def update_local_run_log(settings: Settings, run_id: str, final_row: list[object]) -> None:
    path = settings.output_run_log_csv
    if not path.exists():
        append_local_run_log(settings, final_row)
        return
    with path.open("r", newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        records = list(reader)
    replacement = dict(zip(RUN_LOG_HEADERS, final_row))
    found = False
    for record in records:
        if record.get("Run_ID") == run_id:
            record.update(replacement)
            found = True
            break
    if not found:
        records.append(replacement)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=RUN_LOG_HEADERS)
        writer.writeheader()
        writer.writerows(records)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the commodity statistical forecasting engine.")
    parser.add_argument("--trigger", choices=["manual", "scheduled"], default="manual", help="Run origin recorded in the logs.")
    parser.add_argument("--source", choices=["csv", "google_sheet"], help="Override SOURCE_TYPE from .env.")
    parser.add_argument("--series", help="Optional comma-separated series names; by default all configured series run.")
    args = parser.parse_args()

    settings = Settings()
    if args.source:
        settings = replace(settings, source_type=args.source)
    logger = configure_logging(settings)
    run_id = str(uuid.uuid4())
    started_at = now_ist()
    started_clock = datetime.now(timezone.utc)
    logger.info("Starting run_id=%s trigger=%s source=%s", run_id, args.trigger, settings.source_type)
    local_running_row = build_run_log_row(run_id, args.trigger, started_at, "RUNNING", settings)
    try:
        append_local_run_log(settings, local_running_row)
    except Exception:
        logger.exception("Could not create initial local run-log row")

    book = None
    cloud_log_row = None
    cloud_log_sheet_row = None
    result = None
    status = "FAILED"
    error_message = ""
    error_detail = ""

    if settings.source_type == "google_sheet":
        try:
            book = open_book(settings)
            cloud_log_row = build_run_log_row(run_id, args.trigger, started_at, "RUNNING", settings)
            cloud_log_sheet_row = append_run_log(book, settings.google_output_runlog_worksheet, RUN_LOG_HEADERS, cloud_log_row)
            logger.info("Run_Log worksheet updated: row %s", cloud_log_sheet_row)
        except Exception as exc:
            logger.exception("Could not open Google Sheet or create initial Run_Log row")
            error_message = f"Google Sheets connection/log initialisation failed: {type(exc).__name__}: {exc}"
            error_detail = traceback.format_exc()

    try:
        if error_message:
            raise RuntimeError(error_message)
        selected_series = [x.strip() for x in args.series.split(",") if x.strip()] if args.series else None
        result = run(settings, run_id=run_id, trigger=args.trigger, book=book, selected_series=selected_series)
        if result.get("series_failed", 0):
            status = "PARTIAL_SUCCESS"
            error_message = "; ".join(f"{x['Series']}: {x['Error']}" for x in result.get("series_errors", []))
            error_detail = json.dumps(result.get("series_errors", []), ensure_ascii=False, indent=2)
        else:
            status = "SUCCESS"
        logger.info("Forecast run finished with status=%s", status)
        logger.info("Results: %s", json.dumps(result, default=str, ensure_ascii=False))
    except Exception as exc:
        status = "FAILED"
        if not error_message:
            error_message = f"{type(exc).__name__}: {exc}"
        error_detail = traceback.format_exc()
        logger.exception("Forecast run failed: %s", error_message)
    finally:
        finished_at = now_ist()
        duration = (datetime.now(timezone.utc) - started_clock).total_seconds()
        final_row = build_run_log_row(
            run_id, args.trigger, started_at, status, settings,
            finished_at=finished_at, result=result, duration=duration,
            error_message=error_message, error_detail=error_detail,
        )
        try:
            update_local_run_log(settings, run_id, final_row)
        except Exception:
            logger.exception("Could not update local run_log.csv with final status")
        if book is not None and cloud_log_sheet_row is not None:
            try:
                update_run_log(book, settings.google_output_runlog_worksheet, cloud_log_sheet_row, final_row)
                logger.info("Run_Log updated to %s", status)
            except Exception:
                logger.exception("Could not update final status in Google Run_Log worksheet")
        write_github_summary(final_row)
        logger.info("Run completed at %s IST; status=%s; duration=%.2fs", finished_at, status, duration)

    return 0 if status == "SUCCESS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
