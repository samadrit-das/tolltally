use axum::{
    extract::{Multipart, Path as RoutePath, State},
    http::StatusCode,
    response::sse::{Event, KeepAlive, Sse},
    Json,
};

use mongodb::{
    bson::{doc, oid::ObjectId, Bson, Document},
    Database,
};

use futures::{stream, StreamExt, TryStreamExt};
use serde::{Deserialize, Serialize};
use serde_json::Value;

use std::{
    collections::BTreeSet,
    convert::Infallible,
    path::{Path, PathBuf},
    process::Stdio,
    sync::LazyLock,
    time::{Duration, Instant},
};

use crate::api;
use crate::day2_routes::DetectTripsResponse;
use tokio::{
    io::{AsyncBufReadExt, AsyncReadExt, AsyncSeekExt, AsyncWriteExt, BufReader},
    process::Command,
    task::JoinSet,
};

const MIB: usize = 1024 * 1024;
type Progress = Option<(String, Value)>;
static IMPORT_PROGRESS: LazyLock<tokio::sync::watch::Sender<Progress>> =
    LazyLock::new(|| tokio::sync::watch::Sender::new(None));
pub const MAX_VEHICLE_UPLOAD: usize = 64 * MIB;
pub const MAX_GPS_UPLOAD: usize = 500 * MIB;
pub const MULTIPART_OVERHEAD: usize = 64 * 1024;

type ApiError = (StatusCode, String);

pub async fn events(State(db): State<Database>) -> impl axum::response::IntoResponse {
    let mut updates = IMPORT_PROGRESS.subscribe();
    let name = db.name().to_owned();
    let initial = progress_event(&updates.borrow_and_update(), &name);
    let changes = stream::unfold((updates, name), |(mut updates, name)| async move {
        updates.changed().await.ok()?;
        let event = progress_event(&updates.borrow_and_update(), &name);
        Some((Ok::<_, Infallible>(event), (updates, name)))
    });
    (
        [("x-accel-buffering", "no")],
        Sse::new(stream::once(async move { Ok(initial) }).chain(changes))
            .keep_alive(KeepAlive::new().interval(Duration::from_secs(15))),
    )
}

fn progress_event(progress: &Progress, database: &str) -> Event {
    let data = progress
        .as_ref()
        .filter(|(name, _)| name == database)
        .map_or_else(|| "null".to_owned(), |(_, value)| value.to_string());
    Event::default().event("import-progress").data(data)
}

fn publish_progress(db: &Database, report: &ImportReport, stage: &str) {
    publish_snapshot(db, report, stage, None);
}

pub(crate) fn clear_progress() {
    IMPORT_PROGRESS.send_replace(None);
}

pub(crate) fn publish_recalculation(db: &Database, id: &str, summary: &DetectTripsResponse, total: usize) {
    let report = ImportReport {
        report_id: id.to_owned(),
        import_type: "recalculation".into(),
        ..Default::default()
    };
    publish_snapshot(db, &report, "detecting", Some((summary, 0, total)));
}

fn publish_snapshot(
    db: &Database,
    report: &ImportReport,
    stage: &str,
    batch: Option<(&DetectTripsResponse, usize, usize)>,
) {
    let snapshot = progress_snapshot(report, stage, batch);
    IMPORT_PROGRESS.send_replace(Some((db.name().to_owned(), snapshot)));
}

fn progress_snapshot(
    report: &ImportReport,
    stage: &str,
    batch: Option<(&DetectTripsResponse, usize, usize)>,
) -> Value {
    let detection = batch.map(|(summary, offset, total)| serde_json::json!({
        "processed": offset + summary.vehicles.len(),
        "total": total,
        "detected": report.trips_detected + summary.total_trips_detected,
        "inserted": report.trips_inserted + summary.total_inserted,
        "updated": report.trips_updated + summary.total_updated,
    }));
    serde_json::json!({
        "id": report.report_id, "kind": report.import_type, "file": report.file, "stage": stage,
        "inserted": report.inserted, "updated": report.updated, "alreadyPresent": report.already_present,
        "tripsSaved": report.trips_saved + batch.map_or(0, |(summary, _, _)| summary.total_trips_saved),
        "detection": detection,
    })
}

