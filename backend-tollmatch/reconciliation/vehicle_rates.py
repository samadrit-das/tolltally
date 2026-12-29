from collections import Counter, defaultdict
from decimal import Decimal
import re

from reconciliation.status_classifier import AXLE_CLASSES, event_rates, money


def axle_vote(amount, rates):
    if amount is None or any(kind not in rates or not any(rate is not None for rate in rates[kind])
                             for kind in AXLE_CLASSES):
        return None
    matches = [kind for kind in AXLE_CLASSES if any(
        rate is not None and abs(amount-rate) <= Decimal("0.01") for rate in rates[kind]
    )]
    return matches[0] if len(matches) == 1 else None


def consensus(votes, minimum):
    total = sum(votes.values())
    if not votes or total < minimum:
        return None
    kind, count = votes.most_common(1)[0]
    return kind if count * 5 >= total * 4 else None


def class_decisions(invoices, linked, alternative_rates):
    by_trip, by_unit = defaultdict(Counter), defaultdict(Counter)
    row_votes = {}
    rates = {}
    for row, (event, trip, _, _) in linked.items():
        source = trip.get("tollguru_type")
        available = dict(alternative_rates.get(event["event_id"], {}))
        if re.fullmatch(r"[2-9]AxlesTruck", source or ""):
            available.setdefault(source, event_rates(event))
        rates[row] = available
        vote = axle_vote(money(invoices[row].get("amount")), available)
        if vote:
            row_votes[row] = vote
            by_trip[trip["trip_id"]][vote] += 1
            by_unit[invoices[row]["unit"]][vote] += 1
    decisions = {}
    for row, (event, trip, _, _) in linked.items():
        trip_votes, unit_votes = by_trip[trip["trip_id"]].copy(), by_unit[invoices[row]["unit"]].copy()
        vote = row_votes.get(row)
        if vote:
            trip_votes[vote] -= 1
            unit_votes[vote] -= 1
        trip_votes, unit_votes = +trip_votes, +unit_votes
        trip_class, unit_class = consensus(trip_votes, 2), consensus(unit_votes, 5)
        inferred = trip_class or unit_class
        fleet = trip.get("fleet_axle_class")
        if not re.fullmatch(r"[2-9]AxlesTruck", fleet or ""):
            fleet = None
        chosen = fleet or inferred or "5AxlesTruck"
        rate = rates[row].get(chosen, (None, None))
        decisions[row] = {
            "class_used": chosen, "class_source": "fleet" if fleet else "inferred" if inferred else "default",
            "inferred_class": inferred, "class_vote_scope": "trip" if trip_class else "unit" if unit_class else None,
            "trip_class_votes": dict(trip_votes), "unit_class_votes": dict(unit_votes),
            "tag_rate": rate[0], "plate_rate": rate[1], "rates_by_class": rates[row],
        }
    return decisions


def higher_class_rate(amount, decision):
    chosen = decision["class_used"]
    if decision["class_source"] != "fleet":
        return False
    alternatives = [kind for kind, rates in decision["rates_by_class"].items()
                    if kind != chosen and amount in rates]
    return bool(alternatives) and all(int(kind[0]) > int(chosen[0]) for kind in alternatives)
