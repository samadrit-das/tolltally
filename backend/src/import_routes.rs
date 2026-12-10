
use axum::{
    extract::State,
    http::StatusCode,
    Json,
};

use futures::{stream, StreamExt};

use mongodb::{
    bson::{doc, oid::ObjectId, Document},
    Database,
};

use serde::{Deserialize, Serialize};
use serde_json::Value;

use std::{
    path::Path,
    process::Stdio,
};

use tokio::{
    io::{AsyncBufReadExt, BufReader},
    process::Command,
};

type ApiError = (StatusCode, String);

#[derive(Deserialize)]
pub struct ImportRequest {
    pub file_path: String,
    pub vehicle_id: Option<String>,
    pub batch_size: Option<usize>,
}

#[derive(Default, Serialize)]
pub struct ImportReport {
    pub report_id: String,
    pub import_type: String,
    pub file_path: String,
    pub status: String,

    pub processed: usize,
    pub inserted: usize,
    pub already_present: usize,
    pub rejected: usize,
    pub write_errors: usize,
    pub batches: usize,

    pub preprocessing_report: Option<Value>,
    pub error: Option<String>,
}

fn error(message: String) -> ApiError {
    (StatusCode::INTERNAL_SERVER_ERROR, message)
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

    let col = db.collection::<Document>(collection);

    let writes = stream::iter(
        rows.into_iter().map(|record| {
            let col = col.clone();

            async move {
                let key = if collection == "vehicles" {
                    doc! {
                        "vehicle_id": record
                            .get_str("vehicle_id")
                            .map_err(|e| e.to_string())?
                    }
                } else {
                    doc! {
                        "vehicle_id": record
                            .get_str("vehicle_id")
                            .map_err(|e| e.to_string())?,

                        "timestamp": record
                            .get_str("timestamp")
                            .map_err(|e| e.to_string())?,

                        "latitude": record
                            .get_f64("latitude")
                            .map_err(|e| e.to_string())?,

                        "longitude": record
                            .get_f64("longitude")
                            .map_err(|e| e.to_string())?
                    }
                };

                col.update_one(
                    key,
                    doc! { "$setOnInsert": record },
                )
                .upsert(true)
                .await
                .map_err(|e| e.to_string())
            }
        }),
    )
    .buffer_unordered(16);

    futures::pin_mut!(writes);

    let mut first_error = None;

    // Count every completed write, including failures.
    while let Some(result) = writes.next().await {
        match result {
            Ok(result) => {
                if result.upserted_id.is_some() {
                    report.inserted += 1;
                } else {
                    report.already_present += 1;
                }
            }

            Err(e) => {
                report.write_errors += 1;

                if first_error.is_none() {
                    first_error = Some(e);
                }
            }
        }
    }

    report.batches += 1;

    match first_error {
        Some(e) => Err(e),
        None => Ok(()),
    }
}

// Update the processing report in MongoDB.
async fn save_report(
    db: &Database,
    report_id: ObjectId,
    report: &ImportReport,
) -> Result<(), String> {

    let mut document = mongodb::bson::to_document(report)
        .map_err(|e| e.to_string())?;

    document.insert(
        "updated_at",
        mongodb::bson::DateTime::now(),
    );

    db.collection::<Document>("import_reports")
        .update_one(
            doc! { "_id": report_id },
            doc! { "$set": document },
        )
        .await
        .map_err(|e| e.to_string())?;

    Ok(())
}

// Convert Python JSON records into MongoDB documents.
fn prepare_record(
    collection: &str,
    raw: Value,
) -> Result<Document, String> {

    let id = raw.get("vehicle_id")
        .and_then(Value::as_str)
        .unwrap_or("")
        .trim()
        .to_string();

    if id.is_empty() {
        return Err("Missing vehicle_id".into());
    }

    if collection == "vehicles" {
        let mut document =
            mongodb::bson::to_document(&raw)
                .map_err(|e| e.to_string())?;

        document.remove("_id");
        document.insert("vehicle_id", id);

        return Ok(document);
    }

    let timestamp = raw.get("timestamp")
        .and_then(Value::as_str)
        .unwrap_or("");

    let timestamp = chrono::DateTime::parse_from_rfc3339(timestamp)
        .map_err(|_| "Invalid GPS timestamp".to_string())?
        .with_timezone(&chrono::Utc)
        .to_rfc3339_opts(chrono::SecondsFormat::Nanos, true);

    let latitude = raw.get("latitude")
        .and_then(Value::as_f64)
        .ok_or("Missing latitude")?;

    let longitude = raw.get("longitude")
        .and_then(Value::as_f64)
        .ok_or("Missing longitude")?;

    if !latitude.is_finite()
        || !longitude.is_finite()
        || !(-90.0..=90.0).contains(&latitude)
        || !(-180.0..=180.0).contains(&longitude)
    {
        return Err("Invalid GPS coordinates".into());
    }

    Ok(doc! {
        "vehicle_id": id,
        "timestamp": timestamp,
        "latitude": latitude,
        "longitude": longitude
    })
}