#[test]
fn trip_progress_accumulates_batches_separately_from_gps_rows() {
    let report = ImportReport {
        inserted: 5000,
        trips_detected: 80,
        trips_inserted: 50,
        trips_updated: 10,
        trips_saved: 80,
        ..Default::default()
    };
    let batch = DetectTripsResponse {
        total_trips_detected: 7,
        total_inserted: 3,
        total_updated: 1,
        total_trips_saved: 5,
        total_skipped: 1,
        total_superseded: 0,
        vehicles: vec![],
    };
    let event = progress_snapshot(&report, "detecting", Some((&batch, 50, 51)));
    assert_eq!(event["inserted"], 5000);
    assert_eq!(event["tripsSaved"], 85);
    assert_eq!(event["detection"], serde_json::json!({
        "processed": 50, "total": 51, "detected": 87, "inserted": 53, "updated": 11
    }));
}

pub async fn recover_interrupted(db: &Database) -> mongodb::error::Result<()> {
    let now = mongodb::bson::DateTime::now();
    db.collection::<Document>("import_reports").update_many(
        doc! {"status": "processing"},
        vec![doc! {"$set": {
            "status": {"$cond": [{"$or": [{"$gt": ["$inserted", 0]}, {"$gt": ["$updated", 0]}, {"$gt": ["$trips_saved", 0]}]}, "partial", "failed"]},
            "completed_at": chrono::Utc::now().to_rfc3339(), "updated_at": now,
            "error": "The backend stopped before this import finished. Upload the source file again to retry.",
        }}],
    ).await?;
    Ok(())
}

#[derive(Deserialize)]
pub struct ImportRequest {
    pub file_path: String,
    pub vehicle_id: Option<String>,
    pub batch_size: Option<usize>,
}

#[derive(Default, Serialize)]
pub struct ImportReport {
    pub report_id: String,
    pub import_id: String,
    pub import_type: String,
    pub file_path: String,
    pub file: String,
    pub status: String,
    pub started_at: String,
    pub completed_at: Option<String>,

    pub processed: usize,
    pub total_records: usize,
    pub inserted: usize,
    pub updated: usize,
    pub already_present: usize,
    pub duplicates: usize,
    pub rejected: usize,
    pub write_errors: usize,
    pub batches: usize,
    pub trips_saved: usize,
    pub trips_detected: usize,
    pub trips_inserted: usize,
    pub trips_updated: usize,

    pub preprocessing_report: Option<Value>,
    pub error: Option<String>,
}

fn error(message: String) -> ApiError {
    api::internal(message)
}

fn batch_size(size: Option<usize>) -> usize {
    size.unwrap_or(500).clamp(1, 2000)
}

// Save records without creating duplicates.
async fn save_batch(
    db: &Database,
    collection: &str,
    rows: Vec<Document>,
    report: &mut ImportReport,
) -> Result<(), String> {
    if rows.is_empty() {
        return Ok(());
    }

    let vehicles = collection == "vehicles";
    let report_id = &report.report_id;
    let results = db.collection::<Document>("import_result_rows");
    let mut outcomes = Vec::with_capacity(rows.len());
    for row in &rows {
        let mut outcome = doc! {"report_id": report_id, "kind": "record",
        "vehicle_id": row.get("vehicle_id").cloned(), "timestamp": row.get("timestamp").cloned(),
        "row": row.get("source_row").cloned(), "status": "present", "reason": "Record already present"};
        if vehicles {
            let current = db
                .collection::<Document>(collection)
                .find_one(doc! {"vehicle_id": row.get("vehicle_id").cloned()})
                .await
                .map_err(|e| e.to_string())?;
            if current.as_ref().is_some_and(|current| {
                row.iter()
                    .any(|(key, value)| key != "source_row" && current.get(key) != Some(value))
            }) {
                outcome.insert("status", "updated");
                outcome.insert("reason", "Existing vehicle fields changed");
            }
        }
        outcomes.push(outcome);
    }
    let updates = rows
        .into_iter()
        .map(|mut record| {
            record.remove("source_row");
            import_update(record, vehicles)
        })
        .collect::<Result<Vec<_>, _>>()?;
    // MongoDB 7 supports a collection update command with multiple upserts.
    let result = db
        .run_command(
            doc! {"update": collection, "updates": &updates, "ordered": false,
            "writeConcern": {"w": 1}},
        )
        .await;
    report.batches += 1;
    let response = match result {
        Ok(response) => response,
        Err(error) => {
            report.write_errors += updates.len();
            for outcome in &mut outcomes {
                outcome.insert("status", "unconfirmed");
                outcome.insert("reason", "MongoDB did not confirm the batch");
            }
            results
                .insert_many(outcomes)
                .await
                .map_err(|e| e.to_string())?;
            return Err(error.to_string());
        }
    };
    let number = |key| api::number(response.get(key)).unwrap_or_default() as usize;
    let inserted = response.get_array("upserted").map_or(0, Vec::len);
    let updated = if vehicles { number("nModified") } else { 0 };
    report.inserted += inserted;
    report.updated += updated;
    report.already_present += number("n").saturating_sub(inserted + updated);
    for (field, status) in [("upserted", "inserted"), ("writeErrors", "write_failed")] {
        if let Ok(entries) = response.get_array(field) {
            for entry in entries.iter().filter_map(Bson::as_document) {
                if let Some(outcome) =
                    api::number(entry.get("index")).and_then(|i| outcomes.get_mut(i as usize))
                {
                    outcome.insert("status", status);
                    outcome.insert(
                        "reason",
                        entry.get_str("errmsg").unwrap_or("New valid record"),
                    );
                }
            }
        }
    }
    if response.contains_key("writeConcernError") {
        for outcome in &mut outcomes {
            outcome.insert("status", "unconfirmed");
            outcome.insert("reason", "MongoDB could not confirm the batch");
        }
    }
    results
        .insert_many(outcomes)
        .await
        .map_err(|e| e.to_string())?;
    if let Ok(errors) = response.get_array("writeErrors") {
        if let Some(first) = errors.first() {
            report.write_errors += errors.len();
            return Err(first
                .as_document()
                .and_then(|error| error.get_str("errmsg").ok())
                .unwrap_or("MongoDB rejected a batched update")
                .to_owned());
        }
    }
    if let Ok(error) = response.get_document("writeConcernError") {
        report.write_errors += 1;
        return Err(error
            .get_str("errmsg")
            .unwrap_or("MongoDB could not confirm the writes")
            .into());
    }
    Ok(())
}

