# How TollMatch splits trips and checks invoices

TollMatch turns a truck's GPS pings into trips, asks TollGuru which toll plazas the truck passed, then compares those calculated passages with individual invoice charges. A **trip** is a stretch of the truck's journey. A **passage** is a calculated toll crossing or a ticketed entry-to-exit movement. An **invoice row** is one charge or credit from the statement. One trip can contain several passages. TollMatch searches for the crossing that explains each charge and records why a charge remains unlinked when the evidence is insufficient.

## 1. How the current trip splitter works

1. **Put each truck's GPS pings in order.** Group by unit ID and convert the GPS timestamps to UTC. Remove invalid points, exact duplicate observations, and certain jumps where the position suddenly moves far away and returns. A trip can continue through midnight.
2. **Decide whether the truck stopped or ended its trip.** The engine looks for a stay of at least **15 minutes**, generally within **250 m**, and uses speed and ignition data where available. The stop's location and duration determine whether it ends the trip. A known depot needs **30 minutes**. A known customer, port, or intermodal site needs **45 minutes**. A truck stop, rest area, or unlabelled stay generally needs **8 hours**. Known facilities come from configured map boundaries. Movement through a queue can look like a stop on a map, so the engine checks for steady progress. Brief movements between stationary periods can be joined when they stay in the same configured facility, take up to five minutes, and cover up to 500 m.
3. **Handle gaps in the GPS feed.** TollMatch flags gaps around the default **15-minute** threshold. A short loss of signal can stay inside the trip. If the two ends of a gap support a stop, the engine can use that evidence to end the trip. A jump of at least **5 km** implying more than **160 km/h**, or an unknown route across a gap longer than **8 hours**, creates a break in GPS coverage. The output tracks time with missing GPS separately from estimated driving and idle time.
4. **Check short pieces before pricing.** A normal trip candidate needs at least **three points** and **1 km** of movement. The distance calculation ignores small GPS jitter. A short piece can be attached to the previous trip when the gap is at most six hours, or carried into the next piece, when the boundary allows it. The last fallback can retain a two-point trip with at least **1 km** of movement. Any remaining piece is recorded as unpriceable.
5. **Keep both ends of a toll ticket together.** With TollGuru credentials, the full run can test two adjacent pieces when the gap is up to **30 minutes**, or up to **24 hours** if GPS resumes within **2 km**. TollGuru must locate the ticket entry on the first piece and its exit on the second, then confirm the same crossing on the full combined trace. The ordered entry and exit plaza IDs can help identify a ticket when its own ID is missing. An impossible GPS jump remains a boundary. The splitter targets trips of up to **24 hours** and cuts at a safe stop when possible. It records a warning if a longer trip has no safe cut.
6. **Price the finished trips.** TollGuru receives the cleaned GPS trace and the vehicle configuration. When the available vehicle configuration cannot resolve a type, TollMatch uses **`5AxlesTruck`** and records that fallback. TollGuru returns the calculated crossings with their timestamps, plaza details, and rates when available. The reconciliation stage uses those crossings to compare individual invoice rows.

### Example with one truck

A truck leaves at 08:00, refuels at a known truck stop from 10:00 to 10:25, then drives north. GPS drops out from 11:00 to 11:20 and resumes at a plausible location along the route. At 13:00 it reaches a known depot, stays through 13:40, then drives away. The fuel stop stays inside the trip. The missing 20 minutes are flagged as a GPS gap. The depot stay qualifies as a trip end, so the drive after departure starts a new trip. If a candidate split separates the entry and exit of a ticket, the provider check can join those eligible pieces back together.

See the [shared trip engine](../backend/processors/trip_engine.py) and the [TollMatch trip adapter](../backend-tollmatch/trip_processing/trip_adapter.py).

## 2. How a row on the invoice is matched

