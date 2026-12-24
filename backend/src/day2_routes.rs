use crate::api::{self, number as read_number, timestamp as read_timestamp};
use axum::{extract::State, http::StatusCode, Json};
use chrono::{DateTime, NaiveDate, Utc};
use futures::{stream, StreamExt, TryStreamExt};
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
    /// UTC reporting date, optional. The full trace is segmented before filtering.
    pub date: Option<String>,
    pub from: Option<String>,
    pub to: Option<String>,
    /// Omit for 1km minimum distance.
    pub min_trip_km: Option<f64>,
    /// Known ticket-road entry/exit windows; protects them from splitting.
    #[serde(default)]
    pub protected_intervals: Vec<ProtectedInterval>,
    #[serde(default)]
    pub recover_verified_ticket_segments: bool,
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
    pub skipped_segments: Vec<Value>,
    pub manifest: Value,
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

fn reporting_window(request: &DetectTripsRequest) -> Result<Option<(NaiveDate, NaiveDate)>, api::Error> {
    let pair = match (&request.date, &request.from, &request.to) {
        (None, None, None) => return Ok(None),
        (Some(day), None, None) => (day, day),
        (None, Some(from), Some(to)) => (from, to),
        _ => return Err(api::bad("Supply either date or both from and to")),
    };
    let first = api::day(pair.0)?;
    let last = api::day(pair.1)?;
    if last < first {
        return Err(api::bad("from must be on or before to"));
    }
    let end = last.succ_opt().ok_or_else(|| api::bad("Reporting end is out of range"))?;
    Ok(Some((first, end)))
}