type BatchWrite = (ImportReport, Result<(), String>);

fn enqueue_batch(
    workers: &mut JoinSet<BatchWrite>,
    db: &Database,
    collection: &'static str,
    rows: Vec<Document>,
    report_id: &str,
) {
    let db = db.clone();
    let report_id = report_id.to_owned();
    workers.spawn(async move {
        let mut counts = ImportReport { report_id, ..Default::default() };
        let result = save_batch(&db, collection, rows, &mut counts).await;
        (counts, result)
    });
}

async fn finish_batch(workers: &mut JoinSet<BatchWrite>, report: &mut ImportReport) -> Result<(), String> {
    let Some(result) = workers.join_next().await else { return Ok(()) };
    let (counts, result) = result.map_err(|error| format!("MongoDB batch worker failed: {error}"))?;
    report.batches += counts.batches;
    report.inserted += counts.inserted;
    report.updated += counts.updated;
    report.already_present += counts.already_present;
    report.write_errors += counts.write_errors;
    result
}

fn import_update(record: Document, vehicles: bool) -> Result<Document, String> {
    let id = record
        .get_str("vehicle_id")
        .map_err(|error| error.to_string())?;
    if vehicles {
        return Ok(doc! {"q": {"vehicle_id": id}, "u": {"$set": record}, "upsert": true});
    }
    let exact = record
        .get_str("timestamp")
        .map_err(|error| error.to_string())?;
    let instant = chrono::DateTime::parse_from_rfc3339(exact)
        .map_err(|_| "Invalid normalized GPS timestamp")?
        .to_utc();
    let date_time = mongodb::bson::DateTime::from_millis(instant.timestamp_millis());
    let mut variants = vec![
        Bson::String(exact.to_owned()),
        Bson::String(instant.to_rfc3339_opts(chrono::SecondsFormat::AutoSi, true)),
        Bson::String(instant.to_rfc3339_opts(chrono::SecondsFormat::AutoSi, false)),
    ];
    if instant.timestamp_subsec_nanos() % 1_000_000 == 0 {
        variants.push(Bson::DateTime(date_time));
    }
    let latitude = record
        .get_f64("latitude")
        .map_err(|error| error.to_string())?;
    let longitude = record
        .get_f64("longitude")
        .map_err(|error| error.to_string())?;
    Ok(doc! {"q": {"$or": [
        {"vehicle_id": id, "timestamp": {"$in": variants}, "latitude": latitude, "longitude": longitude},
        {"vehicle_id": id, "timestamp_exact": exact, "latitude": latitude, "longitude": longitude},
    ]}, "u": {"$set": {
        "date": instant.date_naive().to_string(), "timestamp_utc": date_time, "timestamp_exact": exact
    }, "$setOnInsert": record}, "upsert": true})
}

