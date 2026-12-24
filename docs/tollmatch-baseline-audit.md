# TollMatch baseline audit

Step 0 compares two saved local MongoDB runs using read-only queries and in-memory replays. The two runs contain the same 2,979 unique invoice transaction IDs. All 2,979 normalized toll timestamps agree between the runs.

| Saved result | Dec 23 run, MongoDB status | Dec 23 run, UI category | Dec 24 run, MongoDB status |
| --- | ---: | ---: | ---: |
| Review | 0 | 0 | 2,853 |
| Matched / Rate Match | 512 | 512 | 0 |
| Unmatched | 2,287 | 2,287 | 0 |
| No GPS | 120 | 117 | 119 |
| Misread | 40 | 39 | 0 |
| Duplicate | 20 | 19 | 2 |
| Refund | 0 | 5 | 5 |
| Total | 2,979 | 2,979 | 2,979 |

The Dec 23 UI classifies negative billed amounts as refunds before mapping the historical statuses. The five credits are stored as three No GPS, one Misread and one Duplicate. It displays historical Matched rows as Rate Match.

## Run provenance

| Run | Evidence |
| --- | --- |
| `tm_208a9d833c04d2f16aafba6a` | Trip run started Dec 23 at 13:21:58 UTC. The [Day 7 update](../updates/day-7.md) records a compare-only rerun using the reviewed October timezone profile and saved prices. Replaying the classifier from Git commit `9bf4a69` against the saved normalized invoice times, trips, events and gaps reproduces the status, reason, linked event ID and calculated amount on **all 2,979 rows**. |
| `ticket-bridge-20261224-211017` | Trip run started Dec 24 at 15:40:29 UTC. The reviewed October timezone profile is explicitly recorded in the run inputs. A read-only replay of the working-tree classifier, including the saved GPS source, reproduced the status, reason, linked event ID, calculated amount and GPS confirmation on **all 2,979 rows**. |
| Shared configuration | Both use `tollmatch.tollmatch_gps_raw` and `tollmatch.tollmatch_invoices_raw`, a 30-minute match window and a 15-minute GPS-gap warning threshold. Neither run records a vehicle collection, rate-table path or toll-zone path. Each run has 217 units with 4,900 trips priced under the default `5AxlesTruck` configuration. |

Neither run stores its source revision, working-tree hash, provider request configuration or build ID. The replay confirms the behavior of the older classifier independently of that missing metadata. The matching inputs do not establish the exact full source snapshot or software revision for either original pricing job.

## Why the counts differ

- **The trip boundaries are identical.** All 4,900 saved tuples of vehicle, start, end and GPS point count agree. The older run has 4,898 completed pricing responses and 3,009 toll events. The newer run has 4,900 completed pricing responses and 3,013 events. The 3,009 common event signatures have the same selected provider amount.
- **The older classifier uses a time-only fallback and one selected event rate.** It prefers a plaza substring match but otherwise picks the nearest event for the unit within 30 minutes. It does not require the invoice time to be inside the selected event's trip or corroborate the billing method. Of the 512 older Matched rows, **67** fail the current agency/plaza filter alone when evaluated against their old linked event. The other 445 pass that filter, which is one step in the current decision.
- **The current classifier separates passage evidence from price evidence.** It requires the event's trip bounds and plaza evidence before consuming a passage. It uses the invoice's tag or plate method, or a common reference rate if the two rates agree. It also keeps a differing price under an unverified pricing class in Review. All **512** old Matched and all **2,287** old Unmatched rows are now Review.
- **The duplicate and GPS rules also differ.** The older classifier flags an already-used event as Duplicate. The later classifier adds GPS, timing and candidate-count checks. The older Misread rule can trigger from a unit having usable GPS trips anywhere in the run. The later rule uses coverage near the invoice time and does not currently emit Misread.

Two examples isolate the changes. NTTA transaction `240263563640555` for unit 8425 went from Matched to Review while retaining the same Shady Grove event. The bill is $2.28, the saved tag rate is $2.28 and the plate rate is $4.56, and the billing method is unavailable. HCTRA transaction `248426292271335` for unit 1027 went from Unmatched with the Bluebonnet event and a $30.32 calculation to Review without an event. It has an exact-time Bluebonnet candidate, but the invoice's `13C-BLUNB` and `13c-blusb-01` values do not resolve to a verified directional plaza mapping. Unit `2894` has zero saved trips and zero raw GPS rows under exact unit values `"2894"` and `2894` in the local source collection. This check leaves differently formatted upstream identifiers or missing source exports open.

## Counts by stored reason

The CSVs contain ten real transactions per reason where ten are available, and every row for smaller groups. They include the transaction, unit, UTC time, plaza, amounts and saved linkage. Samples prioritize the units named in the request, then follow source row order. [Dec 23 examples](tollmatch-baseline-older-examples.csv) · [Dec 24 examples](tollmatch-baseline-current-examples.csv)

| Run | Stored status | Stored match reason | Rows |
| --- | --- | --- | ---: |
| Dec 23 | Unmatched | GPS/provider event candidate found, but billed amount differs or plaza detail is incomplete | 2,283 |
| Dec 23 | Matched | Unit, time, plaza evidence, and billed amount agree | 512 |
| Dec 23 | No GPS | No usable GPS evidence exists for this unit | 84 |
| Dec 23 | Misread | Usable GPS exists, but no calculated toll event supports the billed plaza and time | 40 |
| Dec 23 | No GPS | Transaction falls inside a GPS gap; possible missed toll evidence | 36 |
| Dec 23 | Duplicate | A prior invoice line already used this calculated toll event | 20 |
| Dec 23 | Unmatched | TollGuru event has no individual price; amount is unavailable | 4 |
| Dec 24 | Review | Plaza and time agree. Billed amount or independently supported tag/plate rate is unavailable. | 1,887 |
| Dec 24 | Review | A trip covers the time, but no calculated toll corroborates the invoice plaza | 851 |
| Dec 24 | Review | Plaza and time agree. The rate differs and the vehicle class is unverified. | 113 |
| Dec 24 | No GPS | No saved GPS trip covers this unit and transaction time | 86 |
| Dec 24 | No GPS | A GPS gap covers the transaction time and no toll could be linked | 33 |
| Dec 24 | Refund | Invoice credit | 5 |
| Dec 24 | Duplicate | Another invoice line already covers this GPS-confirmed passage | 2 |
| Dec 24 | Review | Candidate passage is already linked to another line | 1 |
| Dec 24 | Review | Multiple plaza passages are plausible | 1 |
