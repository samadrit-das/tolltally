# TollMatch trip splitting and transaction filtering

The examples come from the local `tollmatch` database, run `ticket-bridge-20261224-211017`. The saved run contains **4,900 trips, 3,013 calculated toll events and 2,979 invoice lines**. Its recorded outcomes are 2,853 Review, 119 No GPS, 5 Refund and 2 Duplicate. Times below are UTC unless the column or text specifies the invoice's local clock.

The splitting rules below describe that saved run. New full runs use [stay classification and a hard 1 km minimum](../backend-tollmatch/README.md#existing-logic-reuse). A compare-only run continues to use the saved trip boundaries.

## 1. How GPS points become trips

1. **Group and clean the GPS records by unit.** Normalize timestamps, discard invalid coordinates or timestamps, remove exact duplicate observations and sort by time. The shared engine also removes certain implausible jumps where the GPS position immediately returns. GPS times can cross midnight in the same trip.
2. **Find possible stops and discontinuities.** A stationary cluster uses a **75 m radius** around its anchor GPS point. For silent gaps of at least three minutes, the engine estimates stop time as elapsed time minus straight-line travel time at the vehicle class's assumed cruise speed. It considers a trip cut when an observed or estimated stop reaches **15 minutes**. A jump of **at least 5 km** with implied speed **above 160 km/h** is also a split candidate. Nearby candidates for the same stop can be consolidated. Separately, TollMatch logs gaps **longer than 15 minutes** by default, including gaps inside a retained trip.
3. **Handle short fragments.** A normal trip candidate needs at least **three points** and **1 km** of measured movement. Distance accumulates in steps of at least 20 m to reduce GPS jitter. A smaller fragment can be attached to the preceding segment when the gap is up to six hours, or passed into the following segment when one exists. The final fallback can keep a short trip with at least **two points and 100 m** of movement. Smaller isolated fragments are unpriceable.
4. **Check a split for a closed-road ticket.** Adjacent segments qualify for a provider check if the time between their last and first GPS points is **up to 30 minutes**, or **up to 24 hours with those points no more than 2 km apart**. A quick check can skip an already clear short boundary. A merge requires the provider's ticket entry to land on the left segment and its exit on the right, with neither endpoint also resolving on the opposite side. The endpoint check uses up to **1 km** of distance and **15 minutes** of time error where the respective metadata is available. TollMatch checks the combined full trace before accepting the merge and keeps the left trip ID.
5. **Apply a 24-hour target to the resulting trace.** The engine cuts long traces at safe stops and preserves confirmed ticket intervals. A trace can remain longer than 24 hours when no safe cut is available. It records a warning in that case.

A full run prices the selected GPS traces with TollGuru using each unit's vehicle configuration, falling back to `5AxlesTruck` when unavailable. `--compare-only` starts with saved trips and toll events.

### Real split and real invoice for unit 1027

| Saved evidence | Value |
| --- | --- |
| Trip before the stop | `1027_20251009T235534Z_ac0345bdcc`, Oct 9 23:55:34 to Oct 10 06:04:59, 1,452 GPS points |
| Stop attached to the next trip | `stationary`, Oct 10 05:36:26–06:04:59, **28 min 33 sec**, within 75 m of the anchor |
| Trip after the stop | `1027_20251010T060516Z_16f2b9fa0e`, starts Oct 10 at 06:05:16 |
| Invoice `248426292271335`, HCTRA, $27.81 | Raw invoice clock Oct 9 at 22:15:27, stored with a misleading UTC offset. The reviewed profile converts it to Oct 10 at **03:15:27 UTC**, inside the first trip. |
| Calculated passage | `1027_20251009T235534Z_ac0345bdcc:event:0`, **Bluebonnet Plaza** at **03:15:27 UTC** |
| Saved outcome | **Review**. The invoice has code `13C-BLUNB` and location text `13c-blusb-01`. Neither identifies the provider's plaza under the current name filter. The second event on that trip, Skyline Plaza at 03:26:57, is also inside the time window and fails the plaza filter. |

This is a case to verify against the agency's plaza and lane code list, including the apparent direction encoded in each invoice field. Even an exact timestamp still needs that identity check.

### What `missing_id_from_pair` does

In the saved provider event `212_20251014T031613Z_0c0972c2ae:event:0`, the **Western** entry (ID `129210803`, 03:19:05 on Oct 14) and **NW Exp-SH 3** exit (ID `129212601`, 03:27:51) both fall inside one saved trip, 03:16:13–06:20:16. The provider event has no top-level event ID. For a ticket like this, the bridge code can use the ordered pair `129210803 → 129212601` plus the matched occurrence times to avoid counting the same boundary-crossing evidence twice. A matching pair alone cannot merge trips. The saved example shows a real ticket and its IDs. The stored records do not establish that this specific ticket crossed a split and caused a merge.

## 2. How each invoice transaction is filtered

| Order | Filter | What happens |
| --- | --- | --- |
| 1 | Invoice scope and transaction time | Load the invoice source for the chosen run. Normalize using the reviewed timezone profile when applicable. Use toll time, with an exit clock preferred when separate exit and entry clocks are available and there is no explicit transaction timestamp. Posting date stays separate. In compare-only mode, an optional UTC range includes `--from` and excludes `--to`. |
| 2 | Credit, unit and timestamp | A negative invoice amount is a **Refund**. A line with no unit is **Unassigned**. A missing timestamp or a timestamp outside every saved trip for that unit is **No GPS**. The matcher uses the supplied unit field. |
| 3 | Calculation candidate | Require the same unit and a calculated event whose own timestamp and invoice timestamp both fall inside the event's trip. The event must be within **30 minutes** of the invoice time in this run. |
| 4 | Agency and plaza | If both sides identify the agency, require agreement or the configured HCTRA/TxTag exception. For a barrier toll, compare the billed plaza code or name against the provider's plaza name. The name filter can normalize punctuation and match distinctive words. For a closed road, check the exit and also the entry if supplied. When the invoice provides both clocks, the entry must also fall inside the trip and within the time window for the calculated entry. There is no general plaza-code crosswalk in this filter. |
| 5 | Missing or competing events | With no qualifying event, record **No GPS** if a saved gap contains the transaction time, or **Review** otherwise. If the two leading candidates' absolute time differences are within **60 seconds** of each other, record **Review** for ambiguity. |
| 6 | Previously linked event | Rows are processed in source order within the comparison. The first qualifying row uses the event even if its billing method still needs review. A later row can become **Duplicate** if it has a single qualifying candidate, the event is GPS-confirmed, each row is within 60 seconds of the event, and the two invoice times are within 60 seconds of each other. Other reuse cases stay in **Review**. |
| 7 | Billing method and rate | Use the explicit invoice tag or plate billing method and the corresponding reference rate. If billing method is absent, compare only when the saved tag and plate rates are both present and equal. A tag number alone does not establish the billing method. A price difference with a verified pricing class becomes **Unmatched**. A price difference under a default class or a missing comparable rate stays in **Review**. |
| 8 | GPS+Rate or Rate Match | With an equal comparable rate, **GPS+Rate Match** also requires the invoice time within five minutes of the calculated event and a same-trip GPS point within **300 m** and **five minutes** of the event. For a ticket, GPS proximity at this stage is checked at the exit. An equal rate with the required trip and plaza evidence is **Rate Match** when that extra GPS condition is absent. |

Each invoice row inside the selected comparison scope is retained with its status and reason. A calculated toll event unused by any invoice row is saved as unbilled. **Review** can therefore mean either “the passage was linked but the price basis is missing” or “the passage itself needs verification.” Use `matched_toll_event_id` and `match_reason` to tell those apart.

## 3. More transactions to verify

### GPS found, billing method missing

Invoice `240263563640555` for unit **8425**, NTTA, billed **$2.28** at Shady Grove. The invoice clock was Oct 8 **06:34:59** local. It normalized to **11:34:59 UTC**, exactly the saved provider event time. Trip `8425_20251008T002448Z_9790c02504` runs **00:24:48–15:47:48**. The provider plaza is at `32.807229, -97.017905`. A raw GPS point at **11:35:03 UTC** was at `32.8077011, -97.0179825`, about **53 m** away and **four seconds** later.

The row has `gps_confirmed: true` and linked event `8425_20251008T002448Z_9790c02504:event:0`. The saved reference rates are **$2.28 tag** and **$4.56 plate** under the default five-axle class. Because the invoice omits the billing method, the saved result is **Review** and the comparison amount is blank. Selecting the tag rate just because it equals the bill would assume the information we need to verify.

### One passage, two invoice lines

For unit **8555**, both PTC invoice rows `339188221122471` and `421808839653666` show **$29.19** and Oct 14 **17:51:32 UTC**. They link to GPS-confirmed Exit 43 event `8555_20251014T172748Z_cabe65bb04:event:1` at **17:51:40 UTC**. The earlier source row (index **91**) stays in **Review** for rate evidence. The second (index **2580**) becomes **Duplicate** with a **$29.19** delta. The rule flags a possible second charge. The agency statement or credit history can confirm how it was actually settled.

### When the candidate fails before pricing

| Invoice | Saved evidence | Outcome |
| --- | --- | --- |
| `198909306714010`, unit **2894** | Oct 9 at 22:57:19, zero saved trips for that unit in this run | **No GPS** |
| `304321201922010`, unit **S20046** | Oct 13 at 22:29:21, inside the recorded **21:51:15–22:32:45** gap in trip `S20046_20251013T205155Z_78a5f7c671`. No qualifying calculated passage. | **No GPS** |
| `213580662792197`, unit **S20046** | **−$29.19** | **Refund**, before the trip/plaza filters |

## 4. Check the records in MongoDB

From PowerShell, open MongoDB Shell in the local container.

```powershell
docker exec -it tolltally-mongodb mongosh tollmatch
```

Paste the following commands in MongoDB Shell. Change the transaction ID to inspect another invoice. The overlap query uses this run's stored ISO string format for trip start and end.

```javascript
const run = "ticket-bridge-20261224-211017";
const transaction = "240263563640555";
const row = db.tollmatch_reconciliation.findOne(
  {run_id: run, transaction_id: transaction},
  {_id: 0, tag_no: 0}
);
printjson(row);

// Read the source invoice fields that drove the comparison.
db.tollmatch_invoices_raw.find({transaction_id: transaction}, {
  _id: 0, run_id: 1, transaction_id: 1, unit: 1, agency: 1, amount: 1,
  "raw.entry_time": 1, "raw.exit_time": 1, "raw.toll_loc_name_start": 1,
  "raw.toll_loc_name_end": 1, "raw.toll_class": 1, "raw.transactiondesc": 1
}).forEach(printjson);

if (row?.toll_timestamp) {
  const utc = row.toll_timestamp.toISOString().replace(".000Z", "Z");
  const trips = db.tollmatch_trips.find(
    {run_id: run, vehicle_id: row.unit_id, start: {$lte: utc}, end: {$gte: utc}},
    {_id: 0, trip_id: 1, start: 1, end: 1, boundary_before: 1, vehicle_type_source: 1}
  ).toArray();
  printjson(trips);
  db.tollmatch_toll_events.find(
    {run_id: run, trip_id: {$in: trips.map(t => t.trip_id)}},
    {_id: 0, event_id: 1, timestamp: 1, plaza_name: 1, entry_plaza: 1, exit_plaza: 1,
     "raw.tollAgencyAbbr": 1, "raw.tagCost": 1, "raw.licensePlateCost": 1}
  ).sort({timestamp: 1}).forEach(printjson);
  db.tollmatch_gps_gaps.find(
    {run_id: run, unit_id: row.unit_id, previous_timestamp: {$lt: row.toll_timestamp},
     next_timestamp: {$gt: row.toll_timestamp}}, {_id: 0, previous_timestamp: 1, next_timestamp: 1, trip_id: 1}
  ).forEach(printjson);
}
```

Implementation references include the [shared trip splitter](../backend/processors/trip_engine.py#L332), the [ticket bridge](../backend/processors/trip_engine.py#L844), [invoice ingestion](../backend-tollmatch/ingestion/invoice_ingestion.py#L42) and the [transaction classifier](../backend-tollmatch/reconciliation/status_classifier.py#L179).
