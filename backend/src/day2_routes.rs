use crate::api::{self, number as read_number, timestamp as read_timestamp};
use axum::{extract::State, http::StatusCode, Json};
use chrono::{DateTime, NaiveDate, Utc};
use futures::TryStreamExt;
use mongodb::{
    bson::{self, doc, Document},
    Database,
};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{collections::HashSet, process::Stdio};
use tokio::{io::AsyncWriteExt, process::Command};

#[derive(Debug, Deserialize)]
pub struct DetectTripsRequest {
    /// "all" or "VEHICLE_1,VEHICLE_2"
    pub vehicles: String,
    /// UTC date, optional. Omit to detect trips across midnight.
    pub date: Option<String>,
    /// Omit for 1km minimum distance.
    pub min_trip_km: Option<f64>,
    /// Known ticket-road entry/exit windows; protects them from splitting.
    #[serde(default)]
    pub protected_intervals: Vec<ProtectedInterval>,
}

#[derive(Debug, Deserialize, Serialize, Clone)]
pub struct ProtectedInterval {
    pub vehicle_id: String,
    pub start: String,
    pub end: String,
}

#[derive(Debug, Serialize)]
pub struct VehicleDetectionResult {
    pub vehicle_id: String,
    pub status: String,
    pub trips_detected: usize,
    pub trips_saved: usize,
    pub inserted: usize,
    pub updated: usize,
    pub skipped: usize,
    pub superseded: u64,
    pub threshold_minutes: Option<f64>,
    pub trip_ids: Vec<String>,
    pub details: String,
}

#[derive(Debug, Serialize)]
pub struct DetectTripsResponse {
    pub total_trips_detected: usize,
    pub total_trips_saved: usize,
    pub total_inserted: usize,
    pub total_updated: usize,
    pub total_skipped: usize,
    pub total_superseded: u64,
    pub vehicles: Vec<VehicleDetectionResult>,
}

fn error(status: StatusCode, message: impl ToString) -> (StatusCode, String) {
    (status, message.to_string())
}

// POST /api/trips/detect
pub async fn detect_trips(
    State(db): State<Database>,
    Json(request): Json<DetectTripsRequest>,
) -> Result<Json<DetectTripsResponse>, (StatusCode, String)> {
    let processing = api::PROCESSING.try_lock().map_err(|_| {
        error(
            StatusCode::CONFLICT,
            "Trip or toll processing is already running",
        )
    })?;
    // Keep accepted detection running if the browser leaves the page.
    tokio::spawn(async move {
        let _processing = processing;
        let id = bson::oid::ObjectId::new().to_hex();
        let result = detect(&db, request, |summary, total| {
            crate::import_routes::publish_recalculation(&db, &id, summary, total);
        }).await;
        crate::import_routes::clear_progress();
        result
    })
    .await
    .map_err(api::internal)?
}

