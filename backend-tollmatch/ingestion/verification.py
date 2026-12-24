import json
from datetime import datetime
from pathlib import Path
import re

from ingestion.identifiers import identifier


DIRECTIONS = {
    "n": "NB", "nb": "NB", "north": "NB", "northbound": "NB",
    "s": "SB", "sb": "SB", "south": "SB", "southbound": "SB",
    "e": "EB", "eb": "EB", "east": "EB", "eastbound": "EB",
    "w": "WB", "wb": "WB", "west": "WB", "westbound": "WB",
}


def direction(value, code=None):
    if value:
        return DIRECTIONS.get(value.casefold().replace(" ", ""), value.upper())
    trailing = re.search(r"(NB|SB|EB|WB)(?:-\d+)?$", code or "", re.IGNORECASE)
    return trailing[1].upper() if trailing and re.search(r"\d", code) else ""


def plaza_key(agency, code, travel_direction=None):
    agency, code = identifier(agency), identifier(code)
    return (agency.upper(), code.upper(), direction(travel_direction, code)) if agency and code else None


def load_evidence(path=None):
    reference = Path(__file__).with_name("october_plaza_crosswalk.json")
    records = json.loads(reference.read_text(encoding="utf-8"))
    if path:
        extra = json.loads(Path(path).read_text(encoding="utf-8"))
        for section, values in extra.items():
            records.setdefault(section, []).extend(values)
    plazas = {}
    for record in records.get("plazas", []):
        key = plaza_key(record["agency"], record["invoice_plaza_code"], record.get("direction"))
        if not key:
            raise ValueError("Plaza evidence requires an agency and an invoice plaza code")
        if record.get("verified") and (not record.get("provider_toll_id") or not record.get("source")):
            raise ValueError(f"Verified plaza {key} requires a provider toll ID and an evidence source")
        previous = plazas.get(key)
        if previous and previous.get("verified") and previous != record:
            raise ValueError(f"Conflicting evidence for plaza {key}")
        plazas[key] = record
    billing = {}
    for record in records.get("billing", []):
        key = (record["agency"].strip().upper(), identifier(record["transaction_id"]))
        if record.get("verified"):
            if not record.get("source") or record.get("billing_method") not in ("tag", "plate"):
                raise ValueError(f"Verified transaction {key} requires a billing method and an evidence source")
            if key in billing and billing[key] != record:
                raise ValueError(f"Conflicting billing evidence for transaction {key}")
            billing[key] = record
    transponders = []
    for record in records.get("transponders", []):
        if not record.get("verified"):
            continue
        if not all(record.get(key) for key in ("unit", "tag_no", "agencies", "valid_from", "source")):
            raise ValueError("Verified tag eligibility requires unit, tag, eligible agencies, start date and source")
        start = datetime.fromisoformat(record["valid_from"])
        end = datetime.fromisoformat(record["valid_to"]) if record.get("valid_to") else None
        if start.utcoffset() is None or (end is not None and (end.utcoffset() is None or end <= start)):
            raise ValueError("Verified tag eligibility requires an ordered interval with explicit timezone offsets")
        transponders.append(record)
    return plazas, billing, transponders
