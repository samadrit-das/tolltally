use crate::api::{self, number, timestamp};
use axum::{
    extract::{Query, State},
    http::StatusCode,
    Json,
};
use chrono::{DateTime, NaiveDate, Utc};
use futures::TryStreamExt;
use mongodb::{
    bson::{doc, Document},
    Database,
};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::process::Stdio;
use tokio::{io::AsyncWriteExt, process::Command};

#[derive(Deserialize)]
pub struct Day3Query {
    pub vehicle: String,
    pub date: Option<String>,
    #[serde(default)]
    pub retry: bool,
}

fn attach_daily_comparison(result: &mut Value) {
    let modes = &result["modes"];
    let a = &modes["whole_day"]["summary"];
    let b = &modes["day2"]["summary"];
    let c = &modes["thirty_min"]["summary"];
    let completed = |s: &Value| s["status"].as_str() == Some("complete");
    let delta = |s: &Value| -> Value {
        if !completed(a) || !completed(s) {
            return json!({"status": "incomplete", "toll_count_difference": null,
                          "toll_cost_difference": null});
        }
        let counts = s["toll_count"].as_i64().zip(a["toll_count"].as_i64());
        let prices = s["toll_cost"]
            .as_f64()
            .zip(a["toll_cost"].as_f64())
            .filter(|_| s["currency"] == a["currency"]);
        match (counts, prices) {
            (Some((sc, ac)), Some((sp, ap))) => json!({
                "status": "compared",
                "toll_count_difference": sc - ac,
                "toll_cost_difference": ((sp - ap) * 100.0).round() / 100.0
            }),
            _ => json!({"status": "incomplete", "toll_count_difference": null,
                         "toll_cost_difference": null}),
        }
    };
    result["daily_comparison"] = json!({
        "whole_day": a,
        "sum_day2_trips": b,
        "sum_30min_chunks": c,
        "day2_minus_whole_day": delta(b),
        "thirty_min_minus_whole_day": delta(c),
        "note": "Independent strategies; incomplete modes have unknown totals. Whole-day is not ground truth."
    });
}

type ApiError = (StatusCode, String);
fn err(code: StatusCode, message: impl ToString) -> ApiError {
    (code, message.to_string())
}

/// GET /api/day3/analyze?vehicle=921744111967402&date=2026-12-02
/// The date is optional: if omitted, choose the latest UTC day with 2+ valid points.
pub async fn analyze_vehicle(
    State(db): State<Database>,
    Query(query): Query<Day3Query>,
) -> Result<Json<Value>, ApiError> {
    let vehicle = query.vehicle.trim();
    if vehicle.is_empty() || vehicle.len() > 128 {
        return Err(err(
            StatusCode::BAD_REQUEST,
            "vehicle must be 1-128 characters",
        ));
    }
    let vehicle_coll = db.collection::<Document>("vehicles");

    let config = vehicle_coll
        .find_one(doc! { "vehicle_id": vehicle })
        .await
        .map_err(|e| err(StatusCode::INTERNAL_SERVER_ERROR, e))?
        .ok_or_else(|| err(StatusCode::NOT_FOUND, "Vehicle configuration not found"))?;
    let mut config_json =
        serde_json::to_value(&config).map_err(|e| err(StatusCode::INTERNAL_SERVER_ERROR, e))?;
    if let Some(o) = config_json.as_object_mut() {
        o.remove("_id");
    }

    if let Some(day) = query.date.as_deref().map(api::day).transpose()? {
        return analyze_day(&db, vehicle, &config_json, day, query.retry).await;
    }
    // Keep only the first valid instant and a second-instant flag for each UTC day.
    let mut days = BTreeMap::new();
    let mut candidates = db
        .collection::<Document>("gps_points")
        .find(doc! {"vehicle_id": vehicle})
        .projection(doc! {"_id": 0, "timestamp": 1, "latitude": 1, "longitude": 1})
        .await
        .map_err(api::internal)?;
    while let Some(record) = candidates.try_next().await.map_err(api::internal)? {
        if let Some((time, _, _)) = gps_sample(&record) {
            let entry = days.entry(time.date_naive()).or_insert((time, false));
            entry.1 |= time != entry.0;
        }
    }
    for (day, (_, has_two_instants)) in days.into_iter().rev() {
        if has_two_instants {
            match analyze_day(&db, vehicle, &config_json, day, query.retry).await {
                Err((StatusCode::UNPROCESSABLE_ENTITY, _)) => continue,
                result => return result,
            }
        }
    }
    Err(err(
        StatusCode::UNPROCESSABLE_ENTITY,
        format!("No UTC day has 2+ usable GPS points for vehicle {vehicle}"),
    ))
}

