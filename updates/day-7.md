# Day 7 Update — December 23, 2026

- Fixed compare-only so the saved October run reloads source invoices and applies the reviewed timezone profile before reconciliation.
- Reran reconciliation for `tm_208a9d833c04d2f16aafba6a` using the existing trips and prices. Matched rows rose from 3 to 512 out of 2,979, or 17.2%.
- Updated the run's reconciliation records and totals in MongoDB and regenerated its CSV and Excel reports.
- Added a 15-second refresh to the open portal overview so it can pick up updated reconciliation results.
- Documented the [TollMatch pipeline architecture](architecture/tollmatch-architecture.md).