pub(crate) async fn detect(
    db: &Database,
    request: DetectTripsRequest,
    mut progress: impl FnMut(&DetectTripsResponse, usize),
) -> Result<Json<DetectTripsResponse>, api::Error> {
    let all_vehicles = request.vehicles.trim().eq_ignore_ascii_case("all");
    let gps_collection = db.collection::<Document>("gps_points");
    let mut ids: Vec<String> = if all_vehicles {
        gps_collection
            .distinct("vehicle_id", doc! {"vehicle_id": {"$type": "string", "$ne": ""}})
            .await
            .map_err(api::internal)?
            .into_iter()
            .filter_map(|id| id.as_str().map(str::to_owned))
            .collect()
    } else {
        let mut seen = HashSet::new();
        request
            .vehicles
            .split(',')
            .map(str::trim)
            .filter(|v| !v.is_empty())
            .filter(|v| seen.insert((*v).to_owned()))
            .map(str::to_owned)
            .collect()
    };
    if !all_vehicles && (ids.is_empty() || ids.len() > 50) {
        return Err(error(
            StatusCode::BAD_REQUEST,
            "Provide all or 1 to 50 comma-separated vehicle IDs",
        ));
    }
    if all_vehicles {
        ids.sort_unstable();
    }
    let selected_day = request.date.as_deref().map(api::day).transpose()?;
    let minimum = request.min_trip_km.unwrap_or(1.0);
    if !minimum.is_finite() || !(0.0..=1000.0).contains(&minimum) {
        return Err(error(
            StatusCode::BAD_REQUEST,
            "min_trip_km must be between 0 and 1000",
        ));
    }
    for p in &request.protected_intervals {
        if !ids.contains(&p.vehicle_id) {
            return Err(error(
                StatusCode::BAD_REQUEST,
                "protected interval vehicle_id not selected",
            ));
        }
        let start = DateTime::parse_from_rfc3339(&p.start).map_err(|_| {
            error(
                StatusCode::BAD_REQUEST,
                "protected interval start must be ISO-8601",
            )
        })?;
        let end = DateTime::parse_from_rfc3339(&p.end).map_err(|_| {
            error(
                StatusCode::BAD_REQUEST,
                "protected interval end must be ISO-8601",
            )
        })?;
        if end < start {
            return Err(error(
                StatusCode::BAD_REQUEST,
                "protected interval end precedes start",
            ));
        }
    }

    let vehicle_collection = db.collection::<Document>("vehicles");
    let mut summary = DetectTripsResponse {
        total_trips_detected: 0,
        total_trips_saved: 0,
        total_inserted: 0,
        total_updated: 0,
        total_skipped: 0,
        total_superseded: 0,
        vehicles: vec![],
    };

    let total = ids.len();
    for vehicle_id in ids {
        progress(&summary, total);
        let mut vehicle_result = VehicleDetectionResult {
            vehicle_id: vehicle_id.clone(),
            status: "failed".into(),
            trips_detected: 0,
            trips_saved: 0,
            inserted: 0,
            updated: 0,
            skipped: 0,
            superseded: 0,
            threshold_minutes: None,
            trip_ids: vec![],
            details: String::new(),
        };
        let config = match vehicle_collection
            .find_one(doc! { "vehicle_id": &vehicle_id })
            .await
        {
            Ok(Some(c)) => c,
            Ok(None) => {
                vehicle_result.details = "Vehicle configuration not found".into();
                summary.vehicles.push(vehicle_result);
                continue;
            }
            Err(e) => {
                vehicle_result.details = format!("Vehicle lookup failed: {e}");
                summary.vehicles.push(vehicle_result);
                continue;
            }
        };

        let mut points: Vec<(DateTime<Utc>, Value)> = Vec::new();
        let mut gps_filter = doc! { "vehicle_id": &vehicle_id };
        if let Some(day) = selected_day {
            gps_filter.insert(
                "$or",
                vec![
                    doc! {"date": day.to_string()},
                    doc! {"date": {"$exists": false}},
                ],
            );
        }
        let cursor = gps_collection.find(gps_filter)
            .projection(doc! {"_id": 0, "timestamp": 1, "latitude": 1, "longitude": 1})
            .await;
        let mut cursor = match cursor {
            Ok(c) => c,
            Err(e) => {
                vehicle_result.details = format!("GPS query failed: {e}");
                summary.vehicles.push(vehicle_result);
                continue;
            }
        };
        let mut db_error: Option<String> = None;
        loop {
            match cursor.try_next().await {
                Ok(Some(record)) => {
                    let Some(ts) = record.get("timestamp").and_then(read_timestamp) else {
                        continue;
                    };
                    if let Some(day) = selected_day {
                        if ts.date_naive() != day {
                            continue;
                        }
                    }
                    let Some(lat) = read_number(record.get("latitude")) else {
                        continue;
                    };
                    let Some(lon) = read_number(record.get("longitude")) else {
                        continue;
                    };
                    if !lat.is_finite() || !lon.is_finite() {
                        continue;
                    }
                    points.push((ts, api::gps_point(&vehicle_id, ts, lat, lon)));
                }
                Ok(None) => break,
                Err(e) => {
                    db_error = Some(e.to_string());
                    break;
                }
            }
        }
        if let Some(error) = db_error {
            vehicle_result.details = format!("Mongo cursor failed: {error}");
            summary.vehicles.push(vehicle_result);
            continue;
        }
        if points.len() < 2 {
            vehicle_result.status = "no_data".into();
            vehicle_result.details = "Fewer than two GPS points".into();
            reconcile_scope(&db, &mut vehicle_result, selected_day).await;
            summary.vehicles.push(vehicle_result);
            continue;
        }

        points.sort_by(|(time_a, a), (time_b, b)| {
            time_a
                .cmp(time_b)
                .then_with(|| {
                    a["latitude"]
                        .as_f64()
                        .unwrap()
                        .total_cmp(&b["latitude"].as_f64().unwrap())
                })
                .then_with(|| {
                    a["longitude"]
                        .as_f64()
                        .unwrap()
                        .total_cmp(&b["longitude"].as_f64().unwrap())
                })
        });
        let point_count = points.len();
        let points: Vec<_> = points.into_iter().map(|(_, point)| point).collect();
        let mut config_json: Value = serde_json::to_value(&config)
            .map_err(|e| error(StatusCode::INTERNAL_SERVER_ERROR, e))?;
        if let Some(map) = config_json.as_object_mut() {
            map.remove("_id");
        }
        let intervals: Vec<ProtectedInterval> = request
            .protected_intervals
            .iter()
            .filter(|p| p.vehicle_id == vehicle_id)
            .cloned()
            .collect();
        let payload = json!({
            "vehicle_id": &vehicle_id,
            "vehicle_config": config_json,
            "points": points,
            "min_trip_km": minimum,
            "protected_intervals": intervals,
        });
        let snapshot = api::fingerprint(&[&payload["points"].to_string()]);
        let input = serde_json::to_vec(&payload)
            .map_err(|e| error(StatusCode::INTERNAL_SERVER_ERROR, e))?;
        drop(payload);

        let python = std::env::var("PYTHON_BIN")
            .or_else(|_| std::env::var("PYTHON_COMMAND"))
            .unwrap_or_else(|_| "python".to_string());
        let script = std::env::var("TRIP_BRIDGE_PATH")
            .unwrap_or_else(|_| "processors/trip_bridge.py".to_string());
        let mut child = match Command::new(&python)
            .arg(&script)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .kill_on_drop(true)
            .spawn()
        {
            Ok(c) => c,
            Err(e) => {
                vehicle_result.details = format!("Cannot start Python: {e}");
                summary.vehicles.push(vehicle_result);
                continue;
            }
        };
        let write_result = match child.stdin.take() {
            Some(mut stdin) => stdin.write_all(&input).await,
            None => Err(std::io::Error::other("Python stdin unavailable")),
        };
        drop(input);
        if let Err(e) = write_result {
            vehicle_result.details = format!("Cannot send GPS to Python: {e}");
            summary.vehicles.push(vehicle_result);
            continue;
        }
        let output = match tokio::time::timeout(
            std::time::Duration::from_secs(90),
            child.wait_with_output(),
        )
        .await
        {
            Ok(Ok(out)) => out,
            Ok(Err(e)) => {
                vehicle_result.details = format!("Python execution failed: {e}");
                summary.vehicles.push(vehicle_result);
                continue;
            }
            Err(_) => {
                vehicle_result.details = "Python processing timed out".into();
                summary.vehicles.push(vehicle_result);
                continue;
            }
        };
        if !output.status.success() {
            vehicle_result.details = format!(
                "Python trip detection failed: {}",
                String::from_utf8_lossy(&output.stderr)
                    .chars()
                    .take(400)
                    .collect::<String>()
            );
            summary.vehicles.push(vehicle_result);
            continue;
        }
        let detected: Value = match serde_json::from_slice(&output.stdout) {
            Ok(v) => v,
            Err(e) => {
                vehicle_result.details = format!("Bad Python JSON output: {e}");
                summary.vehicles.push(vehicle_result);
                continue;
            }
        };
        let trips = match detected.get("trips").and_then(Value::as_array) {
            Some(t) => t,
            None => {
                vehicle_result.details = "Python output has no trips array".into();
                summary.vehicles.push(vehicle_result);
                continue;
            }
        };
        vehicle_result.trips_detected = trips.len();
        vehicle_result.threshold_minutes =
            detected.get("threshold_minutes").and_then(Value::as_f64);
        summary.total_trips_detected += trips.len();
        progress(&summary, total);
        let mut last_update = std::time::Instant::now();

        let documents = trips
            .iter()
            .map(|trip| {
                let (id, mut record) = prepare_trip(trip, &vehicle_id, &trip["gps_quality"])?;
                record.insert("gps_snapshot", &snapshot);
                record.insert("detection_date", selected_day.map(|day| day.to_string()));
                record.insert("min_trip_km", minimum);
                Ok((id, record))
            })
            .collect::<Result<Vec<_>, _>>();
        let documents = match documents {
            Ok(documents) => documents,
            Err(message) => {
                vehicle_result.details = message;
                summary.vehicles.push(vehicle_result);
                continue;
            }
        };
        vehicle_result.skipped = detected["skipped"].as_array().map_or(0, Vec::len);
        for (trip_id, stored) in documents {
            match save_trip(&db, &trip_id, stored).await {
                Ok((inserted, updated)) => {
                    vehicle_result.inserted += usize::from(inserted);
                    vehicle_result.updated += usize::from(updated);
                    vehicle_result.skipped += usize::from(!inserted && !updated);
                    vehicle_result.trips_saved += 1;
                    vehicle_result.trip_ids.push(trip_id);
                    summary.total_trips_saved += 1;
                    summary.total_inserted += usize::from(inserted);
                    summary.total_updated += usize::from(updated);
                    if vehicle_result.trips_saved == vehicle_result.trips_detected
                        || last_update.elapsed().as_millis() >= 200
                    {
                        progress(&summary, total);
                        last_update = std::time::Instant::now();
                    }
                }
                Err(e) => vehicle_result
                    .details
                    .push_str(&format!(" Save {trip_id} failed: {e}.")),
            }
        }
        if vehicle_result.trips_saved == vehicle_result.trips_detected {
            reconcile_scope(&db, &mut vehicle_result, selected_day).await;
        }
        vehicle_result.status = if vehicle_result.trips_saved == vehicle_result.trips_detected
            && vehicle_result.details.is_empty()
        {
            "completed".into()
        } else {
            "partial".into()
        };
        if vehicle_result.details.is_empty() {
            vehicle_result.details = format!(
                "{} raw GPS points, {} valid trips, {} skipped segments",
                point_count,
                vehicle_result.trips_detected,
                detected["skipped"].as_array().map_or(0, Vec::len)
            );
        }
        summary.vehicles.push(vehicle_result);
    }
    for vehicle in &summary.vehicles {
        summary.total_skipped += vehicle.skipped;
        summary.total_superseded += vehicle.superseded;
    }
    progress(&summary, total);
    Ok(Json(summary))
}

