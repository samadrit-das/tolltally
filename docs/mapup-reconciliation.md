# December 1–2 MapUp reconciliation

The latest completed TollTally export contains 212 trips. The supplied MapUp export contains 72 records in the selected UTC start-date window. Timestamps with `Z` and Unix epoch milliseconds already denote UTC. Naive MapUp timestamps, if present, are interpreted in `America/Chicago`. The unlabelled reference prices are treated as USD.

| Pricing basis | TollTally export | MapUp | Application minus reference |
| --- | ---: | ---: | ---: |
| Minimum | $1,371.32 | $1,479.36 | −$108.04 |
| Maximum | $1,925.59 | $2,155.77 | −$230.18 |
| Express lane | $18.66 known | $25.66 | Incomplete coverage |
| Maximum with express | $175.17 known | $2,181.43 | Incomplete coverage |

All 212 application trips have a known minimum and maximum or are confirmed toll-free. Express and maximum-with-express have 53 application trips with unknown values. The reported known subtotals for those fields cannot be compared as fleet totals. The minimum and maximum come from independent provider fields. The selected payment-method charge remains separate. [TollGuru response fields](https://tollguru.com/toll-api-docs?requestEditable=true)

## Six vehicles

| Vehicle | Minimum difference | Evidence and disposition |
| --- | ---: | --- |
| `976266029351344` | −$103.14 | The archived $62.07 trip has eight active events before the $103.14 reference window. The next segment returned zero toll events. The candidate join passes the ticket guard at a five-second and seven-metre boundary, with 4,224 observations. Both constituent request fingerprints match storage. The exact joined result is absent from the supplied cache, so recovery is unverified. |
| `975230710420972` | −$48.24 | Two reference windows total $90.66. The archived route has ten active events totaling $42.42, and the next segment returned zero events. The join passes at six seconds and 33 metres, with 5,303 observations. Both constituent fingerprints match storage. The exact joined result is absent from the supplied cache, so recovery is unverified. |
| `991529207984758` | +$16.70 | Two events in the supplied window add to $8.61. Four events earlier in the same application journey add to $16.70. These times fall on November 30 in Chicago. |
| `936995532618185` | +$13.55 | The Newburgh-Beacon and Weston East charges belong to an earlier application trip and both occurred on November 30 Chicago time, outside the supplied windows. |
| `956867243725359` | +$8.20 | An early Saco event adds $5.20 outside the supplied windows. The York window contains an $8.80 event against a $3.80 reference minimum. The $2.00 reference window has no timed application event. MapUp identifiers or raw events are needed to establish event identity and the exact pricing cause. |
| `942357389492927` | +$4.89 | Four timed application events in the supplied windows total $17.92. An earlier Big Cabin event, on November 30 Chicago time, adds $4.89 outside those windows. |

The read-only snapshot includes active trip versions, raw provider event details, canonical events and stored GPS coverage for the six vehicles. No repeated canonical provider identity and timestamp was found in those six vehicles. MapUp's supplied export has no per-event IDs, so the report distinguishes time-window evidence from event-level missing or extra counts. An optional normalized event export allows the comparison script to match provider IDs, timestamps and currency one-to-one.

## Reproduce the dry run

```powershell
python -B backend/processors/compare_mapup.py `
  --reference '<MapUp trip export>' --application '<TollTally trip export>' `
  --snapshot results/mapup_mongo_snapshot.json --provider-env-file backend/.env `
  --currency USD --from 2026-12-01 --to 2026-12-02
```

The script reads files without contacting MongoDB or TollGuru. The provider endpoint is used only to reproduce request fingerprints. The CSV records the before-state comparison, and the JSON records trip price coverage, join checks and eligible billing changes. This dry run identified no verified billing replacement. An offline normalization test separately preserves the repaired $57.79 minimum, $111.83 maximum and unpriced ticket event. The new fields can be read from existing authoritative rate records without a migration or any historical billing write.

To verify either unresolved join, capture a backup, obtain its exact joined response under an explicitly approved call budget, and replay it in an isolated database. Compare the replacement trip IDs, event ownership, charges, currency, and all five pricing fields with the current canonical records before authorizing a targeted live recalculation. The window discrepancies alone provide no basis for dropping a charge.