// Update the processing report in MongoDB.
async fn save_report(
    db: &Database,
    report_id: ObjectId,
    report: &ImportReport,
) -> Result<(), String> {
    let mut document = mongodb::bson::to_document(report).map_err(|e| e.to_string())?;

    document.insert("updated_at", mongodb::bson::DateTime::now());

    db.collection::<Document>("import_reports")
        .update_one(doc! { "_id": report_id }, doc! { "$set": document })
        .await
        .map_err(|e| e.to_string())?;

    Ok(())
}

// Convert Python JSON records into MongoDB documents.
fn prepare_record(collection: &str, raw: Value) -> Result<Document, String> {
    let id = raw
        .get("vehicle_id")
        .and_then(Value::as_str)
        .unwrap_or("")
        .trim()
        .to_string();

    if id.is_empty() {
        return Err("Missing vehicle_id".into());
    }

    if collection == "vehicles" {
        let mut document = mongodb::bson::to_document(&raw).map_err(|e| e.to_string())?;

        document.remove("_id");
        document.insert("vehicle_id", id);

        return Ok(document);
    }

    let timestamp = raw.get("timestamp").and_then(Value::as_str).unwrap_or("");

    let timestamp = chrono::DateTime::parse_from_rfc3339(timestamp)
        .map_err(|_| "Invalid GPS timestamp".to_string())?
        .with_timezone(&chrono::Utc)
        .to_rfc3339_opts(chrono::SecondsFormat::Nanos, true);

    let latitude = raw
        .get("latitude")
        .and_then(Value::as_f64)
        .ok_or("Missing latitude")?;

    let longitude = raw
        .get("longitude")
        .and_then(Value::as_f64)
        .ok_or("Missing longitude")?;

    if !latitude.is_finite()
        || !longitude.is_finite()
        || latitude == 0.0
        || longitude == 0.0
        || !(-90.0..=90.0).contains(&latitude)
        || !(-180.0..=180.0).contains(&longitude)
    {
        return Err("Invalid GPS coordinates".into());
    }

    Ok(doc! {
        "vehicle_id": id,
        "timestamp": timestamp,
        "latitude": latitude,
        "longitude": longitude,
        "source_row": raw.get("source_row").and_then(Value::as_i64),
    })
}

