"""Match published agency rates using the invoice's local time and plaza IDs."""

from collections import defaultdict
from datetime import date, time
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from ingestion.verification import direction


DEFAULT_RATE_TABLE = Path(__file__).with_name("official_agency_rates.json")


def _code(value):
    code = str(value or "").strip().upper()
    return code if code != "-" else ""


class OfficialRates:
    def __init__(self, catalog):
        if catalog.get("schema_version") != 1:
            raise ValueError("Unsupported official rate table schema")
        self.sources = catalog["sources"]
        self.index = defaultdict(list)
        for row in catalog["rates"]:
            source = self.sources[row["source"]]
            start, end = date.fromisoformat(source["from"]), date.fromisoformat(source["until"])
            if start >= end or not source["url"].startswith("https://") or source["currency"] != "USD":
                raise ValueError(f"Invalid published rate source: {row['source']}")
            zone = ZoneInfo(source["timezone"])
            window = tuple(time.fromisoformat(value) for value in row["hours"]) if "hours" in row else None
            if window and (len(window) != 2 or window[0] == window[1]):
                raise ValueError(f"Invalid time window: {row['source']}")
            amounts = {}
            for axle, methods in row["axles"].items():
                if not axle.isdecimal() or int(axle) < 2:
                    raise ValueError(f"Invalid axle count: {axle}")
                amounts[axle] = {}
                for method, value in methods.items():
                    try:
                        amount = Decimal(str(value))
                    except InvalidOperation as error:
                        raise ValueError(f"Invalid published rate: {value}") from error
                    if method not in ("tag", "plate") or not amount.is_finite() or amount < 0 or amount != amount.quantize(Decimal("0.01")):
                        raise ValueError(f"Invalid published rate: {method} {value}")
                    amounts[axle][method] = amount
            for plaza in row["plazas"]:
                if not _code(plaza):
                    raise ValueError(f"Missing published plaza code: {row['source']}")
                self.index[(_code(source["agency"]), _code(plaza))].append(
                    (row, zone, start, end, window, amounts))

    def compare(self, invoice, stamp, billed, decision, linked, billing_method):
        if billed is None or billed < 0 or stamp is None:
            return {"official_rate_status": "not_applicable"}
        agency = _code(invoice.get("agency"))
        entry, exit = _code(invoice.get("entry_plaza")), _code(invoice.get("exit_plaza"))
        side = "exit" if exit else "entry"
        travel_direction = direction(invoice.get(f"{side}_direction"), exit or entry)
        axle = re.fullmatch(r"(\d+)AxlesTruck", decision.get("class_used") or "")
        matches = []
        for row, zone, start, end, window, amounts in self.index.get((agency, exit or entry), ()):
            if (exit and entry and not row.get("entry_plaza")) or (row.get("entry_plaza") and _code(row["entry_plaza"]) != entry):
                continue
            if row.get("direction") and travel_direction and row["direction"] != travel_direction:
                continue
            local = stamp.astimezone(zone)
            if not start <= local.date() < end:
                continue
            if window:
                first, last = window
                clock = local.time()
                if not (first <= clock < last if first < last else clock >= first or clock < last):
                    continue
            matches.append((row, amounts.get(axle[1], {}) if axle else {}))
        if not matches:
            return {"official_rate_status": "no_applicable_schedule"}
        candidates = {method: {amounts[method] for _, amounts in matches if method in amounts} for method in ("tag", "plate")}
        urls = sorted({self.sources[row["source"]]["url"] for row, _ in matches})
        result = {"official_rate_sources": " | ".join(urls), "official_rate_class": decision.get("class_used")}
        for method, values in candidates.items():
            if len(values) == 1:
                result[f"official_{method}_rate"] = next(iter(values))
        amount = result.get(f"official_{billing_method}_rate")
        if amount is not None:
            result.update(official_rate=amount, official_rate_delta=billed - amount)
        if not linked:
            status = "passage_unverified"
        elif not axle or decision.get("class_source") != "fleet":
            status = "class_unverified"
        elif billing_method not in ("tag", "plate"):
            status = "billing_unverified"
        elif len(candidates[billing_method]) > 1:
            status = "ambiguous_published_rate"
        elif amount is None:
            status = "rate_unavailable_for_class_or_method"
        elif all(row.get("reference_only") or billing_method in row.get("reference_methods", ())
                 or (row.get("direction") and not travel_direction)
                 for row, rates in matches if billing_method in rates):
            status = "rate_conditions_unverified"
        else:
            status = "verified_match" if billed == amount else "verified_difference"
        return dict(result, official_rate_status=status)


def load_official_rates(path=DEFAULT_RATE_TABLE):
    return OfficialRates(json.loads(Path(path).read_text(encoding="utf-8")))
