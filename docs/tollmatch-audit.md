# TollMatch pipeline audit and dashboard

The Code Warrior Challenge HTML defines the implementation requirements. The TollMatch Knowledge Base defines the discrepancy terms and describes additional product workflows. The dashboard reads stored pipeline runs from MongoDB. It uses the pipeline's decisions as recorded, including those from runs before this audit.

## December 22 progress review

The meeting transcript clarified how to apply the challenge to the assigned fleet data.

- **Time and scope.** Invoice toll times are local and GPS timestamps are UTC. Use the overlapping date range for the assigned fleet. Convert invoices using the source timezone for the toll location and date. The transcript confirms the time convention but does not supply individual timezone mappings. The saved October invoice fields carry a UTC label even where their clock times align with TollGuru's local fields.
- **GPS evidence.** A Misread requires GPS evidence that puts the vehicle somewhere other than the invoiced location at the toll time. Rate equality does not affect that decision. An invoice with missing GPS remains visible. The challenge's core status is No GPS, and a verified rate-only match can be reported as additional evidence when rates are available.
- **Vehicle class and rates.** Interpret toll class codes by agency. A default class is permitted when the toll class is missing. The existing request includes GPS timestamps, as discussed in the meeting. Historical rate behavior for those requests still needs verification, and the transcript does not provide a historical rate table.
- **Transponders.** A single tag may appear on different vehicles at different times. Simultaneous use across vehicles is worth flagging separately from a duplicate charge for one passage.
- **Comparison data.** The shared dashboard is a demo and can show another fleet. Use the assigned fleet's input files for validation, and compare to the demo only where the individual transactions overlap.

## Data flow

```mermaid
flowchart LR
  G[Telematics GPS] -->|Normalize unit, coordinates and time| R[MongoDB GPS]
  I[Agency invoice or FleetS CSV] -->|Parse toll date, tag and billed amount| V[MongoDB invoice rows]
  R -->|Group by unit and split tracks| T[Trips and GPS gaps]
  T -->|Submit track with pricing vehicle type| P[TollGuru events and rates]
  V -->|Invoice line with unit and toll date| C[Reconciliation]
  P -->|Calculated plaza, time and amount| C
  T -->|GPS coverage and recorded gaps| C
  C -->|Per-line results, unbilled events and quality issues| M[MongoDB run collections]
  M -->|Run and date scoped queries| A[TollTally REST API]
  A -->|Summary, tables, trip evidence and CSV| U[TollMatch dashboard]
```

## Requirements audit

| Requirement | Implementation and remaining gap |
| --- | --- |
| GPS reconstruction | GPS is grouped by unit and sorted by time. The existing engine can carry a trip across midnight and splits based on stops and discontinuities. Its behavior differs from the challenge's configurable trip-break threshold. A smaller configurable threshold records diagnostic gaps. |
| Plaza detection and GPS gaps | TollGuru returns detected plazas. An optional toll-zone input flags gaps whose endpoints are near known plazas. Gap detection is limited to those configured zones. The saved-trip pricing path currently passes an empty gap list into reconciliation even when saved gap evidence exists. |
| Pricing by class and rate | Per-event amounts and trip totals are saved from TollGuru. The trip adapter uses a fixed `3AxlesTruck` type, and the local rate-table path does not apply rates. Passing the correct vehicle class, axle count, and applicable tag, plate, or time-based rate requires verified source data. |
| Same cohort and UTC timestamps | The normalizer keeps toll time separate from posting date and reads FleetS invoice headers. Saved-trip pricing selects the invoice collection separately from the GPS trip run. It can compare differing date ranges. The October invoices also include local-looking times labeled `+00:00`. Their actual timezone must be verified from the source before changing offsets. The attached FleetS sample has 42 July–August transactions and shares zero transaction IDs with the October run. |
| Dated tag-to-unit mapping | The pipeline uses the supplied unit and retains invoices without a usable unit as Unassigned. It does not resolve transponder ownership as of the toll date. |
| One status per invoice line | The pipeline writes all seven core statuses and uses the challenge's delta formulas. All seven status decisions still need stronger evidence. In particular, the matcher falls back to an event near the timestamp when the plaza text does not agree. That candidate can be classified or consumed as a duplicate. A unit with any trip can also produce Misread without proof of coverage around the toll. |
| Max toll and ticketed roads | The max toll branch checks for missing endpoint evidence and a different amount. It does not verify that the billed amount is the agency's maximum. In the reviewed run, 89 ticket-system events had times inside nested start/end records that the current event normalizer did not read. |
| Data quality and exports | Invalid GPS coordinates, future GPS times, invalid invoice amounts and other quality events are logged where detected. The dashboard shows exclusions and reasons. Both pipeline entry points write Excel and reconciliation CSV from MongoDB results. The dashboard downloads a run-scoped CSV using the same invoice date filter as the summary. |
| Knowledge Base features | The dashboard covers the challenge's core reconciliation statuses. Misclassification, express-lane overcharge, non-optimal tag, plate overcharge, violations, off-policy tolls, refunds, and dispute or fleet resolution workflows remain outside this implementation. |

