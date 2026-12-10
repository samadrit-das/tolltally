# TollTally — Product Notes (Day 1)

**Project:** TollTally Engineering Challenge  
**Date:** 2026-12-10  
**Source:** TollTally dashboard screenshots provided for this challenge and MapUp engineering challenge brief.

## TollTally explained to a fleet manager in three sentences

TollTally uses a vehicle's GPS location history to identify the roads it drove and calculate toll charges for its journeys. It organizes the calculated tolls into transactions, trips, and vehicle-level totals so fleet managers can understand where money is being spent. Fleet managers can review toll trends, inspect journeys and spot records that need attention, such as trips with missing GPS data.

## How the data flows

```text
GPS data (vehicle_id, timestamp, latitude, longitude)
    ↓
Clean and group records by vehicle and time
    ↓
Split GPS history into trips, preserving ticket-toll entry/exit
    ↓
TollGuru GPS Tracks API (route + tolls + prices)
    ↓
Store original response, trips and toll transactions
    ↓
TollTally dashboard (summary, trips, transactions, units)
```

**Important:** The GPS Tracks API supplies toll computations; this challenge does not require building a tariff engine from scratch. A poorly chosen split point on a ticket/closed toll road can cause an incorrect total.

## Three most useful screens for a customer

### 1. Dashboard — fleet spending overview

- Shows summary indicators such as vehicles, tolls, toll trips, and overall spending.
- Shows spending trends and geographical summaries.
- **Customer benefit:** A fleet manager can quickly see the scale and direction of toll expenditure without examining individual records.

### 2. Trips — investigate a particular journey

- Lists journeys with timing and toll information; includes flagged trips.
- Trip-level details allow a manager to trace calculated charges back to a specific journey.
- **Customer benefit:** Helps explain or verify why a vehicle incurred toll expenses.

### 3. Transactions — understand individual toll charges

- Lists toll-related events and associated amounts.
- Screenshot views include GPS transactions, missing GPS, excluded tolls and categories such as tag, cash, plate and express-lane rates.
- **Customer benefit:** Makes individual toll costs searchable and easier to investigate.

## Other screens observed

| Screen | Main use |
|---|---|
| Units | Aggregates toll costs by vehicle; useful for finding high-cost units. |
| Vehicle Settings | Vehicle IDs, configurations, axle categories, plates/VINs where supplied, status, and related settings. |
| Upload Status / data imports | Shows import/processing state where available. |

## Confusing, missing, slow, or potentially improved

These are **observations and proposals**, not verified product bugs or performance test results.

1. **Dashboard vs vehicle-settings counts:** Screenshots showed 67 vehicles in one dashboard summary and 92 active vehicles in Vehicle Settings. They may use different date/filter criteria, but the difference should be explained in the UI.
2. **GPS problem severity:** The interface has missing-GPS/flagged categories; a manager could benefit from a single view explaining the problem, affected trips and whether a toll total is uncertain.
3. **Actionable cost insights:** Historical toll spending is visible; a ranking of most expensive roads and toll cost per kilometre could help identify what deserves investigation.
4. **Navigation between records:** A useful workflow is Dashboard → Vehicle → Trip → Toll Transaction, retaining date filters throughout.
5. **Transparency for calculated rates:** When multiple rates (tag/plate/cash/express) are shown, clearly indicate which rate is applied to each trip total.

### Not yet tested

- Actual page speed or performance: **not measured**.
- Whether the current product already implements every proposed improvement: **not verified**.
- Numerical alignment against the real TollTally system: **pending matched vehicle/day comparison**.

## Day 1 first API comparison

**Status:** Pending actual GPS dataset and API run.

| Item | Value |
|---|---|
| Vehicle ID | TODO |
| UTC date | TODO |
| GPS records submitted | TODO |
| TollGuru total | TODO |
| TollGuru toll count | TODO |
| TollTally total for same vehicle/day | TODO |
| Difference and possible explanation | TODO |

## Scope decision

For this challenge we will focus on GPS import, trip splitting, TollGuru calls, data storage, a consistent dashboard and a few evidence-based customer improvements. Toll auditing against actual provider invoices belongs to a separate workflow and is **not part of the supplied GPS-only dataset**.