| Step | What TollMatch checks |
| --- | --- |
| Read the charge | Keep the source transaction ID, unit ID, agency, tag, amount, billing method when supplied, entry and exit plazas, transaction clock, and posting date. Convert the transaction clock to UTC using the applicable source profile. Use the exit clock first when a separate transaction timestamp is absent. Posting date is kept for audit. Credits become **Refund**, rows without a unit become **Unassigned**, and rows with missing or unresolved toll time become **Unmatched / unverified**. |
| Find possible crossings | Look at calculated events for the same unit within **30 minutes** by default. Each calculated event must fall inside its own saved trip. For a ticket road, both plazas must agree, and an invoice entry clock, when available, must also agree with the calculated entry within the time window and fall within the trip. |
| Check the plaza and direction | Use a verified mapping from the invoice agency and plaza code or pair to TollGuru plaza IDs. An exact normalized name can also support a match for an agency-compatible plaza without a directional requirement. The exact-name path handles the configured HCTRA/TxTag exception. To learn a mapping, use unique same-unit candidates within **120 seconds**, at least **three** supporting passages, and at least **90%** agreement. Directional codes need compatible GPS headings or reviewed direction evidence. A direction conflict can block the match even when the clocks agree. The billed amount is never used to establish plaza identity. |
| Assign passages once | Consider the eligible rows together across the comparison. First maximize how many can be linked, then minimize the total time difference. Leave competing assignments unverified when the result is tied. A repeat charge can be **Duplicate** if it points to the same passage and has distinct transaction IDs, the same tag and amount, and invoice clocks within **60 seconds**. The duplicate points back to the primary charge without claiming another passage. |
| Choose the comparison rate | Use the known fleet axle class first. Otherwise, infer it from other linked charges when quotes for **2, 3, and 5 axles** are available and a charge identifies a single class within one cent of a tag or plate rate. Require at least **two** other votes on the trip or **five** for the unit, with **80%** agreement. Exclude the row's own vote. Use the five-axle quote when there is no fleet class or sufficient agreement. Keep the selected class, its source, the tag and plate rates, and whether the billing method was missing. |
| Classify the amount and GPS | If the amount equals the selected tag rate, use **GPS+Rate Match** when the calculated passage is within **5 minutes** of the invoice time and GPS supports the plaza within **300 m** and **5 minutes**. For a ticket, the GPS check uses the exit. Without that proximity evidence, use **Rate Match**. An amount equal to the higher plate rate can be flagged as **Plate Overcharge**. A missing billing method or default class makes that flag ineligible for dispute. A rate difference against the default class or a missing reference rate becomes **Unmatched / unverified**. |
| Explain an unlinked row | If no passage qualifies and there is no usable ping within **15 minutes**, use **No GPS**. If the plaza is verified and all nearby pings are more than **2 km** away, the row can be **Misread**. If there are nearby pings but the plaza, direction, or assignment is unresolved, use **Unmatched / unverified**. Keep the reason and leave the row ineligible for dispute. |

A passage with no primary invoice assignment is recorded as **unbilled**. That can mean the agency is absent from the invoice input, a nearby row lacks a verified plaza mapping, or no invoice was found. It does not by itself establish that the agency missed a charge.

### Real examples from the October replay

| Invoice | What happened |
| --- | --- |
| **`240263563640555`**, unit **8425**, Shady Grove Road | Billed **$2.28**. The corrected invoice time and the calculated crossing both land at **11:34:59 UTC** on Oct 8. A GPS ping was about **53 m** from the plaza. The reference tag rate was **$2.28** and the plate rate was **$4.56**. The earlier result was **Review** because the billing method was missing. The current result is **GPS+Rate Match**, with the missing billing method and default axle class still recorded. |
| **`208201130422675`**, unit **8508**, Sam Houston South Plaza | The linked crossing is **12 seconds** from the invoice time. The **$7.00** charge equals the tag rate, but GPS does not confirm the crossing within the required distance and time. This is **Rate Match**. The invoice table shows **“GPS preview is unavailable because only the rate was matched.”** |
| **`248426292271335`**, unit **1027**, Bluebonnet Plaza candidate | The October feed stored **22:15:27 local** with a UTC label. The corrected time is **03:15:27 UTC** on Oct 10 and agrees with the event. The row still has conflicting direction codes, `13C-BLUNB` and `13c-blusb-01`. An older comparison used **$30.32 calculated** against **$27.81 billed**. The current result is **Unmatched / unverified**, with reason `plaza_direction_conflict` and a blank calculated amount. |
| **`339188221122471`** and **`421808839653666`**, unit **8555**, Exit 43 | Both PTC rows show **$29.19**, the same tag, and the same invoice time. The first owns the passage and remains **Unmatched / unverified** because **$30.36** is a default-class rate. The second is **Duplicate** and points to the first invoice and its passage. Its export includes the reference rate for context, so summing that column across invoice rows would count the passage twice. |

See the [current comparison export](../backend-tollmatch/results/tollmatch_comparison_ticket-bridge-20261224-211017.csv) and the [historical baseline audit](tollmatch-baseline-audit.md).

## 3. What went wrong before and what changed