## Dashboard and API

Open `/tollmatch` in the frontend and choose a saved run. The run view includes status totals, a sortable mismatch table, all invoice lines, units, quality reasons, unbilled tolls, and CSV export. Unit pages open trip evidence with recorded GPS, plotted toll locations, and any recorded possible missed tolls.

The existing backend reads the same MongoDB server as the main app. It defaults to the `tollmatch` database for these routes. Set `TOLLMATCH_DB` on the backend when pipeline output lives in another database. In these endpoints, `:id` identifies a **pipeline run** because current MongoDB collections are keyed by `run_id` and do not have a separate fleet key.

| GET endpoint | Response |
| --- | --- |
| `/api/tollmatch/fleets` | Saved runs and processing status |
| `/api/fleet/:id/summary` | Spend, matched count, mismatch count and delta, top mismatch type, Unassigned billed amount, No GPS and status totals |
| `/api/fleet/:id/mismatches` | Mismatch lines, sortable by `type`, `amount`, `unit` or `date` |
| `/api/fleet/:id/reconciliation` | All invoice lines, including Matched and No GPS |
| `/api/fleet/:id/reconciliation.csv` | Reconciliation CSV |
| `/api/fleet/:id/units` | Per-unit invoice totals and trip counts |
| `/api/fleet/:id/units/:unit/trips` | Trips and their linked invoice totals |
| `/api/fleet/:id/trips/:tripId` | Trip details, GPS trace, gaps, toll events, linked invoice lines |
| `/api/fleet/:id/quality` | Exclusion counts and reasons |
| `/api/fleet/:id/unbilled` | Calculated events with no consumed invoice match |

`from` and `to` are inclusive UTC calendar dates. Invoice and CSV filters use toll time. The trip lists include trips overlapping the range and use toll time for linked invoice totals. Unbilled records use event time. Quality filtering uses the available source timestamp or linked record date. Clear the range to include quality issues and unbilled events without a source timestamp. Lists accept `page` and `limit`.

Mismatch amount sums recorded delta over Duplicate, Misread, Max Toll, Unmatched, and Unassigned. Unassigned has a blank delta and its billed total is displayed separately. No GPS has its own count.

## Priority correction

Apply the confirmed local-time convention with a verified timezone for each relevant toll source, then scope the comparison to the same fleet and overlapping date window. In the saved October run, 2,484 invoice lines had a same-unit event within 30 minutes when compared against TollGuru's local clock time and had no candidate under the stored invoice time. That identifies a candidate-selection problem. Plaza and rate evidence still need to be checked for each line.

## October run with zero Matched lines

I replayed run `tm_208a9d833c04d2f16aafba6a` using its 2,979 saved invoice lines, 4,900 saved trips, and 3,013 saved TollGuru events. The replay left the stored run and its trip boundaries intact. All 3,013 events had a usable timestamp inside their saved trip after reading the nested exit timestamp for ticketed roads.

| Read-only replay using the same trips | Invoice lines with a same-unit event within 30 minutes | Lines labeled Matched by the current matcher |
| --- | ---: | ---: |
| Stored invoice and event UTC fields | 190 | 0 |
| TollGuru barrier local clock compared with the invoice clock | 2,666 | 32 |
| Barrier local clock plus ticketed-road exit local clock | 2,728 | 32 |

The local-clock runs test the source-time hypothesis. They do not assign invoice timezones. The nearest local-clock candidates showed offsets of both UTC−05:00 and UTC−04:00. Of the 32 provisional Matched labels, 25 had a same-agency event within 60 seconds. Verified plaza identity is still required because the current matcher falls back to time when the names do not agree.

- **Unit 1027, transaction `248426292271335`.** The invoice says October 9 at 22:15:27 with a UTC label. The Bluebonnet Plaza event in the saved trip is October 9 at 22:15:27 local, which is October 10 at 03:15:27 UTC. That five-hour difference removes the event from the 30-minute window. The row also has a price difference after aligning the clocks, with $27.81 billed and $30.32 calculated.
- **Unit 8425, NTTA transaction `240263563640555`.** The invoice clock is 06:34:59 on October 8. The Shady Grove event is 06:34:59 local and 11:34:59 UTC. A raw GPS point four seconds after the event was about 53 m from the plaza. The invoice billed $2.28. TollGuru returned $1.14 for the tag and $2.28 for the plate. This isolates the timezone and rate-basis questions on a trip that already has nearby GPS evidence.
- **Unit 8311, PTC transaction `139160430082379`.** The only invoice with an equal-price candidate under the stored UTC comparison shared an $8.00 price with an MdTA Fort McHenry Tunnel event. The time-only fallback had already assigned that event to another PTC invoice, so this row became Duplicate. The saved evidence does not establish a duplicate charge for that passage.
- **Rates after alignment.** Among 184 invoice lines with an exact local-clock and same-agency candidate, 183 differed from the selected event price. Another diagnostic found 174 lines where the nearest local-clock candidate's license-plate rate equaled the bill while its selected rate differed. Selecting a rate requires independent tag or plate evidence. Selecting whichever rate equals the bill would hide discrepancies.
- **Class and GPS coverage.** All 2,979 invoice class values were blank, and all 4,900 trips were priced as `3AxlesTruck`. The meeting allows a default for missing class; this run cannot verify the rate bracket for each vehicle. It has GPS-derived trips for 217 units and invoices for 242 units. The saved comparison assigns 84 lines to No GPS because the unit had no saved trips, and 1,089 more because the recorded invoice clock fell in a gap. Recheck gap coverage after timezone correction.

