# Day 1 Update — TollTally Engineering Challenge

**Date:** 2026-12-10  
**Status:** Planning/documentation completed; implementation and data verification pending.

1. Reviewed the TollTally dashboard areas: overview, trips, transactions, units and vehicle settings.
2. Documented the GPS → trip splitting → TollGuru API → database → dashboard workflow in `docs/tolltally-notes.md`.
3. Selected Rust for data processing/backend and local MongoDB for storage; Next.js will provide the frontend.
4. Planned two reusable, database-independent processors: `vehicles_processor.rs` and `gps_processor.rs`.
5. Chosen approach: report and remove exact duplicates from the clean output; flag conflicting vehicle IDs and questionable GPS points.
6. Prepared the dataset inspection checklist in `docs/data-check.md`; actual counts require running on the supplied files.
7. **Pending:** Docker MongoDB setup, working import into MongoDB, and first GPS Tracks API call and saved response.
8. **Pending:** Compare one vehicle/day's API totals with the existing TollTally dashboard.
9. **Challenge note:** Toll-aware splitting must keep ticket-road entry and exit in the same processed journey.
10. **Next action:** Run the processors on the provided dataset, fill in measured statistics, make one cached API call, and tag the working Day 1 submission.
