from __future__ import annotations

from typing import Sequence


def open_book(settings):
    import gspread
    if not settings.google_sheet_url:
        raise ValueError("GOOGLE_SHEET_URL is empty.")
    if not settings.google_service_account_file.exists():
        raise FileNotFoundError(f"Google service-account JSON not found: {settings.google_service_account_file}")
    return gspread.service_account(filename=str(settings.google_service_account_file)).open_by_url(settings.google_sheet_url)


def get_or_create_worksheet(book, title: str, rows: int = 1000, cols: int = 30):
    import gspread
    try:
        ws = book.worksheet(title)
    except gspread.WorksheetNotFound:
        ws = book.add_worksheet(title=title, rows=max(100, rows), cols=max(10, cols))
    return ws


def replace_worksheet(book, title: str, values: Sequence[Sequence[object]]) -> None:
    ws = get_or_create_worksheet(book, title, rows=max(100, len(values) + 10), cols=max(20, len(values[0]) if values else 20))
    ws.clear()
    if not values:
        return
    ws.resize(rows=max(100, len(values) + 10), cols=max(20, len(values[0])))
    # gspread v6: values first, range second.
    ws.update(values, "A1", value_input_option="USER_ENTERED")


def ensure_header(book, title: str, headers: Sequence[str]):
    ws = get_or_create_worksheet(book, title, rows=1000, cols=max(20, len(headers)))
    current = ws.row_values(1)
    if not current:
        ws.update([list(headers)], "A1", value_input_option="RAW")
    elif current != list(headers):
        raise ValueError(
            f"Worksheet {title!r} already exists but has a different header. "
            "Back it up and rename it before running the new engine; the engine will not silently rewrite an audit sheet."
        )
    return ws


def append_rows(book, title: str, headers: Sequence[str], rows: Sequence[Sequence[object]], chunk_size: int = 400) -> int:
    ws = ensure_header(book, title, headers)
    if not rows:
        return 0
    count = 0
    for i in range(0, len(rows), chunk_size):
        chunk = [list(row) for row in rows[i : i + chunk_size]]
        ws.append_rows(chunk, value_input_option="USER_ENTERED", insert_data_option="INSERT_ROWS")
        count += len(chunk)
    return count


def append_run_log(book, title: str, headers: Sequence[str], row: Sequence[object]) -> int:
    ws = ensure_header(book, title, headers)
    next_row = len(ws.get_all_values()) + 1
    ws.append_row(list(row), value_input_option="USER_ENTERED", insert_data_option="INSERT_ROWS")
    return next_row


def update_run_log(book, title: str, row_number: int, row: Sequence[object]) -> None:
    ws = book.worksheet(title)
    end_col = _column_letter(len(row))
    ws.update([list(row)], f"A{row_number}:{end_col}{row_number}", value_input_option="USER_ENTERED")


def _column_letter(number: int) -> str:
    result = ""
    while number:
        number, rem = divmod(number - 1, 26)
        result = chr(65 + rem) + result
    return result


def reconcile_history_sheet(book, title: str, headers: Sequence[str], observations_by_series: dict, as_of_date: str, specs) -> int:
    """Fill actuals into pending forecast-history endpoint rows without deleting forecasts."""
    ws = ensure_header(book, title, headers)
    values = ws.get_all_values()
    if len(values) <= 1:
        return 0
    index = {name: i for i, name in enumerate(values[0])}
    spec_lookup = {spec.name: spec for spec in specs}
    required = ["Series_Key", "Target_Observation_Index", "Currency", "Forecast_Price", "Realization_Status"]
    if any(name not in index for name in required):
        raise ValueError(f"Forecast_History is missing required columns: {required}")

    updates = []
    from gspread.utils import rowcol_to_a1
    for sheet_row, raw in enumerate(values[1:], start=2):
        row = raw + [""] * max(0, len(values[0]) - len(raw))
        if row[index["Realization_Status"]] == "REALIZED":
            continue
        series_key = row[index["Series_Key"]]
        observations = observations_by_series.get(series_key, [])
        try:
            target_index = int(float(row[index["Target_Observation_Index"]]))
            forecast_price = float(row[index["Forecast_Price"]])
        except (ValueError, TypeError):
            continue
        if target_index < 0 or target_index >= len(observations):
            continue
        obs = observations[target_index]
        actual = _convert_actual(spec_lookup.get(series_key), row[index["Currency"]], obs)
        if actual is None:
            continue
        abs_error = abs(actual - forecast_price)
        ape = abs_error / abs(actual) * 100.0 if actual else None
        fields = [
            obs.date.isoformat(), round(actual, 6), round(abs_error, 6), round(ape, 6) if ape is not None else "",
            "REALIZED", as_of_date,
        ]
        start = index["Realized_Date"] + 1
        end = index["Realized_As_Of_Date"] + 1
        updates.append({"range": f"{rowcol_to_a1(sheet_row, start)}:{rowcol_to_a1(sheet_row, end)}", "values": [fields]})
    for i in range(0, len(updates), 400):
        ws.batch_update(updates[i : i + 400], value_input_option="USER_ENTERED")
    return len(updates)


def _convert_actual(spec, currency: str, obs) -> float | None:
    # The actual observations carry their same-date USD/INR rate.
    if spec is None:
        return None
    if spec.quote_currency == "FX":
        return obs.price if currency == "INR per USD" else None
    if currency == "USD/MT":
        if spec.quote_currency == "USD":
            return obs.price
        return obs.price / obs.fx if obs.fx else None
    if currency == "INR/MT":
        if spec.quote_currency == "INR":
            return obs.price
        return obs.price * obs.fx if obs.fx else None
    return None