**Fix order.** Normalize invoice times from the verified source timezone, extract ticket entry and exit timestamps, and require plaza evidence before consuming an event. Confirm the pricing class and charge basis independently before treating any remaining dollar difference as an overcharge. Reuse the existing trips for this validation. Revisit segmentation for the residual cases whose corrected invoice times fall outside reliable GPS coverage.

## Invoice timezone and 5-axle follow-up

The new October invoice profile converts the reviewed feed's mislabeled local timestamps to UTC. For ITRCC it maps Valparaiso and East Point separately because the plazas sit on opposite sides of the Indiana timezone boundary. [Indiana Toll Road plaza map](https://www.in.gov/indot/files/trmap.pdf#page=1) · [Indiana county time zones](https://www.in.gov/portal/files/TimeZones.pdf#page=1)

The trip adapter now uses the unit's usable vehicle configuration and defaults to `5AxlesTruck` when none can be resolved. TollGuru receives the resulting type on the pricing request. Ticketed toll events now read their endpoint timestamps. A fresh run is required to produce 5-axle prices for this feed.

I validated timezone conversion for all 2,979 invoice rows. The profile converted the Bluebonnet invoice for unit 1027 to October 10 at 03:15:27 UTC. A read-only preview with corrected invoice times, existing 3-axle event prices, and saved GPS gaps produced 54 Matched labels. That preview retains the matcher's existing plaza fallback. It is separate from the published run and does not represent fresh 5-axle pricing.

## Read-only verification of the rerun with three matches

Run `ticket-bridge-20261224-194854` used the normalized invoice collection and skipped the reviewed timezone profile. The two saved runs share all 4,900 unit/start/end trip intervals. All 3,013 toll events in the rerun fall inside their assigned trips. After timezone correction, 2,893 of 2,979 invoice lines fall inside a same-unit trip, 84 concern units with no saved trips, and two fall outside the saved trip windows for their units. The longer-stop regression test verifies that confirmed ticket endpoints on opposite sides of a stop can be priced as one trip.

| Evidence or outcome | Invoice lines |
| --- | ---: |
| Linked to a calculated passage by unit, trip window and plaza | 2,003 |
| Linked with a GPS point within 300 m and the configured five-minute GPS windows | 1,568 |
| Needs review | 2,853 |
| No GPS | 119 |
| Invoice credits | 5 |
| Duplicate | 2 |
| Verified rate matches | 0 |

The previous results reported 1,603 misreads and a $10,101.70 mismatch amount. The preview contributes $40.39 from two duplicate candidates. All 2,979 source transaction descriptions and invoice class fields are blank, and all 4,900 trips use the default five-axle class. Among the review records, 1,887 lack a comparable billed amount or independently supported reference rate, 851 lack a corroborating plaza event, and 113 show a rate difference under the unverified class. The remaining two review records have ambiguous or already-linked passage evidence.

A tag ID identifies a transponder. A tag charge and a plate charge can have different rates for the same plaza and class. TollMatch compares against the explicit invoice billing method when available or uses a common rate when the two reference amounts agree. An equal comparison with nearby GPS is GPS+Rate Match. An equal comparison supported by time and plaza is Rate Match. [NTTA rate schedules](https://www.ntta.org/toll-rates), [PA Turnpike toll schedules](https://www.paturnpike.com/toll-calculator/toll-schedules), [TollGuru GPS Tracks API](https://cdn.tollguru.com/github/toll-api-docs/static-usa.html).

Misreads require evidence of absence or misassignment. Max tolls, express overcharges and violations require the applicable agency charge rule. Tag optimization, plate overcharges, misclassification, misuse and off-policy tolls require the applicable eligibility, class, tag history or fleet route policy. A closed-road overpayment requires a verified extra charge between the entry and exit. The generic positive rate difference has its own metric.

```powershell
python main.py --compare-only --preview --run-id ticket-bridge-20261224-194854 --source-db tollmatch --trips-db tollmatch
```
