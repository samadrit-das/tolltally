# Five ranked TollTally improvements

The ranking puts confidence in reported costs first, followed by investigation workflows and spending analysis. The evidence comes from the original product walkthrough, saved exports, and offline diagnostics. [Product notes](tolltally-notes.md#confusing-missing-slow-or-potentially-improved)

## 1. Show which rate determines the trip total

**Evidence.** One archived trip had a **$57.79 provider minimum** and a **$111.83 provider maximum**. In the December 1–2 export, **53 of 212 trips** had unknown express-lane amounts. [December 1–2 reconciliation](mapup-reconciliation.md)

**Change.** Label the displayed total with its applied rate and currency. Show the source of that total, such as a provider route-level tag rate, alongside any alternate rates and express-lane amounts. Pass when trip detail and CSV agree on the amount and rate basis, and both distinguish unknown express charges from $0.

## 2. Explain GPS gaps and their effect on toll totals

**Evidence.** A December 2 offline trace retained all **7,303 GPS points** and produced three trips. The trips had **53, 8, and 5 gaps** longer than five minutes. The gap counts measure sampling interruptions. [Offline trace diagnostics](accuracy.md#offline-trace-diagnostics-for-921744111967402-on-2026-12-02)

**Change.** Add a GPS quality view that shows the gap timeline, affected trips, and pricing status. Link each flag to its trip and show whether the toll total is complete, partial, or unavailable. Pass when a manager can open a flag and see the gap duration, affected trip, and pricing status in one view.

## 3. Explain the vehicle counts on both screens

**Evidence.** The walkthrough recorded **67 vehicles** on the Dashboard and **92 active vehicles** in Vehicle Settings, a difference of **25**. The original screenshot filters were unverified. The current navigation marks the Dashboard as date-scoped and Vehicle Settings as independent of that date picker. [Product notes](tolltally-notes.md#confusing-missing-slow-or-potentially-improved), [navigation configuration](../frontend/lib/navigation.ts)

**Change.** Name the population on each count, such as vehicles with trips in the selected period and active configured vehicles, after confirming the underlying definitions. Pass when each count links to the records included under its own scope.

## 4. Preserve context from the Dashboard to a toll transaction

**Evidence.** **12 of 32 archived trips** crossed a UTC date boundary. The API assigns trips to their UTC start day and dates transactions by the event timestamp when available. [Archived snapshot](../results/mapup_mongo_snapshot.json), [trip API](api.md#detection-and-calculation)

**Change.** Add direct links from Dashboard to Vehicle to Trip to Transaction. Carry the selected date range and record IDs in the URL, and make the trip date and transaction date visible. Pass when a linked overnight trip opens its next-day transaction and the original date range survives refresh and back navigation.

## 5. Rank roads by toll spend and show toll cost per kilometre

**Evidence.** Grouping **45 archived USD toll events** by road put Pennsylvania Turnpike first at **$49.57 across 15 events**, followed by Ohio Turnpike at **$36.50 across 3 events**. These are totals for the archived sample. [Archived toll events](../results/mapup_mongo_snapshot.json)

**Change.** Add a road-spend ranking with links to the contributing transactions. Show toll cost per kilometre for vehicles and trips using comparable spend and GPS distance for the same period. Pass when a road total matches the sum of its listed charges and the per-kilometre view shows the distance and coverage used for the calculation.