async fn reconcile_scope(
    db: &Database,
    result: &mut VehicleDetectionResult,
    day: Option<NaiveDate>,
) {
    let trips = db.collection::<Document>("trips");
    let mut stale = doc! {
        "vehicle_id": &result.vehicle_id, "status": {"$ne": "superseded"},
        "ticket_split_generated": {"$ne": true},
        "trip_id": {"$nin": &result.trip_ids}
    };
    if let Some(day) = day {
        let Some(next_day) = day.succ_opt() else {
            result.details.push_str(" Date is out of range.");
            return;
        };
        let date = |field: &str, legacy: &str| {
            doc! {"$convert": {
                "input": {"$ifNull": [field, legacy]}, "to": "date", "onError": null, "onNull": null
            }}
        };
        stale.insert(
            "$expr",
            doc! {"$and": [
                {"$lt": [date("$start_time", "$start"), api::midnight(next_day)]},
                {"$gte": [date("$end_time", "$end"), api::midnight(day)]}
            ]},
        );
    }
    let reconcile = async {
        let write = trips.update_many(stale, doc! {"$set": {
            "status": "superseded", "updated_at": bson::DateTime::now(),
            "toll_count": null, "toll_cost": null, "currency": null
        }, "$unset": {"request_hash": "", "route": "", "cost_by_currency": "", "error": ""}}).await?;
        result.superseded = write.modified_count;
        let retired = trips.distinct("trip_id", doc! {
            "vehicle_id": &result.vehicle_id, "status": "superseded", "ticket_split_replaced": {"$ne": true}
        }).await?;
        if !retired.is_empty() {
            db.collection::<Document>("tolls").delete_many(doc! {"trip_id": {"$in": retired}}).await?;
        }
        Ok::<_, mongodb::error::Error>(())
    }.await;
    if let Err(error) = reconcile {
        api::internal(error);
        result
            .details
            .push_str(" Trip and toll reconciliation was incomplete. Retry detection.");
        result.status = "partial".into();
    }
}

