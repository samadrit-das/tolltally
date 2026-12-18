#!/usr/bin/env python3
"""Compare minimum tolls in connected per-vehicle activity windows."""
import argparse
import csv
import json
import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

from reconcile_tolls import amount, instant


def spreadsheet_rows(path):
    with ZipFile(path) as archive:
        namespace = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
        strings = ["".join(cell.itertext()) for cell in
                   ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))]
        sheet = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))
        headers = None
        for row in sheet.find(namespace + "sheetData"):
            cells = {}
            for cell in row:
                value = cell.findtext(namespace + "v")
                if value is not None:
                    column = cell.attrib["r"].rstrip("0123456789")
                    cells[column] = strings[int(value)] if cell.get("t") == "s" else value
            if headers is None:
                headers = cells
            elif cells:
                yield {headers[key]: value for key, value in cells.items() if key in headers}


def load(path):
    if path == "-":
        return json.load(sys.stdin)
    path = Path(path)
    if path.suffix.lower() == ".xlsx":
        return list(spreadsheet_rows(path))
    with path.open(encoding="utf-8-sig", newline="") as handle:
        if path.suffix.lower() == ".json":
            return json.load(handle)
        return list(csv.DictReader(handle))


def activities(reference, application):
    vehicles = defaultdict(list)
    for source, rows in enumerate((reference, application)):
        for row in rows:
            if source and row.get("status") == "superseded":
                continue
            if source:
                vehicle, start, end = (row[key] for key in ("vehicle_id", "start_time", "end_time"))
                price = amount(row.get("minimum_toll_cost"))
                if "minimum_toll_cost" not in row:
                    price = amount(row.get("comparable_minimum_toll"))
            else:
                vehicle, start, end = (row[key] for key in ("Unit ID", "Trip start time", "Trip end time"))
                price = amount(row.get("Min toll"))
            start, end = (instant(str(value), "UTC" if source else "America/Chicago") for value in (start, end))
            if end < start:
                raise ValueError(f"Invalid activity interval for {vehicle}")
            vehicles[str(vehicle)].append((start, end, source, price))
    return vehicles


def connected_windows(vehicles):
    for vehicle, intervals in sorted(vehicles.items()):
        window = None
        for start, end, source, price in sorted(intervals, key=lambda row: row[:3]):
            if window is None or start > window["end"]:
                if window is not None:
                    yield window
                window = dict(vehicle=vehicle, start=start, end=end, totals=[Decimal(0), Decimal(0)],
                              rows=[0, 0], unknown=[0, 0])
            window["end"] = max(window["end"], end)
            window["rows"][source] += 1
            if price is None:
                window["unknown"][source] += 1
            else:
                window["totals"][source] += price
        if window is not None:
            yield window


def compare(reference, application, watch_amounts):
    windows = list(connected_windows(activities(reference, application)))
    ref, app = (sum((window["totals"][i] for window in windows), Decimal(0)) for i in (0, 1))
    def difference(window):
        return window["totals"][1] - window["totals"][0]

    comparable = [window for window in windows if not any(window["unknown"])]
    toll_activity = [window for window in windows if any(window["totals"])]
    return dict(
        reference_minimum=ref, application_minimum=app, total_gap=abs(app - ref),
        application_minus_reference=app - ref, windows=len(windows),
        exact_windows=sum(difference(window) == 0 for window in windows),
        windows_over_50_cents=sum(abs(difference(window)) > Decimal("0.50") for window in windows),
        windows_with_unknown_minimum=len(windows) - len(comparable),
        comparable_windows_over_50_cents=sum(abs(difference(window)) > Decimal("0.50") for window in comparable),
        toll_activity_windows=len(toll_activity),
        exact_toll_activity_windows=sum(difference(window) == 0 for window in toll_activity),
        application_rows_without_minimum=sum(window["unknown"][1] for window in windows),
        watched_windows=[dict(window, difference=difference(window)) for window in windows
                         if abs(difference(window)) in watch_amounts],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", required=True)
    parser.add_argument("--application", required=True, help="CSV or JSON, or - for JSON on stdin")
    parser.add_argument("--watch-amount", type=Decimal, action="append", default=[])
    args = parser.parse_args()
    print(json.dumps(compare(load(args.reference), load(args.application), set(args.watch_amount)),
                     indent=2, default=str))


if __name__ == "__main__":
    main()
