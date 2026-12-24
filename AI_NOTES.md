# Backend implementation notes

- Rust owns persistence and HTTP contracts. Python handles data validation, trip segmentation, and Day 3 comparisons. The original trip engine was retained as the integration point. Later changes standardized stop detection and added safeguards for tickets that span a stop.
- Trip identities come from the existing engine. Rust fingerprints the route GPS and TollGuru vehicle configuration, initializes pending totals, retains current published results during unchanged reprocessing, and reconciles superseded trips and charges.
- Toll records preserve individual upstream events, including ticket entry and exit when available. The dashboard, Trips, and Transactions use the published trip price for their shared headline total. Full provider responses remain available for diagnostics and cache replay.
- Dates use UTC. The GPS backfill preserves older source timestamps and adds indexed BSON companion fields.
- The smoke test uses an isolated MongoDB database, fixtures, and a local TollGuru stub. It runs without a live API key.

## AI retrospective

### Where AI helped

- Traced the inconsistent headline totals to different inputs. The dashboard displayed provider minimums, while Transactions summed individual events. AI helped consolidate all three pages onto the published trip price and the same trip count. A shared-date browser check displayed **$2,447.48 across 680 trips** on all three pages. [API contract](docs/api.md#dashboard-reads)
- Reproduced the ticket split in a controlled test. A mocked 60-minute GPS gap now rejoins only when the provider response places ticket entry before the gap and exit after it. The regression also checks that an entry-only response leaves the split in place. [Trip engine tests](backend/tests/test_trip_engine.py)
- Used the saved GPS, trips, and toll events to test whether timestamp handling affected TollMatch results. The replay exposed a five-hour discrepancy on one invoice and identified nested ticket timestamps the normalizer was missing. [TollMatch audit](docs/tollmatch-audit.md)

### Where AI was wrong or needed correction

- AI initially pursued the 30-minute cutoff as the likely explanation for most missing ticket dollars. Archived cases showed two of the largest shortfalls at gaps of **five and six seconds**. The longer-stop fix addresses one failure mode. The dollar recovery remains unverified. [MapUp reconciliation](docs/mapup-reconciliation.md#six-vehicles)
- AI initially moved the headline totals to a faster API query and treated the query improvement as sufficient. The first browser check still took **21.3 seconds** in the local development setup because the figures waited for client JavaScript. Server-rendering the initial figures brought the next local browser check to **0.62 seconds**. That measurement applies to the tested local setup.
- AI considered missing express charges as a possible explanation for the **$100.58** difference in the reported screenshots. The code review confirmed different pricing inputs. Attributing any part of the difference to express lanes requires charge-by-charge evidence. [December reconciliation](docs/toll-accuracy-reconciliation.md#pricing-and-persistence)

See [API contracts](docs/api.md), [database details](docs/database.md), and [test commands](README.md#verify-locally).
