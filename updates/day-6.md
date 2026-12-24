# Day 6 Update — TollMatch portal and audit

- Added portal views for run summaries, invoice discrepancies, units, trip maps, unbilled tolls, and data quality, backed by Rust API endpoints.
- Added CSV export and CLI modes to price saved trips or compare invoices using saved toll events.
- Reviewed the October run and found invoice clock times labeled UTC that aligned with local toll-event times. Prepared timezone rules for the October feed and added timestamp extraction from ticketed toll endpoints.
- Updated vehicle configuration handling to use the unit's available class and default to five axles when the class was missing or unsupported.