fn prepare_trip(
    trip: &Value,
    vehicle_id: &str,
    cleaning: &Value,
) -> Result<(String, Document), String> {
    let invalid = || "Trip bridge returned invalid trip metadata".to_owned();
    let trip_id = trip["trip_id"]
        .as_str()
        .filter(|id| !id.is_empty())
        .ok_or_else(invalid)?;
    let instant = |key: &str| {
        trip[key]
            .as_str()
            .and_then(|value| DateTime::parse_from_rfc3339(value).ok())
            .map(|time| time.to_utc())
            .ok_or_else(invalid)
    };
    let start = instant("start")?;
    let end = instant("end")?;
    let csv = trip["gps_csv"].as_str().ok_or_else(invalid)?;
    let vehicle_type = trip["tollguru_type"].as_str().ok_or_else(invalid)?;
    let count = trip["gps_points"]
        .as_i64()
        .filter(|count| *count >= 2)
        .ok_or_else(invalid)?;
    if trip["vehicle_id"].as_str() != Some(vehicle_id)
        || end < start
        || vehicle_type.is_empty()
        || trip["trip_number"]
            .as_u64()
            .is_none_or(|number| number == 0)
        || trip["distance_km"]
            .as_f64()
            .is_none_or(|distance| distance < 0.0)
        || crate::trip_tolls::coordinates(csv)
            .ok()
            .is_none_or(|points| points.len() != count as usize)
    {
        return Err(invalid());
    }
    let mut document = bson::to_document(trip).map_err(|_| invalid())?;
    document.insert(
        "start_time",
        bson::DateTime::from_millis(start.timestamp_millis()),
    );
    document.insert(
        "end_time",
        bson::DateTime::from_millis(end.timestamp_millis()),
    );
    document.insert("date", start.date_naive().to_string());
    document.insert(
        "duration_seconds",
        (end - start).num_milliseconds() as f64 / 1000.0,
    );
    document.insert("gps_point_count", count);
    document.insert(
        "gps_quality",
        bson::to_bson(cleaning).map_err(|_| invalid())?,
    );
    document.insert("source_hash", api::fingerprint(&[csv, vehicle_type]));
    Ok((trip_id.into(), document))
}