// Common Python processing and MongoDB import logic.
async fn process_file(
    db: &Database,
    report_id: ObjectId,
    input: &ImportRequest,
    script: &str,
    collection: &'static str,
    report: &mut ImportReport,
    affected: &mut BTreeSet<String>,
) -> Result<(), String> {
    let python = std::env::var("PYTHON_BIN")
        .or_else(|_| std::env::var("PYTHON_COMMAND"))
        .unwrap_or_else(|_| "python".to_string());

    let mut command = Command::new(python);

    command
        .arg("-u")
        .arg(script)
        .arg(&input.file_path)
        .arg("--jsonl");

    if let Some(vehicle_id) = &input.vehicle_id {
        command.arg("--vehicle-id").arg(vehicle_id);
    }

    command
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .kill_on_drop(true);

    let mut child = command.spawn().map_err(|e| e.to_string())?;

    let stdout = child.stdout.take().ok_or("Python stdout unavailable")?;

    let mut lines = BufReader::new(stdout).lines();

    let limit = batch_size(input.batch_size);

    let mut batch = Vec::with_capacity(limit);

    let mut received_report = false;
    let result_rows = db.collection::<Document>("import_result_rows");
    let mut issues = Vec::with_capacity(limit);
    let mut last_progress = None;
    let mut writes = JoinSet::new();
    // GPS preprocessing emits unique normalized identities. Vehicle edits keep their input order.
    let parallelism = if collection == "gps_points" { api::PROCESSING_WORKERS } else { 1 };

    // Read Python output incrementally.
    let read_result = async {
        while let Some(line) = lines.next_line().await.map_err(|e| e.to_string())? {
            let raw: Value =
                serde_json::from_str(&line).map_err(|e| format!("Invalid Python JSONL: {e}"))?;

            let message_type = raw.get("type").and_then(Value::as_str).unwrap_or("");

            match message_type {
                "record" => {
                    report.processed += 1;

                    let record = raw.get("data").ok_or("Missing record data")?.clone();

                    let document = match prepare_record(collection, record) {
                        Ok(document) => document,
                        Err(reason) => {
                            report.rejected += 1;
                            result_rows
                                .insert_one(doc! {"report_id": &report.report_id, "kind": "issue",
                                "status": "rejected", "reason": reason})
                                .await
                                .map_err(|e| e.to_string())?;
                            continue;
                        }
                    };

                    // Additional vehicle filter.
                    if let Some(id) = &input.vehicle_id {
                        if document.get_str("vehicle_id").ok() != Some(id.as_str()) {
                            continue;
                        }
                    }

                    if collection == "gps_points" {
                        affected.insert(
                            document
                                .get_str("vehicle_id")
                                .map_err(|e| e.to_string())?
                                .to_owned(),
                        );
                    }
                    batch.push(document);

                    if batch.len() >= limit {
                        enqueue_batch(
                            &mut writes, db, collection,
                            std::mem::replace(&mut batch, Vec::with_capacity(limit)),
                            &report.report_id,
                        );
                        if writes.len() == parallelism {
                            finish_batch(&mut writes, report).await?;
                        }
                        if last_progress
                            .is_none_or(|last: Instant| last.elapsed() >= Duration::from_secs(1))
                        {
                            save_report(db, report_id, report).await?;
                            publish_progress(db, report, "saving");
                            last_progress = Some(Instant::now());
                        }
                    }
                }

                "issue" => {
                    let mut issue =
                        mongodb::bson::to_document(&raw["data"]).map_err(|e| e.to_string())?;
                    issue.insert("report_id", &report.report_id);
                    issue.insert("kind", "issue");
                    issues.push(issue);
                    if issues.len() >= limit {
                        result_rows
                            .insert_many(std::mem::take(&mut issues))
                            .await
                            .map_err(|e| e.to_string())?;
                    }
                }
                "report" => {
                    report.preprocessing_report =
                        Some(raw.get("data").ok_or("Missing report data")?.clone());
                    let stats = &report
                        .preprocessing_report
                        .as_ref()
                        .expect("assigned report")["stats"];
                    let count = |field| stats[field].as_u64().unwrap_or_default() as usize;
                    report.total_records = count("total_input_rows") + count("total_gps_records");
                    report.rejected += count("invalid_records")
                        + count("conflicting_vehicle_records")
                        + count("invalid_gps_records");
                    report.duplicates += count("exact_duplicate_rows") + count("exact_duplicates");

                    received_report = true;
                }

                _ => {
                    return Err(format!("Unknown Python message type: {}", message_type));
                }
            }
        }

        let status = child.wait().await.map_err(|e| e.to_string())?;

        if !status.success() {
            return Err(format!(
                "Python processor failed ({status}). See the backend log for details."
            ));
        }

        if !received_report {
            return Err("Python preprocessing report missing".into());
        }

        if !issues.is_empty() {
            result_rows
                .insert_many(issues)
                .await
                .map_err(|e| e.to_string())?;
        }
        if !batch.is_empty() {
            enqueue_batch(&mut writes, db, collection, batch, &report.report_id);
        }
        Ok::<_, String>(())
    }
    .await;

    // Confirm every started write before detection runs or a failure report is published.
    let mut result = read_result;
    while !writes.is_empty() {
        let write_result = finish_batch(&mut writes, report).await;
        result = result.and(write_result);
    }
    result
}

