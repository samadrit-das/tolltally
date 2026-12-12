# Day 1 Update — TollTally Engineering Challenge

**Date:** 2026-12-11  
**Status:** Backend implementation and data import completed; TollGuru API integration implemented and under debugging.

## 1. Product Understanding and Documentation — Completed

- Reviewed the TollTally dashboard: Overview, Trips, Transactions, Units, and Vehicle Settings.
- Documented the GPS → trip splitting → TollGuru API → MongoDB → dashboard workflow in `docs/tolltally-notes.md`.
- Identified the importance of preserving ticket-road entry and exit within the same processed journey.
- Prepared the dataset validation and inspection checklist in `docs/data-check.md`.

## 2. Backend and Database Setup — Completed

- Set up the Rust backend using Axum.
- Configured local MongoDB using Docker.
- Implemented MongoDB initialization and collection/index creation.
- Established the backend project structure with separate modules for database initialization, imports, and toll calculation.
- Configured environment variables for MongoDB and TollGuru API integration.

## 3. Data Processing and Import — Implemented

- Implemented reusable Python-based CSV and Parquet processors, separate from the Rust API backend.
- Developed vehicle data validation, normalization, exact duplicate detection, and conflicting vehicle ID reporting.
- Implemented GPS data validation for coordinates, timestamps, duplicate records, GPS gaps, out-of-order records, and suspicious location jumps.
- Added GPS statistics and data-quality reporting.
- Implemented Rust endpoints for importing vehicle and GPS data into MongoDB.
- Added batch-based MongoDB writes, duplicate prevention, and import status reporting.

**Import endpoints:**

- `POST /api/import/vehicles`
- `POST /api/import/gps`

## 4. TollGuru GPS Tracks API Integration — Implemented, Debugging Ongoing

- Implemented vehicle-wise and date-wise GPS retrieval from MongoDB.
- Added GPS sorting by timestamp and CSV payload generation using `latitude`, `longitude`, and `timestamp`.
- Integrated the TollGuru GPS Tracks endpoint using Rust `reqwest`.
- Implemented vehicle configuration retrieval from MongoDB.
- Added support for processing selected vehicles or all vehicles, with a configurable API call limit.
- Implemented SHA-256-based GPS request caching to avoid repeating successful requests.
- Added logic to save successful API responses in MongoDB.
- Added a minimum GPS movement validation of 1 km before initiating TollGuru requests.

**Calculation endpoint:**

- `POST /api/tollguru/calculate`

## 5. API Testing and Debugging — In Progress

- Tested TollGuru requests using actual vehicle GPS data.
- Encountered and investigated `UNSUPPORTED_MAP_PROVIDER` (HTTP 400).
- Identified a possible inconsistency between the documented optional `mapProvider` parameter and the endpoint's validation behavior.
- Added `mapProvider=osrm` explicitly to requests.
- Encountered `ROUTING_ERROR` (HTTP 500) during GPS route processing.
- Analyzed GPS data containing long stationary periods and limited meaningful travel.
- Prepared sample CSV data for isolated API testing.
- Investigated GPS movement thresholds and possible routing-quality issues.

**Current blocker:** A successful TollGuru response has not yet been confirmed and saved.

## 6. Pending Work

- Complete the first successful TollGuru API request and verify the saved response.
- Finalize the actual dataset statistics in `docs/data-check.md`.
- Implement trip segmentation while preserving toll-road entry and exit continuity.
- Extract and store trips, toll transactions, and summaries from TollGuru responses.
- Compare one vehicle/day's calculated toll totals against the existing TollTally dashboard.
- Connect the Next.js frontend to backend APIs.
- Complete end-to-end validation and record the final working submission.

## 7. Next Action

1. Validate the TollGuru request using a known-good GPS track and vehicle configuration.
2. Resolve API routing issues and save the first successful response.
3. Implement trip segmentation and toll-aware processing.
4. Connect calculated results to the dashboard.
5. Update documentation with verified statistics and test evidence.

---

**Overall progress:** Backend infrastructure, data processing, MongoDB integration, and the initial TollGuru API pipeline are implemented. The primary remaining work is successful API validation, trip segmentation, response processing, and end-to-end integration.