fn intersects(trip: &Document, scope: Option<(NaiveDate, NaiveDate)>) -> bool {
    scope.is_none_or(|(first, end)| {
        trip.get_datetime("start_time").is_ok_and(|time| *time < api::midnight(end))
            && trip.get_datetime("end_time").is_ok_and(|time| *time >= api::midnight(first))
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn each_overlapping_day_selects_the_same_cross_midnight_trip() {
        let start = bson::DateTime::parse_rfc3339_str("2026-12-01T22:00:00Z").unwrap();
        let end = bson::DateTime::parse_rfc3339_str("2026-12-02T04:00:00Z").unwrap();
        let trip = doc! {"trip_id": "same-start", "start_time": start, "end_time": end};
        for date in ["2026-12-01", "2026-12-02"] {
            let request = serde_json::from_value(json!({"vehicles":"v", "date":date})).unwrap();
            assert!(intersects(&trip, reporting_window(&request).unwrap()));
        }
        let request = serde_json::from_value(json!({"vehicles":"v", "from":"2026-12-01", "to":"2026-12-02"})).unwrap();
        assert!(intersects(&trip, reporting_window(&request).unwrap()));
        let request = serde_json::from_value(json!({"vehicles":"v", "date":"2026-12-03"})).unwrap();
        assert!(!intersects(&trip, reporting_window(&request).unwrap()));
    }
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
        // Each worker loads a vehicle's complete GPS history and runs a Python process.
        let result = detect(&db, request, 1, |summary, total| {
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
    concurrency: usize,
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
    let scope = reporting_window(&request)?;
    let requested_minimum = request.min_trip_km.unwrap_or(1.0);
    if !requested_minimum.is_finite() || !(0.0..=1000.0).contains(&requested_minimum) {
        return Err(error(
            StatusCode::BAD_REQUEST,
            "min_trip_km must be between 0 and 1000",
        ));
    }
    let minimum = requested_minimum.max(1.0);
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
    let mut workers = stream::iter(ids.into_iter().enumerate())
        .map(|(index, vehicle_id)| {
            let request = &request;
            async move { (index, detect_vehicle(db, request, vehicle_id, scope, minimum).await) }
        })
        .buffer_unordered(concurrency);
    let mut order = Vec::with_capacity(total);
    let mut first_error = None;
    progress(&summary, total);
    while let Some((index, result)) = workers.next().await {
        let vehicle = match result {
            Ok(vehicle) => vehicle,
            Err(error) => {
                first_error.get_or_insert(error);
                continue;
            }
        };
        summary.total_trips_detected += vehicle.trips_detected;
        summary.total_trips_saved += vehicle.trips_saved;
        summary.total_inserted += vehicle.inserted;
        summary.total_updated += vehicle.updated;
        summary.total_skipped += vehicle.skipped;
        summary.total_superseded += vehicle.superseded;
        summary.vehicles.push(vehicle);
        order.push(index);
        progress(&summary, total);
    }
    if let Some(error) = first_error {
        return Err(error);
    }
    let mut ordered: Vec<_> = order.into_iter().zip(summary.vehicles).collect();
    ordered.sort_unstable_by_key(|(index, _)| *index);
    summary.vehicles = ordered.into_iter().map(|(_, vehicle)| vehicle).collect();
    Ok(Json(summary))
}

async fn detect_vehicle(
    db: &Database,
    request: &DetectTripsRequest,
    vehicle_id: String,
    scope: Option<(NaiveDate, NaiveDate)>,
    minimum: f64,
) -> Result<VehicleDetectionResult, api::Error> {
    let vehicle_collection = db.collection::<Document>("vehicles");
    let gps_collection = db.collection::<Document>("gps_points");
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
        skipped_segments: vec![],
        manifest: Value::Null,
        details: String::new(),
    };
    let config = match vehicle_collection
        .find_one(doc! { "vehicle_id": &vehicle_id })
        .await
    {
        Ok(Some(c)) => c,
        Ok(None) => {
            vehicle_result.details = "Vehicle configuration not found".into();
            return Ok(vehicle_result);
        }
        Err(e) => {
            vehicle_result.details = format!("Vehicle lookup failed: {e}");
            return Ok(vehicle_result);
        }
    };

    let mut points: Vec<(DateTime<Utc>, Value)> = Vec::new();
    // Use the same input and learned stop threshold for overlapping requests.
    let cursor = gps_collection.find(doc! { "vehicle_id": &vehicle_id })
        .projection(doc! {"_id": 0, "timestamp_exact": 1, "timestamp_utc": 1, "timestamp": 1, "latitude": 1, "longitude": 1,
            "speed_mph":1,"speed_kmh":1,"speed_kph":1,"ignition_on":1,"ignition":1,"engine_on":1,"engine_status":1})
        .await;
    let mut cursor = match cursor {
        Ok(c) => c,
        Err(e) => {
            vehicle_result.details = format!("GPS query failed: {e}");
            return Ok(vehicle_result);
        }
    };
    let mut db_error: Option<String> = None;
    loop {
        match cursor.try_next().await {
            Ok(Some(record)) => {
                let Some(ts) = ["timestamp_exact", "timestamp_utc", "timestamp"].into_iter()
                    .find_map(|key| record.get(key).and_then(read_timestamp)) else {
                    continue;
                };
                let Some(lat) = read_number(record.get("latitude")) else {
                    continue;
                };
                let Some(lon) = read_number(record.get("longitude")) else {
                    continue;
                };
                if !lat.is_finite() || !lon.is_finite() {
                    continue;
                }
                let mut point = api::gps_point(&vehicle_id, ts, lat, lon);
                for key in ["speed_mph", "speed_kmh", "speed_kph", "ignition_on", "ignition", "engine_on", "engine_status"] {
                    if let Some(value) = record.get(key).and_then(|value| serde_json::to_value(value).ok()) {
                        point[key] = value;
                    }
                }
                points.push((ts, point));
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
        return Ok(vehicle_result);
    }
    if points.is_empty() {
        vehicle_result.status = "no_data".into();
        vehicle_result.details = "No GPS points".into();
        return Ok(vehicle_result);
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
    let manifests = db.collection::<Document>("trip_split_manifests");
    let manifest_key = doc! {"_id": &vehicle_id};
    let previous_manifest = manifests.find_one(manifest_key.clone()).await.map_err(api::internal)?;
    let mut intervals: Vec<ProtectedInterval> = request
        .protected_intervals
        .iter()
        .filter(|p| p.vehicle_id == vehicle_id)
        .cloned()
        .collect();
    if let Some(prior) = previous_manifest.as_ref() {
        intervals.extend(prior.get_array("merged_boundaries").into_iter().flatten().filter_map(|row| {
            let row = row.as_document()?;
            Some(ProtectedInterval {
                vehicle_id: vehicle_id.clone(),
                start: row.get_str("entry").ok()?.into(),
                end: row.get_str("exit").ok()?.into(),
            })
        }));
    }
    let mut event_pipeline = vec![doc! {"$match": {"vehicle_id": &vehicle_id}}];
    event_pipeline.extend(crate::dashboard::canonical_tolls());
    event_pipeline.push(doc! {"$project": {"toll_type": 1, "timestamp": 1, "entry_time": 1, "exit_time": 1}});
    let events: Vec<Document> = db.collection::<Document>("tolls").aggregate(event_pipeline)
        .await.map_err(api::internal)?.try_collect().await.map_err(api::internal)?;
    let mut toll_events = Vec::new();
    for event in events {
        let instant = |key| event.get(key).and_then(read_timestamp);
        if event.get_str("toll_type") == Ok("ticket") {
            let entry = instant("entry_time");
            let exit = instant("exit_time");
            if let Some(entry) = entry {
                toll_events.push(json!({"time": entry.to_rfc3339(), "ticket_entry": true}));
                if let Some(exit) = exit.filter(|exit| *exit > entry) {
                    intervals.push(ProtectedInterval {
                        vehicle_id: vehicle_id.clone(), start: entry.to_rfc3339(), end: exit.to_rfc3339(),
                    });
                }
            }
            if let Some(exit) = exit {
                toll_events.push(json!({"time": exit.to_rfc3339(), "ticket_entry": false}));
            }
        } else if let Some(time) = instant("timestamp") {
            toll_events.push(json!({"time": time.to_rfc3339(), "ticket_entry": false}));
        }
    }
    let mut payload = json!({
        "vehicle_id": &vehicle_id,
        "toll_events": toll_events,
        "vehicle_config": config_json,
        "min_trip_km": minimum,
            "recover_verified_ticket_segments": request.recover_verified_ticket_segments,
        "protected_intervals": intervals,
    });
    payload["points"] = Value::Array(points);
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
            return Ok(vehicle_result);
        }
    };
    let write_result = match child.stdin.take() {
        Some(mut stdin) => stdin.write_all(&input).await,
        None => Err(std::io::Error::other("Python stdin unavailable")),
    };
    drop(input);
    if let Err(e) = write_result {
        vehicle_result.details = format!("Cannot send GPS to Python: {e}");
        return Ok(vehicle_result);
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
            return Ok(vehicle_result);
        }
        Err(_) => {
            vehicle_result.details = "Python processing timed out".into();
            return Ok(vehicle_result);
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
        return Ok(vehicle_result);
    }
    let detected: Value = match serde_json::from_slice(&output.stdout) {
        Ok(v) => v,
        Err(e) => {
            vehicle_result.details = format!("Bad Python JSON output: {e}");
            return Ok(vehicle_result);
        }
    };
    let trips = match detected.get("trips").and_then(Value::as_array) {
        Some(t) => t,
        None => {
            vehicle_result.details = "Python output has no trips array".into();
            return Ok(vehicle_result);
        }
    };
    vehicle_result.threshold_minutes =
        detected.get("threshold_minutes").and_then(Value::as_f64);
    vehicle_result.manifest = detected["manifest"].clone();
    manifests.update_one(manifest_key, doc! {"$set": {
        "splitter": bson::to_bson(&vehicle_result.manifest).map_err(api::internal)?,
    }}).upsert(true).await.map_err(api::internal)?;

    let documents = trips
        .iter()
        .map(|trip| {
            let (id, mut record) = prepare_trip(trip, &vehicle_id, &trip["gps_quality"])?;
            record.insert("gps_snapshot", &snapshot);
            record.insert("detection_date", record.get("date").cloned());
            record.insert("min_trip_km", minimum);
            Ok((id, record))
        })
        .collect::<Result<Vec<_>, _>>();
    let documents = match documents {
        Ok(documents) => documents,
        Err(message) => {
            vehicle_result.details = message;
            return Ok(vehicle_result);
        }
    };
    let documents: Vec<_> = documents.into_iter().filter(|(_, trip)| intersects(trip, scope)).collect();
    vehicle_result.trips_detected = documents.len();
    vehicle_result.skipped_segments = detected["skipped"].as_array().into_iter().flatten().filter(|segment| {
        scope.is_none_or(|(first, end)| {
            let time = |key: &str| segment[key].as_str().and_then(|text| bson::DateTime::parse_rfc3339_str(text).ok());
            time("start").is_some_and(|time| time < api::midnight(end))
                && time("end").is_some_and(|time| time >= api::midnight(first))
        })
    }).cloned().collect();
    vehicle_result.skipped = vehicle_result.skipped_segments.len();
    for (trip_id, stored) in documents {
        let saved = async {
            let (inserted, updated) = save_trip(db, &trip_id, stored.clone()).await?;
            let fragments = retire_midnight_fragments(db, &trip_id, &stored).await?;
            Ok::<_, mongodb::error::Error>((inserted, updated, fragments))
        }.await;
        match saved {
            Ok((inserted, updated, fragments)) => {
                vehicle_result.inserted += usize::from(inserted);
                vehicle_result.updated += usize::from(updated);
                vehicle_result.superseded += fragments;
                vehicle_result.skipped += usize::from(!inserted && !updated);
                vehicle_result.trips_saved += 1;
                vehicle_result.trip_ids.push(trip_id);

            }
            Err(e) => vehicle_result
                .details
                .push_str(&format!(" Save {trip_id} failed: {e}.")),
        }
    }
    if vehicle_result.trips_saved == vehicle_result.trips_detected {
        reconcile_scope(db, &mut vehicle_result, scope).await;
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
            vehicle_result.skipped_segments.len()
        );
    }
    Ok(vehicle_result)
}

async fn reconcile_scope(
    db: &Database,
    result: &mut VehicleDetectionResult,
    scope: Option<(NaiveDate, NaiveDate)>,
) {
    let trips = db.collection::<Document>("trips");
    let mut stale = doc! {
        "vehicle_id": &result.vehicle_id, "status": {"$ne": "superseded"},
        "ticket_split_generated": {"$ne": true},
        "trip_id": {"$nin": &result.trip_ids}
    };
    if let Some((first, end)) = scope {
        let date = |field: &str, legacy: &str| {
            doc! {"$convert": {
                "input": {"$ifNull": [field, legacy]}, "to": "date", "onError": null, "onNull": null
            }}
        };
        stale.insert(
            "$expr",
            doc! {"$and": [
                {"$gte": [date("$start_time", "$start"), api::midnight(first)]},
                {"$lt": [date("$start_time", "$start"), api::midnight(end)]}
            ]},
        );
    }
    let reconcile = async {
        let write = trips.update_many(stale, doc! {"$set": {
            "status": "superseded", "updated_at": bson::DateTime::now()
        }}).await?;
        result.superseded += write.modified_count;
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

fn trace_contains(full: &str, fragment: &str) -> bool {
    let Some((_, observations)) = fragment.split_once('\n') else { return false; };
    !observations.trim().is_empty() && full.contains(&format!("\n{}\n", observations.trim_end_matches(['\r', '\n'])))
}

async fn retire_midnight_fragments(db: &Database, id: &str, trip: &Document) -> mongodb::error::Result<u64> {
    let (Ok(start), Ok(end), Ok(trace)) = (trip.get_datetime("start_time"), trip.get_datetime("end_time"), trip.get_str("gps_csv")) else {
        return Ok(0);
    };
    let (Some(first), Some(last)) = (read_timestamp(&bson::Bson::DateTime(*start)), read_timestamp(&bson::Bson::DateTime(*end))) else {
        return Ok(0);
    };
    if first.date_naive() == last.date_naive() {
        return Ok(0);
    }
    let trips = db.collection::<Document>("trips");
    let candidates: Vec<Document> = trips.find(doc! {
        "vehicle_id": trip.get("vehicle_id"), "trip_id": {"$ne": id}, "status": {"$ne": "superseded"},
        "ticket_split_generated": {"$ne": true}, "start_time": {"$gt": *start, "$lte": *end},
        "end_time": {"$lte": *end},
    }).projection(doc! {"gps_csv": 1, "start_time": 1, "end_time": 1}).await?.try_collect().await?;
    let retired: Vec<_> = candidates.iter().filter_map(|candidate| {
        let start = read_timestamp(candidate.get("start_time")?)?;
        let end = read_timestamp(candidate.get("end_time")?)?;
        (start.date_naive() == end.date_naive() && start.date_naive() > first.date_naive()
            && trace_contains(trace, candidate.get_str("gps_csv").ok()?)).then(|| candidate.get_object_id("_id").ok()).flatten()
    }).collect();
    if retired.is_empty() { return Ok(0); }
    let write = trips.update_many(doc! {"_id": {"$in": retired}, "status": {"$ne": "superseded"}},
        doc! {"$set": {"status": "superseded", "superseded_by": id, "updated_at": bson::DateTime::now()}}).await?;
    Ok(write.modified_count)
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

pub(crate) async fn save_trip(
    db: &Database,
    trip_id: &str,
    mut stored: Document,
) -> mongodb::error::Result<(bool, bool)> {
    let trips = db.collection::<Document>("trips");
    let key = doc! {"trip_id": trip_id};
    let existing = trips.find_one(key.clone()).await?;
    if let Some(previous) = existing.as_ref().filter(|trip| trip.get_bool("ticket_split_replaced") == Ok(true)) {
        if previous.get("gps_csv") == stored.get("gps_csv") {
            return Ok((false, false));
        }
        return Err(mongodb::error::Error::custom("GPS changed for a source trip already published by ticket-aware splitting"));
    }
    let same_source = existing.as_ref().is_some_and(|previous| {
        previous.get("gps_csv") == stored.get("gps_csv")
            && previous.get_str("status").ok() != Some("superseded")
    });
    if same_source
        && existing.as_ref().is_some_and(|previous| {
            stored
                .iter()
                .all(|(key, value)| previous.get(key) == Some(value))
        })
    {
        return Ok((false, false));
    }
    let now = bson::DateTime::now();
    stored.insert("updated_at", now);
    let mut update = doc! {"$setOnInsert": {"created_at": now}};
    if !same_source {
        if let Some(previous) = &existing {
            crate::trip_tolls::archive_pricing(db, trip_id, previous).await?;
        }
        stored.extend(
            doc! {"status": "detected", "toll_count": null, "toll_cost": null, "currency": null},
        );
        update.insert(
            "$unset",
            doc! {"request_hash": "", "pricing_input_hash": "", "route": "", "cost_by_currency": "", "error": "",
                "pricing_complete": "", "route_payment_rates": "", "toll_price_range": "", "comparable_minimum_toll": "",
                "express_lane_toll": "", "express_lane_rates": "", "comparable_minimum_with_express": ""},
        );
    }
    update.insert("$set", stored);
    let result = trips.update_one(key.clone(), update).upsert(true).await?;
    Ok((result.upserted_id.is_some(), result.modified_count > 0))
}
