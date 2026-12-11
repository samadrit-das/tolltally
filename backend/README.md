# TollTally backend

From this directory, run `cargo run --bin tolltally` to start Axum. The service starts Python processors for imports, Day 2 trip detection, and Day 3 analysis. Rust owns MongoDB persistence and per-trip TollGuru processing.

See the [root README](../README.md) for prerequisites, environment setup, Compose, tests and the local Lambda adapter. See the [API contract](../docs/api.md) for requests and response examples.
