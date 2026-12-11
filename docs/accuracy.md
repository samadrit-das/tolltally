# TollTally Day 3 — Accuracy Checks

Whole-day TollGuru is a diagnostic baseline, not ground truth. Dashboard baselines need verification.

Run `GET /api/day3/analyze?vehicle=<vehicle_id>&date=YYYY-MM-DD` for an independent whole-day, Day 2 and fixed 30-minute comparison. The response records the number of segments, errors, currency and totals. Incomplete strategies have null totals, and a cost delta requires comparable currencies. Pass `retry=true` to rerun a cached analysis.

Set `DAY3_DEBUG_SEGMENTS_DIR=../results/day3_failed_segments` to export the exact failed GPS requests, along with gap, speed and stationary diagnostics in the report. Compose sets this directory automatically. The useful checks for HTTP 500 map-matching failures are discontinuities, time gaps, unexpected speeds, stationary GPS noise and whether larger traces need a different upstream workflow. TollGuru lists route generation failures among its GPS Tracks errors. [TollGuru troubleshooting](https://tollguru.com/toll-api-docs/content/after/errors-and-troubleshooting)

Verified entry and exit times can identify a split inside a ticket-road visit, including a long stop. Repeated visits remain separate. When useful, the report includes additional ticket-aware comparisons using the verified intervals. The primary Day 2 and 30-minute results remain the measured independent strategies. Unresolved visits keep missing details and appear in `ticket_evidence`. Use the experimental output directory to write `day3_summary.csv` and `day3_accuracy.md`.

## Offline trace diagnostics for 921744111967402 on 2026-12-02

The repository sample contained 7,303 points for this UTC day. The existing engine retained all 7,303 and detected three trips. The normalized tracks had strictly increasing timestamps and no legs over 160 km/h. The first trace contained long stationary stretches, while the third covered 614.428 km in one request. Both are relevant when investigating the reported 500, but the offline checks cannot attribute that error to a specific trace. TollGuru documents asynchronous requests for very long GPS tracks. [TollGuru GPS Tracks documentation](https://tollguru.com/toll-api-docs?requestEditable=true)

| Trip starts (UTC) | Points | Distance (km) | Gaps over 5 min | Steps under 5 m | Max speed (km/h) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 00:00:01 | 1,136 | 8.256 | 53 | 1,033 | 121.2 |
| 12:02:50 | 2,031 | 302.494 | 8 | 56 | 130.6 |
| 16:27:13 | 4,136 | 614.428 | 5 | 114 | 126.9 |

The following sections preserve vehicle/day observations from before the integration tests.

## 911519658998044 — 2026-12-02

| Strategy   | Status   | Segments | Toll count | Toll cost |
| ---------- | -------- | -------: | ---------: | --------: |
| whole_day  | complete |        1 |          1 |       8.0 |
| day2       | complete |        3 |          1 |       8.0 |
| thirty_min | complete |       48 |          1 |       8.0 |

Dashboard comparison: not_available.

- Day 2 skipped 1 small/stationary segments; compare without discarding segments when auditing toll accuracy.

## 912346718091437 — 2026-12-02

| Strategy   | Status   | Segments | Toll count | Toll cost |
| ---------- | -------- | -------: | ---------: | --------: |
| whole_day  | complete |        1 |          1 |     16.22 |
| day2       | complete |        3 |          1 |     16.22 |
| thirty_min | complete |       48 |          0 |       0.0 |

Dashboard comparison: not_available.

- thirty_min differs from whole-day; segmentation, map-matching, or ticket-road continuity may explain this. Review toll IDs and road names.
- Ticket tolls detected without reliable entry+exit timestamps; automatic toll-safe split cannot be guaranteed.