// Common Python processing and MongoDB import logic.
async fn process_file(
    db: &Database,
    input: &ImportRequest,
    script: &str,
    collection: &str,
    report: &mut ImportReport,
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

    let mut child = command
        .spawn()
        .map_err(|e| e.to_string())?;

    let stdout = child.stdout.take()
        .ok_or("Python stdout unavailable")?;

    let mut lines = BufReader::new(stdout).lines();

    let limit = batch_size(input.batch_size);

    let mut batch = Vec::with_capacity(limit);

    let mut received_report = false;

    // Read Python output incrementally.
    while let Some(line) = lines
        .next_line()
        .await
        .map_err(|e| e.to_string())?
    {
        let raw: Value = serde_json::from_str(&line)
            .map_err(|e| format!("Invalid Python JSONL: {e}"))?;

        let message_type = raw.get("type")
            .and_then(Value::as_str)
            .unwrap_or("");

        match message_type {
            "record" => {
                report.processed += 1;

                let record = raw.get("data")
                    .ok_or("Missing record data")?
                    .clone();

                let document = match prepare_record(
                    collection,
                    record,
                ) {
                    Ok(document) => document,
                    Err(_) => {
                        report.rejected += 1;
                        continue;
                    }
                };

                // Additional vehicle filter.
                if let Some(id) = &input.vehicle_id {
                    if document.get_str("vehicle_id").ok()
                        != Some(id.as_str())
                    {
                        continue;
                    }
                }

                batch.push(document);

                if batch.len() >= limit {
                    save_batch(
                        db,
                        collection,
                        std::mem::take(&mut batch),
                        report,
                    )
                    .await?;
                }
            }

            "report" => {
                report.preprocessing_report = Some(
                    raw.get("data")
                        .ok_or("Missing report data")?
                        .clone()
                );

                received_report = true;
            }

            _ => {
                return Err(format!(
                    "Unknown Python message type: {}",
                    message_type
                ));
            }
        }
    }

    let status = child.wait()
        .await
        .map_err(|e| e.to_string())?;

    if !status.success() {
        return Err("Python processor failed".into());
    }

    if !received_report {
        return Err("Python preprocessing report missing".into());
    }

    // Save remaining records.
    save_batch(
        db,
        collection,
        batch,
        report,
    )
    .await?;

    Ok(())
}

// Shared import workflow.
async fn run_import(
    db: Database,
    input: ImportRequest,
    script: &str,
    collection: &str,
    import_type: &str,
) -> Result<Json<ImportReport>, ApiError> {

    if !Path::new(&input.file_path).is_file() {
        return Err((
            StatusCode::BAD_REQUEST,
            "Input file not found".into(),
        ));
    }

    let report_id = ObjectId::new();

    let mut report = ImportReport {
        report_id: report_id.to_hex(),
        import_type: import_type.to_string(),
        file_path: input.file_path.clone(),
        status: "processing".into(),
        ..Default::default()
    };

    // Create initial import report.
    let mut initial = mongodb::bson::to_document(&report)
        .map_err(|e| error(e.to_string()))?;

    initial.insert("_id", report_id);
    initial.insert(
        "created_at",
        mongodb::bson::DateTime::now(),
    );

    db.collection::<Document>("import_reports")
        .insert_one(initial)
        .await
        .map_err(|e| error(e.to_string()))?;

    // Run the Python processor and import records.
    let result = process_file(
        &db,
        &input,
        script,
        collection,
        &mut report,
    )
    .await;

    match result {
        Ok(()) => {
            report.status = if report.rejected > 0 {
                "completed_with_warnings".into()
            } else {
                "completed".into()
            };
        }

        Err(e) => {
            report.status = if report.inserted > 0 {
                "partial".into()
            } else {
                "failed".into()
            };

            report.error = Some(e);
        }
    }

    // Save the final report even if processing failed.
    save_report(&db, report_id, &report)
        .await
        .map_err(error)?;

    if let Some(message) = &report.error {
        return Err(error(format!(
            "Import {}. Report ID: {}. Error: {}",
            report.status,
            report.report_id,
            message
        )));
    }

    Ok(Json(report))
}

// VEHICLES IMPORT ENDPOINT
pub async fn import_vehicles(
    State(db): State<Database>,
    Json(input): Json<ImportRequest>,
) -> Result<Json<ImportReport>, ApiError> {

    run_import(
        db,
        input,
        "processors/vehicles_processor.py",
        "vehicles",
        "vehicles",
    )
    .await
}

// GPS IMPORT ENDPOINT
pub async fn import_gps(
    State(db): State<Database>,
    Json(input): Json<ImportRequest>,
) -> Result<Json<ImportReport>, ApiError> {

    run_import(
        db,
        input,
        "processors/gps_processor.py",
        "gps_points",
        "gps",
    )
    .await
}
