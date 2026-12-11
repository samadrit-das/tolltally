# Backend implementation notes

- Rust owns persistence and HTTP contracts. Python retains data validation, trip segmentation and Day 3 comparison logic. The Day 2 engine, including its thresholds, stop detection and Otsu calculations, was kept as provided.
- Trip identities come from the existing engine. Rust fingerprints the route GPS and TollGuru vehicle configuration, initializes pending totals, retains current published results during unchanged reprocessing, and reconciles superseded trips and charges.
- Canonical charges use individual upstream toll events. Ticket start and end values are copied when available. Full response documents remain available for diagnosing missing fields and cache replay.
- Dates use UTC. The GPS backfill preserves older source timestamps and adds indexed BSON companion fields.
- The smoke test uses a separate MongoDB database, fixture files and a loopback TollGuru stub. It never invokes a live key. The original Next.js mock view models are outside the backend changes.

See [API contracts](docs/api.md), [database details](docs/database.md), and [test commands](README.md#verify-locally).
