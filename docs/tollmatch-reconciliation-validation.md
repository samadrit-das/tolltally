# TollMatch reconciliation validation

The comparison below reuses run `ticket-bridge-20261224-211017` and its 2,979 source invoices, 4,900 saved trips and 3,013 saved TollGuru events. The [baseline audit](tollmatch-baseline-audit.md) was produced before pipeline changes. The new comparison was run read-only against MongoDB and was repeated with the same invoices shuffled. Both orders returned the same result per invoice. Each of the 1,390 linked toll event IDs was assigned to one invoice.

| Saved status | Before | After |
| --- | ---: | ---: |
| Review | 2,853 | 2,866 |
| No GPS | 119 | 108 |
| Refund | 5 | 5 |
| Duplicate | 2 | 0 |
| Matched | 0 | 0 |
| Unmatched | 0 | 0 |
| Misread | 0 | 0 |

The [status changes CSV](tollmatch-status-changes.csv) lists all **13** changed statuses. Eleven lines moved from No GPS to Review because there was usable raw GPS within five minutes. Two previously flagged duplicates moved to Review.

- Unit **8555** has two PTC charges of $29.19 at the same time and named plaza. The invoice codes differ as `H 43` and `H43`. The current comparison leaves the competing passages in Review while that code equivalence or duplicate charge is unverified.
- Unit **8401** had two candidate charges with different plaza codes, times and amounts ($22.20 and $11.20). They no longer qualify as repeated identical charges.
- Unit **8425**, invoice `240263563640555`, still links to the Shady Grove event. The GPS distance is 53 m, but the tag versus plate billing method is missing.
- Unit **2894** has no saved trips or nearby raw GPS in the local source under its supplied identifier. Invoice `198909306714010` remains No GPS.
- Unit **S20046**, invoice `304321201922010`, is one of the eleven moved to Review. A raw ping fell within five minutes even though the invoice time lies inside the previously logged 41.5-minute gap. There is still no verified plaza or calculated event for the row.

## Plaza direction evidence

TxDOT lists both directional statement codes for Bluebonnet Plaza. In the saved data, GPS points bracket all 25 passages for TollGuru ID `112300800` in the northbound direction, and all 41 passages for ID `112300900` in the southbound direction. The crosswalk records `13C-BLUNB → 112300800` and `13C-BLUSB → 112300900` with that evidence. Unit **1027**, invoice `248426292271335`, still needs review because the same invoice row also contains `13c-blusb-01`. TxDOT's public map confirms the directional statement codes and omits that lane suffix. [TxDOT Austin Area Toll Roads Map](https://www.txdot.gov/content/dam/docs/division/pfd/toll-roads/ctts-toll-road-map.pdf#page=1)

The [crosswalk review CSV](tollmatch-plaza-crosswalk-review.csv) lists all observed keys plus the seeded evidence. Two keys have verified provider IDs. Unverified keys have blank provider IDs. Exact agency-compatible human labels can support linkage when a directional code does not require verification. Similar-name and time-only matches are excluded.

## Remaining evidence

| Reason code | Rows | Evidence needed |
| --- | ---: | --- |
| `plaza_unmapped` | 1,449 | Verified directional plaza ID or an exact compatible provider plaza label |
| `billing_method_missing` | 1,277 | Invoice billing method or independently verified billing record |
| `default_class` | 113 | Real dated unit class and saved pricing for that class |
| `no_gps_at_time` | 86 | Source GPS coverage for the unit at that time |
| `plaza_direction_conflict` | 23 | Agency interpretation of the conflicting invoice fields |
| `gps_gap` | 22 | GPS coverage near the passage |
| `invoice_credit` | 5 | Recorded as Refund |
| `ambiguous_event` | 2 | Evidence distinguishing equally supported assignments |
| `event_assigned_elsewhere` | 2 | Evidence of another passage or a duplicate charge |

The cohort lacks a verified billing-method feed, dated fleet classes and dated transponder eligibility. All original trips were priced with the default five-axle class. The replay therefore cannot validate a rate match or a plate overcharge for this cohort. The trip rules passed their stop, jump, silence, fragment, ticket-merge and 24-hour-cut regression tests. The replay used the saved boundaries because the evidence did not justify changing a threshold.

Of the 86 lines with no overlapping saved trip, 84 were for units with no saved trips at all. The other two, transactions `163253519789569` and `587273121178326` for unit `420663`, precede that unit's first raw GPS point and trip start at Oct 9 07:40 UTC by more than 15 hours. The local GPS source provides no earlier pings for this unit. These two are coverage gaps with no evidence of a dropped fragment at the trip edge.

The command below reproduces the status report from `backend-tollmatch` without updating the saved run.

```powershell
python main.py --compare-only --preview --run-id ticket-bridge-20261224-211017 --source-db tollmatch --trips-db tollmatch --changes-csv ../docs/tollmatch-status-changes.csv
```
