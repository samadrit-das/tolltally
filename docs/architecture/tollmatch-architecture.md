# TollMatch pipeline architecture

```mermaid
flowchart LR
    GPS["GPS points<br/>MongoDB or Parquet"]
    INV["Invoice lines<br/>MongoDB or CSV"]
    VEH["Vehicle configuration"]
    TG["TollGuru"]

    subgraph PY["TollMatch Python CLI"]
        direction TB
        PREP["Validate GPS and group by unit"]
        TRIP["Reconstruct trips<br/>Existing TollTally trip engine"]
        PRICE["Price trips and extract toll events"]
        NORMALIZE["Normalize invoice units, plazas,<br/>toll timestamps and amounts"]
        MATCH["Reconcile invoice lines<br/>Assign status, delta and reason"]
        EXPORT["Generate CSV and Excel reports"]
    end

    DB[("MongoDB · results by run_id<br/>Trips, GPS gaps, toll events,<br/>reconciliation rows, quality and run totals")]
    API["TollTally Rust API"]
    PORTAL["TollMatch portal<br/>Summary, invoices and trip evidence"]
    FILES["CSV and Excel files"]

    GPS --> PREP --> TRIP --> PRICE
    VEH --> TRIP
    PRICE <-->|"GPS trace and vehicle class / toll events and rates"| TG
    INV --> NORMALIZE --> MATCH
    TRIP -->|"Trips and GPS gaps"| DB
    PRICE -->|"Events and provider responses"| DB
    DB -->|"Trip, gap and toll evidence"| MATCH
    MATCH -->|"Updated reconciliation, quality and totals"| DB
    DB -->|"Saved results"| EXPORT --> FILES
    DB --> API --> PORTAL
```

| Command | Flow |
| --- | --- |
| `python main.py` | Load inputs, reconstruct trips, price them, reconcile invoices and export reports. |
| `python main.py --price-existing-trips --run-id RUN_ID` | Load saved trips and their GPS traces, call TollGuru, then reconcile and export. |
| `python main.py --compare-only --run-id RUN_ID` | Reconcile invoice lines against saved trips and pricing, update the run's MongoDB results, and regenerate the exports. The open portal overview refreshes every 15 seconds. |

The trip engine uses stop and discontinuity rules to build trips. TollMatch records GPS gaps separately as evidence for reconciliation. Invoice normalization uses the toll transaction timestamp and applies a source timezone profile where configured. The matcher compares the normalized invoice with GPS-derived toll events and records one status per invoice line.

See the [pipeline audit and API reference](../tollmatch-audit.md) for implementation details and known limitations.
