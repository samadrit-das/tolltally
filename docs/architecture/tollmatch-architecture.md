# TollMatch architecture

TollMatch reconciles agency invoice lines against toll passages calculated from fleet GPS. A Python job runs the comparison and saves the results by `run_id`. The TollTally API serves those results to the portal. The same run produces files for offline review.

## High-level data flow

```mermaid
flowchart LR
    GPS["Fleet GPS<br/>MongoDB or Parquet"]
    INV["Agency invoices<br/>MongoDB or CSV"]
    FLEET["Fleet configuration and<br/>reviewed plaza evidence"]

    subgraph PY["TollMatch Python pipeline"]
        TRIP["Clean GPS and reconstruct trips<br/>Shared TollTally trip engine"]
        PRICE["Calculate toll passages<br/>and rates"]
        NORM["Normalize invoice IDs,<br/>amounts, and UTC times"]
        REC["Verify plazas, assign passages,<br/>and classify invoice lines"]
    end

    TG["TollGuru"]
    DB[("MongoDB · tollmatch<br/>Trips, GPS evidence, passages, plaza maps,<br/>class prices, results, and run totals")]
    API["TollTally Rust API"]
    WEB["TollMatch portal"]
    FILES["CSV, Excel, and JSON audit"]

    GPS --> TRIP --> PRICE --> REC
    INV --> NORM --> REC
    FLEET --> TRIP
    FLEET --> REC
    PRICE <-->|"GPS trace and class / passages and rates"| TG
    REC <-.->|"Optional class repricing on cache miss"| TG
    TRIP -->|"Trips and GPS gaps"| DB
    PRICE -->|"Passages and original prices"| DB
    DB -.->|"Saved evidence for compare-only replay"| REC
    REC -->|"Invoice results, unbilled passages, and audit evidence"| DB
    DB --> API --> WEB
    DB -->|"Saved rows"| FILES
    REC -->|"Comparison audit"| FILES
```

The solid path shows the main processing and reporting flow. Dashed paths show reuse of saved evidence and the optional TollGuru requests for missing class quotes.

## What passes between stages

| Stage | Output |
| --- | --- |
| Input normalization | GPS points grouped by unit and invoice lines with text identifiers, UTC transaction timestamps, and decimal amounts. A source timezone profile handles invoice clocks that were labeled UTC before conversion. |
| Trip reconstruction and pricing | Trip boundaries, a reference to the source GPS, GPS gaps, and one calculated event per toll passage. Closed-road events retain entry and exit details. |
| Reconciliation | A one-to-one assignment between invoices and passages where the evidence supports one. Each invoice receives a match type and reason. Unused unique passages form a separate unbilled set. |
| Serving and export | The Rust API reads MongoDB for the portal and its CSV download. The CLI generates the reconciliation CSV, Excel workbook, and, in compare-only mode, a JSON audit. |

## Execution modes

| Mode | What it does |
| --- | --- |
| Full run | Loads source inputs, reconstructs trips, calculates toll passages, and reconciles invoices. |
| Price saved trips | Loads the GPS referenced by existing trips, recalculates provider events, then reconciles the invoices. |
| Compare only | Reuses saved trips and priced events. It checks raw GPS near invoice times, assigns passages, and refreshes the run results. |
| Compare-only preview | Runs the comparison and prints totals and reasons without changing the saved MongoDB run. |

Class repricing is an opt-in part of compare-only. It uses saved GPS traces and caches quotes by run, trip, and axle class. The resulting rates are aligned to the original passages by plaza and time, preserving the existing trip and event IDs.

Continue with the [codebase guide](../tollmatch-codebase-guide.md) to find the implementation, or the [runbook](../tollmatch-runbook.md) to replay and verify a run.