// Shared import workflow.
async fn run_import(
    db: Database,
    input: ImportRequest,
    script: &str,
    collection: &'static str,
    import_type: &str,
    filename: String,
) -> Result<Json<ImportReport>, ApiError> {
    let _processing = api::PROCESSING.try_lock().map_err(|_| {
        (
            StatusCode::CONFLICT,
            "An import, trip detection, or toll calculation is running".into(),
        )
    })?;
    let report_id = ObjectId::new();

    let mut report = ImportReport {
        report_id: report_id.to_hex(),
        import_id: report_id.to_hex(),
        import_type: import_type.to_string(),
        file_path: filename.clone(),
        file: filename,
        status: "processing".into(),
        started_at: chrono::Utc::now().to_rfc3339(),
        ..Default::default()
    };

    // Create initial import report.
    let mut initial = mongodb::bson::to_document(&report).map_err(|e| error(e.to_string()))?;

    initial.insert("_id", report_id);
    initial.insert("created_at", mongodb::bson::DateTime::now());

    db.collection::<Document>("import_reports")
        .insert_one(initial)
        .await
        .map_err(|e| error(e.to_string()))?;

    // Run the Python processor and import records.
    api::log(
        "import_started",
        serde_json::json!({"summary": {"report_id": report.report_id, "kind": import_type, "file": report.file}}),
    );
    publish_progress(&db, &report, "validating");
    let mut affected = BTreeSet::new();
    let result = process_file(
        &db,
        report_id,
        &input,
        script,
        collection,
        &mut report,
        &mut affected,
    )
    .await;
    let mut detection_failed = false;
    if collection == "gps_points" && (result.is_ok() || report.inserted > 0) {
        if let Err(reason) = save_report(&db, report_id, &report).await {
            api::log(
                "import_checkpoint_failed",
                serde_json::json!({"report_id": report.report_id, "reason": reason}),
            );
        }
        publish_progress(&db, &report, "detecting");
        let vehicles = affected.into_iter().collect::<Vec<_>>();
        let mut processed = 0;
        for ids in vehicles.chunks(50) {
            match crate::day2_routes::detect(
                &db,
                crate::day2_routes::DetectTripsRequest {
                    vehicles: ids.join(","),
                    date: None,
                    from: None,
                    to: None,
                    min_trip_km: None,
                    protected_intervals: vec![],
                    recover_verified_ticket_segments: false,
                },
                |summary, _| {
                    publish_snapshot(&db, &report, "detecting", Some((summary, processed, vehicles.len())));
                },
            )
            .await
            {
                Ok(Json(summary)) => {
                    report.trips_saved += summary.total_trips_saved;
                    report.trips_detected += summary.total_trips_detected;
                    report.trips_inserted += summary.total_inserted;
                    report.trips_updated += summary.total_updated;
                    for vehicle in summary.vehicles {
                        detection_failed |= vehicle.status != "completed";
                        let mut rows = vec![
                            doc! {"report_id": &report.report_id, "kind": "trip detection",
                            "vehicle_id": &vehicle.vehicle_id, "status": &vehicle.status, "reason": &vehicle.details,
                            "count": vehicle.trips_saved as i64},
                        ];
                        rows.extend(vehicle.trip_ids.into_iter().map(|id| doc! {"report_id": &report.report_id,
                            "kind": "trip", "vehicle_id": &vehicle.vehicle_id, "trip_id": id, "status": "saved"}));
                        if let Err(error) = db
                            .collection::<Document>("import_result_rows")
                            .insert_many(rows)
                            .await
                        {
                            detection_failed = true;
                            api::internal(error);
                        }
                    }
                }
                Err((_, reason)) => {
                    detection_failed = true;
                    api::log(
                        "trip_detection_failed",
                        serde_json::json!({"report_id": report.report_id, "reason": reason}),
                    );
                }
            }
            processed += ids.len();
        }
    }

    match result {
        Ok(()) => {
            report.status = if detection_failed {
                "partial".into()
            } else if report.rejected > 0 {
                "completed_with_warnings".into()
            } else {
                "completed".into()
            };
        }

        Err(e) => {
            report.status = if report.inserted > 0 || report.updated > 0 {
                "partial".into()
            } else {
                "failed".into()
            };

            report.error = Some(e);
        }
    }

    report.completed_at = Some(chrono::Utc::now().to_rfc3339());
    report.duplicates += report.already_present;
    // Save the final report even if processing failed.
    let saved = save_report(&db, report_id, &report).await;
    clear_progress();
    saved.map_err(error)?;

    api::log(
        "import_finished",
        serde_json::json!({"summary": {"report_id": report.report_id,
        "status": report.status, "inserted": report.inserted, "duplicates": report.duplicates,
        "rejected": report.rejected, "trips_saved": report.trips_saved, "error": report.error}}),
    );
    if report.error.is_some() {
        return Err((
            if report.write_errors > 0 {
                StatusCode::INTERNAL_SERVER_ERROR
            } else {
                StatusCode::UNPROCESSABLE_ENTITY
            },
            format!("Import {}. Report ID {}", report.status, report.report_id),
        ));
    }

    Ok(Json(report))
}

// VEHICLES IMPORT ENDPOINT
pub async fn import_vehicles(
    State(db): State<Database>,
    Json(input): Json<ImportRequest>,
) -> Result<Json<ImportReport>, ApiError> {
    import_path(db, input, Kind::Vehicles).await
}

// GPS IMPORT ENDPOINT
pub async fn import_gps(
    State(db): State<Database>,
    Json(input): Json<ImportRequest>,
) -> Result<Json<ImportReport>, ApiError> {
    import_path(db, input, Kind::Gps).await
}

