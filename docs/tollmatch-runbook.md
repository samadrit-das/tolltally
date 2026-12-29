# TollMatch runbook

Use this guide to preview a comparison, publish the result for an existing run, and verify what the portal shows. The [architecture diagram](architecture/tollmatch-architecture.md) shows the data flow, and the [codebase guide](tollmatch-codebase-guide.md) maps each stage to its implementation.

## Replay saved trips and prices

Run these commands in PowerShell from the repository root. Replace the run ID and invoice count when processing a different run.

```powershell
Set-Location backend-tollmatch
$run = 'ticket-bridge-20261224-211017'
$expected = 2979

python main.py --compare-only --preview --run-id $run --expected-invoices $expected
```

The preview reads saved trips and passage events, reloads invoices and nearby GPS, and uses available class quotes. It prints the category counts, reason codes, class sources, and unbilled count. `--expected-invoices` stops the run if the selected invoice input count differs. Preview leaves MongoDB unchanged and can write a row-level comparison when you add `--changes-csv results/status-changes.csv`.

Once the preview represents the intended input, publish the full run.

```powershell
python main.py --compare-only --run-id $run --expected-invoices $expected
```

The command updates the saved reconciliation for that run and prints the export paths. Copies of earlier audit files belong in a separate folder if you need to retain the original baseline. Use date filters with `--preview` to investigate a subset. A saved comparison replaces the reconciliation for the run with the selected rows.

### Choose a different input or pricing path

| Situation | Entry point |
| --- | --- |
| Supply a different invoice file | Add `--invoice path/to/invoices.csv` to compare-only. |
| Select a different MongoDB invoice source | Add `--invoice-db DB --invoice-collection COLLECTION`. Use `--trips-db DB` when the saved run is in another database. |
| Supply invoice clocks recorded in local time | Add `--invoice-timezone-map path/to/profile.json`. The recognized October feed gets its reviewed profile automatically. Use `--gps-timezone` for a GPS source with naive local timestamps. |
| Use explicit fleet axle counts | Add `--vehicle-collection COLLECTION` if the run metadata does not already identify the fleet master collection. |
| Request missing class quotes for linked passages | Add `--reprice-classes` to a full compare-only replay. This uses the configured TollGuru endpoint and sends saved GPS traces for uncached quotes. Existing quotes are reused. |
| Recalculate all passage events from saved trips | Run `python main.py --price-existing-trips --run-id RUN_ID`. This calls TollGuru using the fleet axle class when available and the saved trip configuration otherwise, then reconciles the invoices. |
| Build trips and passages from a fresh input | Run `python main.py` for MongoDB inputs, or pass both `--gps path/to/gps.parquet` and `--invoice path/to/invoices.csv`. |

### Check official agency rates

The [official rate catalog](../backend-tollmatch/reconciliation/official_agency_rates.json) is loaded automatically. Pass `--rate-table PATH` to use a reviewed catalog instead. Entries carry a source URL, local timezone, effective date range, and plaza or entry and exit identifiers. The catalog also records source leads for agencies whose rates still need a plaza crosswalk or other evidence. Its `until` date is exclusive.

The invoice details, audit, and exports report the official check alongside the provider comparison. A published amount can become the expected charge when the invoice has a linked passage, a verified fleet axle class, and a known billing method, and the applicable schedule is unique. If height, an account discount, direction, or a similar condition is unresolved, a published amount remains a reference. A default or inferred axle class stays unverified. The amount on the invoice never selects the official rate. For confirmed tag or plate billing that is absent from the invoice extract, pass a reviewed transaction evidence file with `--evidence PATH`.

Reuse the saved trips and provider events with the compare-only command above. Add `--reprice-classes` to the full comparison if you also want missing axle quotes from TollGuru. `--price-existing-trips` refreshes every provider quote from saved GPS and trip boundaries.

Install this pipeline's dependencies with `python -m pip install -r requirements.txt` from `backend-tollmatch`. Its default MongoDB database is `tollmatch`. The Rust API reads `tollmatch` by default and can be pointed at another database using `TOLLMATCH_DB`. External pricing uses `TOLLGURU_API_URL` and `TOLLGURU_API_KEY`.

## Verify a published run

The command writes these artifacts under `backend-tollmatch/results` unless you pass `--output-dir`.

| File | What to inspect |
| --- | --- |
| `tollmatch_comparison_<run_id>.csv` | One row per invoice. Filter on `match_type`, `reason_code`, `subtype`, or `disputable`. |
| `tollmatch_comparison_<run_id>.xlsx` | Reconciliation and summary sheets, plus unbilled tolls, quality issues, and trip evidence. |
| `tollmatch_audit_<run_id>.json` | Before and after counts, reasons, subtypes, class sources, cache activity, plaza verification, unbilled reasons, and up to 10 examples per match type. |

Confirm that every invoice has a status, there are no `Review` rows, and each linked event is assigned once. Check that the number of linked passages plus unbilled passages equals the number of unique passages. Confirm that `unverified` rows have `disputable=false`. The audit counts are for the comparison scope. The portal can show a smaller subset when filters are active.

For the validated October run, **2,979 invoices** were classified with **zero Review**. The passage check reconciled **1,573 linked + 1,440 unbilled = 3,013 unique passages**. The `Matched` status combines **611 GPS+Rate Matches** and **97 Rate Matches**. [October run audit](../backend-tollmatch/results/tollmatch_audit_ticket-bridge-20261224-211017.json)

If the Rust API is running locally, compare the portal counts with the saved CSV.

```powershell
$rows = Import-Csv "results/tollmatch_comparison_$run.csv"
$rows | Group-Object match_type | Select-Object Name, Count
$rows | Where-Object status -eq 'Review' | Measure-Object

$api = 'http://127.0.0.1:8080/api'
(Invoke-RestMethod "$api/fleet/$run/insights").types
```

## Investigate an unexpected result

| Symptom | What to check |
| --- | --- |
| The command cannot find the run or its prices | Verify the run ID and `--trips-db`. A compare-only replay needs saved trips and either saved events or completed provider pricing for a trip with no events. |
| Invoice times are consistently early or late | Compare the raw invoice clock, the normalized UTC value, and the toll event timestamp. Check the source timezone profile before changing a matching window. |
| A row is `Unmatched / unverified` | Read its `reason_code`. A missing plaza link, conflicting direction, competing assignment, or a difference against the default class calls for different evidence. |
| A plate overcharge is ineligible for dispute | Check `billing_method_assumed`, `class_source`, and `disputable`. An amount equal to a plate rate can flag a line while the actual billing method remains unknown. |
| The portal total differs from the CSV | Confirm the same database and run ID. Clear date, unit, and match-type filters, and compare the portal with the `insights` response. |

## Regression checks

From `backend-tollmatch`, run the Python pipeline tests.

```powershell
python -B -m unittest discover -s tests
```

From `backend`, run the shared trip-engine tests and compile the API integration test.

```powershell
python -B -m unittest discover -s tests -p test_trip_engine.py
cargo check --test tollmatch
```

The live Rust test needs a populated MongoDB run with invoice and trip evidence. From `backend`, set `TOLLMATCH_TEST_RUN` to that run ID and use `cargo test --test tollmatch -- --ignored`.