| Earlier issue | Current safeguard and what the evidence shows |
| --- | --- |
| **Trips split in the wrong places.** Short stops or gaps could break one drive into separate pieces. A split between a ticket's entry and exit could give the price request only part of the ticket. | Classify stops by duration and location. Track missing GPS separately. Keep a **1 km** minimum, check neighboring fragments, and require the full trace to confirm a ticket join. New full runs apply these rules. The October replay reused the stored boundaries, so its results measure reconciliation changes on those trips. |
| **Too many rows went into Review.** The older matcher could use the nearest toll for the unit even when the plaza failed to agree. A later version required stronger evidence, but used the same Review label for a missing plaza link, unknown billing method, and unverified class. | The Dec 23 and Dec 24 baselines had identical boundaries for **4,900 trips**. The Dec 24 snapshot had **2,853 Review** rows out of **2,979** invoices. Of these, **1,887** lacked a comparable price or billed amount, **851** lacked a corroborating plaza passage, and **113** differed against an unverified class. The other two had competing or already used passages. The current comparison uses directional plaza checks, one-to-one assignment, and specific reasons to classify every row. Unresolved evidence remains visible as **Unmatched / unverified**. |
| **Calculated amounts could be higher than billed.** A wrong plaza link, duplicate passage, default axle class, or different tag and plate rate can change the amount being compared. A fleet trip total can also include calculated passages absent from the invoice feed. | Compare the same linked passages on the same dates, units, agencies, currency, and rate basis. Count each physical passage once. The matcher removes identical complete passage occurrences repeated across different trip traces and preserves separate occurrences within a trace. It also keeps unused passages separate, labels default rates, and records why an amount differs. A remaining difference can be real or still need verification. |

The [validated October audit](../backend-tollmatch/results/tollmatch_audit_ticket-bridge-20261224-211017.json) accounts for all **2,979 invoice rows**. There are **611 GPS+Rate Matches**, **97 Rate Matches**, **2,150 Unmatched** (including **1,991 unverified**), **86 No GPS**, **26 Plate Overcharge**, **5 Refund**, **2 Misread**, and **2 Duplicate**, with **zero Review**. On the calculated side, **1,573 linked passages + 1,440 unbilled passages = 3,013 unique passages**. Zero Review means each line has a specific outcome. The unverified lines still carry open evidence gaps.

## 4. How to read the billed and calculated totals

The figures below are from the checked-in October comparison CSV. All amounts are in USD.

| Rows included | Invoice amount | Calculated reference |
| --- | ---: | ---: |
| All **2,979** invoice rows, including credits | $16,979.34 | $11,098.17 from the rows with a reference |
| **1,575** invoice rows with a reference amount, including two duplicates | $10,461.96 | $11,098.17 |
| **1,573** primary rows linked to distinct calculated passages | $10,430.50 | $11,065.54 |

On the primary linked rows, the calculated reference is still **$635.04 higher** than the amount billed. That is the difference on this defined subset. It includes unverified references such as default-class prices, so it does not establish that the fleet was undercharged by that amount. The all-invoice figure includes charges with no calculated reference. The priced-row figure also carries each duplicate's reference amount for context. A GPS-derived trip total can include a further **1,440 unbilled passages** in this run.

For a single priced row the usual delta is **billed minus expected**. A negative delta means the reference price is higher. Duplicate and Misread rows use the full billed charge as their delta. A missing reference stays blank in the CSV. To investigate a large difference, start with the source invoice, follow `matched_toll_event_id` to the calculated crossing, and check `reason_code`, `class_source`, `billing_method_assumed`, and the tag and plate rates. The dashboard's priced-row subtotal and the primary-passage figures answer different questions.

## 5. Trace an invoice from the original row to the trip

Use the **run ID and transaction ID** to find the invoice in the portal or CSV. Look at the toll timestamp and posting date, then use the unit, billed plaza, and reason code to understand how it was classified. When there is a link, `matched_toll_event_id` identifies the passage and `matched_trip_id` identifies the trip. A duplicate uses `duplicate_of_transaction_id` and `duplicate_candidate_event_id`. For a missing link, the GPS and plaza evidence explain whether the issue is coverage or an unresolved candidate. The [codebase guide](tollmatch-codebase-guide.md#mongodb-records-and-join-keys) lists the MongoDB collections and join keys.

Use a **full run** to generate new trip boundaries and prices. Use **compare-only** to re-evaluate invoices against stored trips and events, and **compare-only preview** to inspect the counts without publishing them. Follow the [runbook](tollmatch-runbook.md) for commands and export checks.

### Check the records in MongoDB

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