#[derive(Clone, Copy)]
enum Kind {
    Vehicles,
    Gps,
}

impl Kind {
    fn max_upload(self) -> usize {
        match self {
            Self::Vehicles => MAX_VEHICLE_UPLOAD,
            Self::Gps => MAX_GPS_UPLOAD,
        }
    }

    fn upload_error(self, error: axum::extract::multipart::MultipartError) -> ApiError {
        if error.status() == StatusCode::PAYLOAD_TOO_LARGE {
            self.upload_too_large()
        } else {
            (error.status(), error.body_text())
        }
    }

    fn upload_too_large(self) -> ApiError {
        (
            StatusCode::PAYLOAD_TOO_LARGE,
            format!("Upload exceeds {} MiB", self.max_upload() / MIB),
        )
    }

    fn extension(self) -> &'static str {
        match self {
            Self::Vehicles => "csv",
            Self::Gps => "parquet",
        }
    }

    async fn import(
        self,
        db: Database,
        input: ImportRequest,
        filename: String,
        staged_file: Option<UploadFile>,
    ) -> Result<Json<ImportReport>, ApiError> {
        let (script, collection, kind) = match self {
            Self::Vehicles => ("processors/vehicles_processor.py", "vehicles", "vehicles"),
            Self::Gps => ("processors/gps_processor.py", "gps_points", "gps"),
        };
        // The accepted import owns the staged file even if the HTTP client disconnects.
        tokio::spawn(async move {
            let _staged_file = staged_file;
            run_import(db, input, script, collection, kind, filename).await
        })
        .await
        .map_err(api::internal)?
    }
}

async fn import_path(
    db: Database,
    mut input: ImportRequest,
    kind: Kind,
) -> Result<Json<ImportReport>, ApiError> {
    let root = std::env::var_os("IMPORT_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|| "../data".into());
    let root = tokio::fs::canonicalize(root).await.map_err(api::internal)?;
    let source = tokio::fs::canonicalize(&input.file_path)
        .await
        .map_err(|_| api::bad("Input file was not found in the configured import directory"))?;
    if !source.starts_with(root) {
        return Err(api::bad(
            "Input file must be inside the configured import directory",
        ));
    }
    let filename = source
        .file_name()
        .and_then(|name| name.to_str())
        .ok_or_else(|| api::bad("Input file must have a filename"))?
        .to_owned();
    validate_file(&source, &filename, kind).await?;
    input.file_path = source
        .to_str()
        .ok_or_else(|| api::bad("Input path must be UTF-8"))?
        .into();
    kind.import(db, input, filename, None).await
}

async fn validate_file(path: &Path, filename: &str, kind: Kind) -> Result<(), ApiError> {
    let invalid = |message: &str| (StatusCode::UNPROCESSABLE_ENTITY, message.to_owned());
    if !Path::new(filename)
        .extension()
        .and_then(|ext| ext.to_str())
        .is_some_and(|ext| ext.eq_ignore_ascii_case(kind.extension()))
    {
        return Err(invalid("Unexpected file extension"));
    }
    let metadata = tokio::fs::metadata(path).await.map_err(api::internal)?;
    if !metadata.is_file() || metadata.len() == 0 {
        return Err(invalid("Expected a non-empty regular file"));
    }
    let file = tokio::fs::File::open(path).await.map_err(api::internal)?;
    match kind {
        Kind::Gps => {
            let mut file = file;
            let mut header = [0; 4];
            let mut footer = [0; 4];
            if metadata.len() < 12
                || file.read_exact(&mut header).await.is_err()
                || file.seek(std::io::SeekFrom::End(-4)).await.is_err()
                || file.read_exact(&mut footer).await.is_err()
                || &header != b"PAR1"
                || &footer != b"PAR1"
            {
                return Err(invalid(
                    "Expected a Parquet file with a valid header and footer",
                ));
            }
        }
        Kind::Vehicles => {
            let mut reader = BufReader::new(file.take(8193));
            let mut header = Vec::new();
            reader
                .read_until(b'\n', &mut header)
                .await
                .map_err(api::internal)?;
            if header.len() > 8192 || header.contains(&0) {
                return Err(invalid("Invalid vehicle CSV header"));
            }
            let header =
                std::str::from_utf8(&header).map_err(|_| invalid("Vehicle CSV must be UTF-8"))?;
            let mut csv =
                csv::Reader::from_reader(header.trim_start_matches('\u{feff}').as_bytes());
            let columns = csv.headers().map_err(|_| invalid("Invalid CSV header"))?;
            if !columns.iter().any(|column| {
                column.trim().to_ascii_lowercase().replace([' ', '-'], "_") == "vehicle_id"
            }) {
                return Err(invalid("Vehicle CSV requires a vehicle_id column"));
            }
        }
    }
    Ok(())
}

struct UploadFile(PathBuf);

impl Drop for UploadFile {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.0);
    }
}