async fn save_trip(
    db: &Database,
    trip_id: &str,
    mut stored: Document,
) -> mongodb::error::Result<(bool, bool)> {
    let trips = db.collection::<Document>("trips");
    let key = doc! {"trip_id": trip_id};
    let existing = trips.find_one(key.clone()).await?;
    if let Some(previous) = existing.as_ref().filter(|trip| trip.get_bool("ticket_split_replaced") == Ok(true)) {
        if previous.get("source_hash") == stored.get("source_hash") {
            return Ok((false, false));
        }
        return Err(mongodb::error::Error::custom("GPS changed for a source trip already published by ticket-aware splitting"));
    }
    let same_source = existing.as_ref().is_some_and(|previous| {
        previous.get_str("source_hash").ok() == stored.get_str("source_hash").ok()
            && previous.get_str("status").ok() != Some("superseded")
    });
    let cleanup = || async {
        db.collection::<Document>("tolls")
            .delete_many(key.clone())
            .await
    };
    if same_source
        && existing.as_ref().is_some_and(|previous| {
            stored
                .iter()
                .all(|(key, value)| previous.get(key) == Some(value))
        })
    {
        if existing
            .as_ref()
            .and_then(|trip| trip.get_str("status").ok())
            == Some("detected")
        {
            cleanup().await?;
        }
        return Ok((false, false));
    }
    let now = bson::DateTime::now();
    stored.insert("updated_at", now);
    let mut update = doc! {"$setOnInsert": {"created_at": now}};
    if !same_source {
        stored.extend(
            doc! {"status": "detected", "toll_count": null, "toll_cost": null, "currency": null},
        );
        update.insert(
            "$unset",
            doc! {"request_hash": "", "route": "", "cost_by_currency": "", "error": ""},
        );
    }
    update.insert("$set", stored);
    let result = trips.update_one(key.clone(), update).upsert(true).await?;
    if !same_source && existing.is_some() {
        cleanup().await?;
    }
    Ok((result.upserted_id.is_some(), result.modified_count > 0))
}