fn gps_sample(record: &Document) -> Option<(DateTime<Utc>, f64, f64)> {
    let time = timestamp(record.get("timestamp")?)?;
    let latitude = number(record.get("latitude"))?;
    let longitude = number(record.get("longitude"))?;
    (latitude != 0.0 && longitude != 0.0 && latitude.abs() <= 90.0 && longitude.abs() <= 180.0)
        .then_some((time, latitude, longitude))
}

async fn analyze_day(
    db: &Database,
    vehicle: &str,
    config_json: &Value,
    selected: NaiveDate,
    retry: bool,
) -> Result<Json<Value>, ApiError> {
    let gps_coll = db.collection::<Document>("gps_points");
    let reports = db.collection::<Document>("day3_analyses");
    let gps_filter = doc! {"vehicle_id": vehicle, "$or": [
        {"date": selected.to_string()}, {"date": {"$exists": false}}
    ]};
    let mut cursor = gps_coll
        .find(gps_filter)
        .await
        .map_err(|e| err(StatusCode::INTERNAL_SERVER_ERROR, e))?;
    let mut records: Vec<(DateTime<Utc>, f64, f64)> = Vec::new();
    while let Some(record) = cursor
        .try_next()
        .await
        .map_err(|e| err(StatusCode::INTERNAL_SERVER_ERROR, e))?
    {
        let Some((ts, lat, lon)) = gps_sample(&record) else {
            continue;
        };
        if ts.date_naive() != selected {
            continue;
        }
        if records.len() >= 100_000 {
            return Err(err(
                StatusCode::PAYLOAD_TOO_LARGE,
                "Over 100000 GPS points on the selected day",
            ));
        }
        records.push((ts, lat, lon));
    }
    if records.len() < 2 {
        return Err(err(
            StatusCode::UNPROCESSABLE_ENTITY,
            "Fewer than two valid GPS points on the selected UTC day",
        ));
    }
    records.sort_by(|(a, lat_a, lon_a), (b, lat_b, lon_b)| {
        a.cmp(b)
            .then_with(|| lat_a.total_cmp(lat_b))
            .then_with(|| lon_a.total_cmp(lon_b))
    });
    let records: Vec<Value> = records
        .into_iter()
        .map(|(ts, lat, lon)| api::gps_point(vehicle, ts, lat, lon))
        .collect();
    let day_str = selected.format("%Y-%m-%d").to_string();
    let gps_snapshot = api::fingerprint(&[&json!(records).to_string()]);
    let stored: Vec<Document> = db
        .collection::<Document>("trips")
        .find(
            doc! {"vehicle_id": vehicle, "detection_date": &day_str, "gps_snapshot": &gps_snapshot,
            "min_trip_km": 1.0, "status": {"$ne": "superseded"}},
        )
        .sort(doc! {"trip_number": 1})
        .projection(doc! {"_id": 0, "gps_csv": 1, "trip_id": 1})
        .await
        .map_err(api::internal)?
        .try_collect()
        .await
        .map_err(api::internal)?;
    let baseline = db
        .collection::<Document>("tolltally_baselines")
        .find_one(doc! {"vehicle_id":vehicle, "date":&day_str})
        .await
        .map_err(|e| err(StatusCode::INTERNAL_SERVER_ERROR, e))?;
    let baseline_json = baseline.map(|mut b| {
        b.remove("_id");
        serde_json::to_value(b).unwrap_or(Value::Null)
    });
    let input = json!({"vehicle_id":vehicle, "vehicle_config":config_json,
                        "date":&day_str, "points":records,
                        "stored_trips":stored,
                        "dashboard_reference": baseline_json});
    let gps_hash = api::fingerprint(&[
        "day3-v2",
        &input.to_string(),
        &std::env::var("TOLLGURU_API_URL").unwrap_or_default(),
        &std::env::var("DAY3_MAX_CALLS").unwrap_or_default(),
    ]);
    let key = doc! {"vehicle_id":vehicle, "date":&day_str, "gps_hash":&gps_hash};
    let cached = reports.find_one(key.clone()).await.map_err(api::internal)?;
    if !retry {
        if let Some(mut result) = cached
            .as_ref()
            .and_then(|saved| saved.get_str("analysis_json").ok())
            .and_then(|raw| serde_json::from_str::<Value>(raw).ok())
        {
            result["cached"] = json!(true);
            return Ok(Json(result));
        }
    }
    let _processing = api::PROCESSING.try_lock().map_err(|_| {
        err(
            StatusCode::CONFLICT,
            "An import, trip detection, or toll calculation is running",
        )
    })?;
    let input_bytes =
        serde_json::to_vec(&input).map_err(|e| err(StatusCode::INTERNAL_SERVER_ERROR, e))?;
    let python = std::env::var("PYTHON_BIN")
        .or_else(|_| std::env::var("PYTHON_COMMAND"))
        .unwrap_or_else(|_| "python".into());
    let script =
        std::env::var("DAY3_SCRIPT").unwrap_or_else(|_| "processors/day3_engine.py".into());
    let mut child = Command::new(python)
        .arg(script)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .kill_on_drop(true)
        .spawn()
        .map_err(|e| {
            err(
                StatusCode::INTERNAL_SERVER_ERROR,
                format!("Python could not start: {e}"),
            )
        })?;
    let Some(mut stdin) = child.stdin.take() else {
        return Err(err(
            StatusCode::INTERNAL_SERVER_ERROR,
            "Python stdin missing",
        ));
    };
    stdin
        .write_all(&input_bytes)
        .await
        .map_err(|e| err(StatusCode::INTERNAL_SERVER_ERROR, e))?;
    drop(stdin);
    // A single vehicle-day may require dozens of sequential API requests.
    let output = tokio::time::timeout(
        std::time::Duration::from_secs(1200),
        child.wait_with_output(),
    )
    .await
    .map_err(|_| err(StatusCode::GATEWAY_TIMEOUT, "Day 3 worker timed out"))?
    .map_err(|e| err(StatusCode::INTERNAL_SERVER_ERROR, e))?;
    if !output.status.success() {
        if output.status.code() == Some(2) {
            return Err(err(
                StatusCode::UNPROCESSABLE_ENTITY,
                "Fewer than two usable GPS points after cleaning",
            ));
        }
        let message = String::from_utf8_lossy(&output.stderr);
        return Err(err(
            StatusCode::BAD_GATEWAY,
            message.chars().take(500).collect::<String>(),
        ));
    }
    let mut result: Value = serde_json::from_slice(&output.stdout).map_err(|e| {
        err(
            StatusCode::BAD_GATEWAY,
            format!("Python returned invalid JSON: {e}"),
        )
    })?;
    attach_daily_comparison(&mut result);
    let doc = doc! {
        "vehicle_id":vehicle, "date":&day_str, "gps_hash":&gps_hash,
        "analysis_json": serde_json::to_string(&result).unwrap_or_default(),
        "updated_at":mongodb::bson::DateTime::now()
    };
    if doc
        .get_str("analysis_json")
        .map_or(false, |v| v.len() > 12_000_000)
    {
        return Err(err(
            StatusCode::PAYLOAD_TOO_LARGE,
            "Analysis exceeds MongoDB document limit",
        ));
    }
    // Distinct per GPS hash. Add a unique index in setup.
    reports
        .update_one(key, doc! {"$set": doc.clone()})
        .upsert(true)
        .await
        .map_err(|e| {
            err(
                StatusCode::INTERNAL_SERVER_ERROR,
                format!("Cannot save analysis: {e}"),
            )
        })?;
    result["cached"] = json!(false);
    Ok(Json(result))
}
