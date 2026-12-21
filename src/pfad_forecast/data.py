from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Iterable, Mapping

from .config import SeriesSpec


def clean_header(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip())


def parse_number(value: object) -> float | None:
    if value is None:
        return None
    text = str(value).strip().replace(",", "")
    if text in {"", "-", "—", "–", "nan", "None", "null"}:
        return None
    try:
        result = float(text)
    except (TypeError, ValueError):
        return None
    return result if result > 0 else None


def parse_date(value: object) -> date | None:
    if value is None or str(value).strip() == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    formats = (
        "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d",
        "%B %d, %Y", "%b %d, %Y", "%d-%b-%Y", "%d %b %Y", "%d-%b-%y",
        "%d %B %Y", "%m-%d-%Y",
    )
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    # ISO date-time strings are common when reading Sheets API values.
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError as exc:
        raise ValueError(f"Cannot parse date: {value!r}") from exc


@dataclass(frozen=True)
class Observation:
    date: date
    price: float
    fx: float | None


def _validate_observations(rows: Iterable[Observation], series_name: str) -> list[Observation]:
    result = sorted(rows, key=lambda x: x.date)
    if not result:
        raise ValueError(f"No valid price observations found for {series_name!r}.")
    dates = [x.date for x in result]
    if len(set(dates)) != len(dates):
        duplicates = sorted({d.isoformat() for d in dates if dates.count(d) > 1})
        raise ValueError(f"Duplicate dates found for {series_name!r}: {duplicates[:10]}")
    return result


def _read_csv_rows(path: Path) -> tuple[list[str], list[dict[str, object]]]:
    if not path.exists():
        raise FileNotFoundError(f"Input CSV was not found: {path}")
    with path.open("r", newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            raise ValueError("CSV has no header row.")
        return list(reader.fieldnames), list(reader)


def _read_google_rows(settings, book=None) -> tuple[list[str], list[dict[str, object]]]:
    try:
        import gspread
    except ImportError as exc:
        raise RuntimeError("gspread is required for Google Sheets mode. Install requirements.txt first.") from exc
    if book is None:
        book = gspread.service_account(filename=str(settings.google_service_account_file)).open_by_url(settings.google_sheet_url)
    ws = book.worksheet(settings.google_worksheet)
    values = ws.get_all_values()
    if len(values) < 2:
        raise ValueError(f"Google worksheet {settings.google_worksheet!r} has no data rows.")
    headers = values[0]
    rows: list[dict[str, object]] = []
    for values_row in values[1:]:
        padded = values_row + [""] * max(0, len(headers) - len(values_row))
        rows.append(dict(zip(headers, padded)))
    return headers, rows


def load_all_series(settings, book=None) -> tuple[dict[str, list[Observation]], dict[str, object]]:
    if settings.source_type == "csv":
        headers, rows = _read_csv_rows(settings.source_path)
    elif settings.source_type == "google_sheet":
        headers, rows = _read_google_rows(settings, book=book)
    else:
        raise ValueError("SOURCE_TYPE must be either 'csv' or 'google_sheet'.")

    header_lookup = {clean_header(h): h for h in headers}
    date_key = header_lookup.get(clean_header(settings.date_column))
    if date_key is None:
        raise ValueError(f"Missing date column {settings.date_column!r}. Found: {list(header_lookup)}")
    fx_key = header_lookup.get(clean_header(settings.fx_column))
    fx_dates: list[date] = []
    for row in rows:
        d = parse_date(row.get(date_key))
        fx = parse_number(row.get(fx_key)) if fx_key else None
        if d is not None and fx is not None:
            fx_dates.append(d)
    latest_fx_date = max(fx_dates) if fx_dates else None

    series: dict[str, list[Observation]] = {}
    quality: dict[str, object] = {
        "source_type": settings.source_type,
        "source_worksheet": settings.google_worksheet if settings.source_type == "google_sheet" else str(settings.source_path),
        "input_rows": len(rows),
        "latest_fx_date": latest_fx_date.isoformat() if latest_fx_date else None,
        "series": {},
        "notes": [
            "Only positive numeric observations with valid dates are used.",
            "Blank future placeholder rows are ignored.",
            "Historical currency conversions require same-date USD/INR; missing rates are left blank.",
            "Future USD/INR conversions use the USD/INR base forecast where available; latest FX is the fallback.",
            "Forecast calendar advances Monday-Friday and does not apply a market-specific holiday calendar.",
        ],
    }

    for spec in settings.series_specs:
        column_key = header_lookup.get(clean_header(spec.source_column))
        if column_key is None:
            raise ValueError(
                f"Missing source column for {spec.name!r}: {spec.source_column!r}. "
                f"Found columns: {list(header_lookup)}"
            )
        observations: list[Observation] = []
        for row in rows:
            d = parse_date(row.get(date_key))
            price = parse_number(row.get(column_key))
            if d is None or price is None:
                continue
            fx = parse_number(row.get(fx_key)) if fx_key else None
            observations.append(Observation(d, price, fx))
        observations = _validate_observations(observations, spec.name)
        series[spec.name] = observations
        quality["series"][spec.name] = {
            "type": spec.series_type,
            "source_column": spec.source_column,
            "quote_currency": spec.quote_currency,
            "observations": len(observations),
            "first_valid_date": observations[0].date.isoformat(),
            "last_valid_date": observations[-1].date.isoformat(),
            "latest_native_price": observations[-1].price,
            "latest_same_date_usdinr": observations[-1].fx,
            "missing_same_date_fx": sum(1 for o in observations if o.fx is None),
        }

    return series, quality