async fn upload(
    db: Database,
    mut multipart: Multipart,
    kind: Kind,
) -> Result<Json<ImportReport>, ApiError> {
    let root = std::env::var_os("UPLOAD_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|| std::env::temp_dir().join("tolltally-uploads"));
    tokio::fs::create_dir_all(&root)
        .await
        .map_err(api::internal)?;
    let path = root.join(format!("{}.{}", ObjectId::new(), kind.extension()));
    let mut staged = None;
    while let Some(mut field) = multipart
        .next_field()
        .await
        .map_err(|error| kind.upload_error(error))?
    {
        if field.name() != Some("file") || staged.is_some() {
            return Err(api::bad("Expected exactly one multipart field named file"));
        }
        let filename = field
            .file_name()
            .ok_or_else(|| api::bad("Missing upload filename"))?;
        if filename.contains(['/', '\\', ':']) || filename.chars().any(char::is_control) {
            return Err(api::bad("Upload filename must be a plain filename"));
        }
        let filename = filename.to_owned();
        let destination = tokio::fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&path)
            .await
            .map_err(api::internal)?;
        let guard = UploadFile(path.clone());
        // Close the destination before the cleanup guard runs, including on errors.
        let mut destination = destination;
        let mut size = 0;
        while let Some(chunk) = field
            .chunk()
            .await
            .map_err(|error| kind.upload_error(error))?
        {
            size += chunk.len();
            if size > kind.max_upload() {
                return Err(kind.upload_too_large());
            }
            destination.write_all(&chunk).await.map_err(api::internal)?;
        }
        destination.flush().await.map_err(api::internal)?;
        drop(destination);
        validate_file(&path, &filename, kind).await?;
        staged = Some((guard, filename));
    }
    let (guard, filename) = staged.ok_or_else(|| api::bad("Missing file field"))?;
    let input = ImportRequest {
        file_path: path.to_string_lossy().into_owned(),
        vehicle_id: None,
        batch_size: None,
    };
    kind.import(db, input, filename, Some(guard)).await
}

pub async fn upload_vehicles(
    State(db): State<Database>,
    form: Multipart,
) -> Result<Json<ImportReport>, ApiError> {
    upload(db, form, Kind::Vehicles).await
}

pub async fn upload_gps(
    State(db): State<Database>,
    form: Multipart,
) -> Result<Json<ImportReport>, ApiError> {
    upload(db, form, Kind::Gps).await
}

pub async fn download_report(
    State(db): State<Database>,
    RoutePath(id): RoutePath<String>,
) -> Result<axum::response::Response, ApiError> {
    let object_id = ObjectId::parse_str(&id).map_err(|_| api::bad("Invalid import ID"))?;
    let report = db
        .collection::<Document>("import_reports")
        .find_one(doc! {"_id": object_id})
        .await
        .map_err(api::internal)?
        .ok_or_else(|| api::not_found("Import report not found"))?;
    let mut rows = db
        .collection::<Document>("import_result_rows")
        .find(doc! {"report_id": &id})
        .sort(doc! {"_id": 1})
        .await
        .map_err(api::internal)?
        .try_collect::<Vec<_>>()
        .await
        .map_err(api::internal)?;
    let mut summary = vec![
        doc! {"kind": "summary", "status": report.get_str("status").ok(),
        "reason": report.get_str("error").ok()},
    ];
    for field in [
        "total_records",
        "inserted",
        "updated",
        "duplicates",
        "already_present",
        "rejected",
        "write_errors",
        "trips_saved",
    ] {
        summary
            .push(doc! {"kind": "summary", "reason": field, "count": report.get(field).cloned()});
    }
    summary.append(&mut rows);
    crate::dashboard::csv_response(
        "import-result.csv",
        &[
            ("kind", "kind"),
            ("row", "row"),
            ("vehicle_id", "vehicle_id"),
            ("timestamp", "timestamp"),
            ("trip_id", "trip_id"),
            ("status", "status"),
            ("reason", "reason"),
            ("count", "count"),
        ],
        summary,
    )
}
