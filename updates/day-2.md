# Day 2 Update — TollTally Engineering Challenge

**Date:** December 11, 2026  
**Status:** Core trip detection implemented; backend integration in progress.

1. Built a Python-based trip detection engine to convert raw vehicle GPS coordinates into individual journeys.
2. Implemented GPS cleaning, stationary-stop detection, GPS gap analysis, and vehicle-specific trip-splitting thresholds.
3. Added adaptive stop-threshold selection using Otsu's method, with fallback thresholds based on vehicle class.
4. Created a Rust Axum endpoint (`POST /api/trips/detect`) to retrieve vehicle configurations and GPS coordinates from MongoDB and pass them to the Python engine.
5. Implemented a JSON-based Rust–Python bridge (`trip_bridge.py`) to return detected trips with deterministic trip IDs, timestamps, distances, and GPS traces.
6. Added MongoDB upsert logic for storing detected trips while reducing duplicate records on repeated processing.
7. Integrated the existing vehicle and GPS import workflow with the trip-detection architecture. Python handles preprocessing, while Rust manages MongoDB operations.
8. Tested the Python trip-splitting logic using sample GPS data and unit tests. The core segmentation logic is functioning as expected.
9. **Challenges:** Integrating trip-level TollGuru calculations, handling routing failures, and keeping trip and toll records consistent during recalculation.
10. **Next steps:** Complete end-to-end Rust–Python–MongoDB verification, send stored trips individually to TollGuru, persist normalized toll transactions, and generate `results/trips.csv` and `results/tolls.csv`.

## Architecture

`Vehicle/GPS Import → MongoDB → Rust Trip Detection Endpoint → Python Trip Engine → MongoDB Trips → TollGuru Calculation → Toll Persistence`

## Key Learning

Trip detection requires more than a fixed time gap. Vehicle class, stationary behavior, GPS signal loss, and noisy coordinates must be considered to avoid creating incorrect trip boundaries.

**Day 2 checkpoint:** The core trip segmentation engine is implemented. Full trip-to-toll processing and persistence remain integration tasks.
