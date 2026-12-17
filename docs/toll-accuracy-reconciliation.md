# December toll reconciliation

The December 1–16 reference export has 72 rows totaling $1,479.36 in the **Min toll** column. The historical application export has 53 rows totaling $1,313.75 in its `toll_cost` column. The nominal difference is $165.61, and the sum of absolute differences by vehicle is $252.73. Both exports contain 26 vehicles, and 19 have equal historical totals. The reference export has no currency column, so the comparison assumes USD for its amounts. The application export lacks a provider minimum column and historical `priced_vehicle_type`. Dollar differences based on these exports use different or unverified price bases.

The GPS import report contains at least one accepted timestamp in all 72 reference windows. Seventy-one windows overlap a completed application trip. GPS presence indicates that the importer accepted an observation in that window. It does not measure continuous GPS coverage or establish that an observation was present in a particular archived provider request. The trip exports cannot establish event recall or precision because reference event identifiers and times are absent. The accompanying JSON contains UTC trip-start daily differences and coverage counts, and the CSV records UTC windows, evidence and matching groups. Application group totals appear once, even when a physical journey overlaps several short reference records.

A separate replay of the raw December Parquet data found clean GPS observations and at least one detected physical trip in all ten reference windows for the priority vehicles. Under continuous processing, the baseline, current rules, and an experimental policy suppressing ambiguous-silence splits all produced the same trip counts, respectively 4, 4, and 8 for the vehicles listed below. The experiment provides no evidence for changing the stop thresholds on this dataset. It does not verify map matching or toll-event recall.

| Priority vehicle | Historical difference | Findings |
| --- | ---: | --- |
| `976266029351344` | $103.14 | The $103.14 reference window contains 2,744 accepted GPS timestamps. The overlapping completed application trip also covers the preceding $62.07 reference record. MongoDB has all eight events returned for that priced request, which used `5AxlesTruck`. A second overlapping request returned zero events. The exports cannot establish which crossings the provider omitted or why. |
| `901286213253844` | $57.79 | Two overlapping requests used `5AxlesTruck` and returned HTTP 200 with three events and $57.79 in both tag and provider minimum prices. The old normalizer rejected both because the first ticket had no individual price. MongoDB currently holds `901286213253844_20261201T082423Z_c9a9420e33` as failed, with no successful-response cache document. Offline replay of its exact archived response yielded $57.79 and retained all three events, including the unpriced ticket. Its total cannot be allocated to an individual reference window by timestamp overlap alone. |
| `975230710420972` | $48.24 | Two reference windows totaling $90.66 overlap a long application journey with a provider minimum of $42.42. MongoDB has all 10 events returned by that `3AxlesTruck` request, and the two reference windows contain 176 and 3,127 accepted GPS timestamps. The remaining discrepancy needs a comparison of reference and provider event locations or ticket continuity. |

## Pricing and persistence

Segmentation still uses axle-class stop thresholds independently of the provider vehicle type. The Python engine and bridge preserve a five-axle provider class. The Rust requests already used the explicitly configured five-axle class, which is confirmed for the archived priority-vehicle request. A generic truck with a known axle count now resolves before the legacy trip hint. The local December audit found zero explicit priced-class mismatches among saved trips with a supported vehicle configuration. It covered 16 saved trips and 25 archived responses for the three priority vehicles. Matching exact active cache records to the legacy export established six comparable overlap groups, with $159.38 summed absolute error across those groups. That subset is not a fleet accuracy estimate. A missing `priced_vehicle_type` is unverified evidence.

The route price is selected once per currency. Whole-route prices are preferred in this order: tag, cash, plate, prepaid card, secondary tag, credit card, and an unspecified price only if explicitly supplied for the whole route or consistently at all events. A route-level amount and its individual events are alternative representations of the same price and must not be added. The provider's minimum and express-lane prices are retained separately. Express is added to the comparison only when a separate express amount is available or the upstream route explicitly indicates none. A partial ticket prefix uses only the selected events and their rates. A prefix without independently confirmed pricing is recorded for review. [TollGuru response fields](https://tollguru.com/toll-api-docs?requestEditable=true)

Ordinary repricing works with standalone MongoDB. It writes a deterministic, versioned event set before conditionally publishing the matching hash on the trip document. Old or partially staged event sets are excluded by the canonical query. Previous prices and raw responses remain available for audit. Ticket replacements use the existing MongoDB transaction flow and require a replica set or sharded deployment.

## Reproduce the comparison

```powershell
python -B backend/processors/reconcile_tolls.py `
  --reference '<MapUp December CSV>' --application '<application trips CSV>' `
  --reference-currency USD --gps-import-report '<GPS import report CSV>' `
  --processing-report '<toll processing report CSV>' --log results/tolltally.log `
  --mongo-audit results/toll_accuracy_mongo_audit.json `
  --segmentation-audit results/toll_accuracy_segmentation_audit.json
```

For a safe normalization migration, review the active trip ID and current class first. The following call repairs exactly one trip from a matching cached response. It returns `409` on a cache miss without making a provider call.

```powershell
Invoke-RestMethod 'http://localhost:8080/api/trips/901286213253844_20261201T082423Z_c9a9420e33/recalculate?cache_only=true' `
  -Method Post
```

For the historical failure, the response was found in the log. Its presence in the current successful-response cache is unverified. On a cache miss, check that only one of the similar source IDs is active before approving a bounded provider request. To repair legacy midnight fragments, detect the affected UTC range, review the resulting IDs, and then price only the changed canonical trips. After verification, export trips again and rerun the report. The refreshed export supplies comparable prices and priced vehicle types. The historical report cannot establish a post-deployment fleet total.
