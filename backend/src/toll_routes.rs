use crate::api::{self, number as read_number, timestamp as read_timestamp};
use axum::{extract::State, http::StatusCode, Json};
use futures::TryStreamExt;
use mongodb::{
    bson::{doc, Document},
    Database,
};
use serde::{Deserialize, Serialize};
use serde_json::json;
use sha2::{Digest, Sha256};
use std::collections::HashSet;

#[derive(Deserialize)]
pub struct CalculateRequest {
    pub vehicles: String,     // "TRUCK_101,TRUCK_102" or "all"
    pub date: Option<String>, // YYYY-MM-DD, optional
    pub max_calls: Option<usize>,
}

#[derive(Serialize)]
pub struct CalculateResult {
    pub vehicle_id: String,
    pub date: String,
    pub status: String,
    pub details: String,
}

#[derive(Serialize)]
pub struct CalculateResponse {
    pub api_calls: usize,
    pub results: Vec<CalculateResult>,
}
use serde_json::Value;

fn price(value: Option<&Value>) -> Option<f64> {
    let amount = match value? {
        Value::Number(n) => n.as_f64(),
        Value::String(s) => s.parse::<f64>().ok(),
        Value::Object(o) => {
            return price(o.get("value").or_else(|| o.get("amount")));
        }
        _ => None,
    }?;

    if amount.is_finite() && amount >= 0.0 {
        Some(amount)
    } else {
        None
    }
}

fn toll_charge(toll: &Value) -> Option<f64> {
    // Tag-specific fields only. Do not silently mix payment methods.
    ["tagCost", "tagPriCost"]
        .iter()
        .find_map(|key| price(toll.get(*key)))
}

fn route_charge(route: &Value) -> Option<f64> {
    let costs = route.get("costs")?;

    price(costs.get("tag"))
        .or_else(|| price(costs.get("minimumTollCost")))
}
fn calculate_gps_distance(csv_text: &str) -> f64 {
    let mut total_km = 0.0;
    let mut previous: Option<(f64, f64)> = None;

    for line in csv_text.lines().skip(1) {
        let values: Vec<&str> = line.split(',').collect();

        if values.len() < 2 {
            continue;
        }

        let (Ok(lat), Ok(lon)) = (values[0].parse::<f64>(), values[1].parse::<f64>()) else {
            continue;
        };

        if let Some((prev_lat, prev_lon)) = previous {
            let radius = 6371.0_f64;

            let dlat = (lat - prev_lat).to_radians();
            let dlon = (lon - prev_lon).to_radians();

            let a = (dlat / 2.0).sin().powi(2)
                + prev_lat.to_radians().cos() * lat.to_radians().cos() * (dlon / 2.0).sin().powi(2);

            let c = 2.0 * a.sqrt().atan2((1.0 - a).max(0.0).sqrt());

            total_km += radius * c;
        }

        previous = Some((lat, lon));
    }

    total_km
}
// Returns true when a new TollGuru request was made.
async fn calculate_group(
    db: &Database,
    client: &reqwest::Client,
    api_url: &str,
    api_key: &str,
    vehicle_id: &str,
    day: &str,
    csv_text: &str,
) -> (bool, CalculateResult) {
    let mut result = CalculateResult {
        vehicle_id: vehicle_id.to_string(),
        date: day.to_string(),
        status: "failed".to_string(),
        details: String::new(),
    };

    let hash = Sha256::digest(csv_text.as_bytes())
        .iter()
        .map(|byte| format!("{:02x}", byte))
        .collect::<String>();
    let responses = db.collection::<Document>("api_responses");

    // Use the vehicle configuration already imported into MongoDB.
    let vehicles = db.collection::<Document>("vehicles");

    let vehicle = match vehicles.find_one(doc! { "vehicle_id": vehicle_id }).await {
        Ok(Some(vehicle)) => vehicle,
        _ => {
            result.details = "Vehicle configuration not found".to_string();
            return (false, result);
        }
    };

    // Adapt these field names if vehicles.csv uses a different schema.
    let vehicle_type = crate::vehicle_settings::configured_class(&vehicle).map(Ok).unwrap_or_else(|| vehicle
        .get_str("vehicle_type")
        .or_else(|_| vehicle.get_str("type")));

    let vehicle_type = match vehicle_type {
        Ok(t) if !t.trim().is_empty() => t,
        _ => {
            result.details = "Vehicle type missing".to_string();
            return (false, result);
        }
    };

    let revision = vehicle.get_str("toll_config_revision").ok();
    let cache_filter = doc! {"vehicle_id": vehicle_id, "date": day, "gps_hash": &hash,
        "vehicle_type": vehicle_type, "toll_config_revision": revision};
    match responses.find_one(cache_filter).await {
        Ok(Some(_)) => {
            result.status = "cached".to_string();
            result.details = "Already calculated".to_string();
            return (false, result);
        }
        Ok(None) => {}
        Err(e) => {
            result.details = format!("Cache lookup failed: {e}");
            return (false, result);
        }
    }

    let vehicle_config = json!({
        "type": vehicle_type
    })
    .to_string();

    // Call the provided TollGuru GPS Tracks endpoint.
    let distance_km = calculate_gps_distance(csv_text);

    if distance_km < 1.0 {
        result.status = "insufficient_movement".to_string();

        result.details = format!(
            "GPS movement {:.3} km is below the minimum 1 km threshold",
            distance_km
        );

        return (false, result);
    }
    let response = client
        .post(api_url)
        .header("x-api-key", api_key)
        .header("Content-Type", "text/csv")
        .query(&[
            ("vehicle", vehicle_config.as_str()),
            ("mapProvider", "osrm"),
        ])
        .body(csv_text.to_string())
        .send()
        .await;

    let response = match response {
        Ok(r) => r,
        Err(_) => {
            result.details = "TollGuru request did not complete".into();
            return (true, result);
        }
    };

    let status = response.status();

    let body = match response.text().await {
        Ok(text) => text,
        Err(e) => {
            result.details = format!("Cannot read response: {e}");
            return (true, result);
        }
    };

    if !status.is_success() {
        result.details = format!(
            "TollGuru HTTP {}: {}",
            status,
            body.replace(api_key, "[redacted]")
                .chars()
                .take(250)
                .collect::<String>()
        );
        return (true, result);
    }

    // MongoDB has a 16 MB document limit.
    if body.len() > 12_000_000 {
        result.details = "Response too large for one MongoDB document".into();
        return (true, result);
    }

    let response_json: serde_json::Value = match serde_json::from_str(&body) {
        Ok(value) => value,
        Err(e) => {
            result.details = format!("Invalid response JSON: {e}");
            return (true, result);
        }
    };

    let document = doc! {
        "vehicle_id": vehicle_id,
        "date": day,
        "gps_hash": &hash,
        "vehicle_type": vehicle_type,
        "toll_config_revision": revision,
        "response": body,
        "created_at": mongodb::bson::DateTime::now()
    };

    match responses.insert_one(document).await {
        Ok(_) => {
            result.status = "completed".into();
            result.details = format!(
                "Saved TollGuru response with {} top-level fields",
                response_json.as_object().map_or(0, |o| o.len())
            );
        }
        Err(e) => {
            result.details = format!("MongoDB save failed: {e}");
        }
    }

    (true, result)
}

pub async fn calculate_tolls(
    State(db): State<Database>,
    Json(request): Json<CalculateRequest>,
) -> Result<Json<CalculateResponse>, (StatusCode, String)> {
    let api_url = std::env::var("TOLLGURU_API_URL").map_err(|_| {
        (
            StatusCode::INTERNAL_SERVER_ERROR,
            "TOLLGURU_API_URL not configured".to_string(),
        )
    })?;

    let api_key = std::env::var("TOLLGURU_API_KEY")
        .ok()
        .filter(|key| !key.trim().is_empty())
        .ok_or_else(|| {
            (
                StatusCode::INTERNAL_SERVER_ERROR,
                "TOLLGURU_API_KEY not configured".to_string(),
            )
        })?;

    let max_calls = request.max_calls.unwrap_or(1).min(1000);

    if max_calls == 0 {
        return Err((
            StatusCode::BAD_REQUEST,
            "max_calls must be greater than zero".into(),
        ));
    }

    // Validate requested date.
    if let Some(ref date) = request.date {
        api::day(date)?;
    }

    let all_vehicles = request.vehicles.trim().eq_ignore_ascii_case("all");

    let ids: HashSet<String> = request
        .vehicles
        .split(',')
        .map(|id| id.trim().to_string())
        .filter(|id| !id.is_empty())
        .collect();

    if !all_vehicles && ids.is_empty() {
        return Err((
            StatusCode::BAD_REQUEST,
            "Provide vehicle IDs or 'all'".into(),
        ));
    }

    let filter = if all_vehicles {
        doc! {}
    } else {
        doc! {
            "vehicle_id": {
                "$in": ids.iter().cloned().collect::<Vec<_>>()
            }
        }
    };

    // Streaming cursor: don't load the entire fleet into RAM.
    let gps = db.collection::<Document>("gps_points");

    let _processing = api::PROCESSING.try_lock().map_err(|_| {
        (
            StatusCode::CONFLICT,
            "An import, trip detection, or toll calculation is running".into(),
        )
    })?;
    let mut cursor = gps
        .aggregate([
            doc! {"$match": filter},
            doc! {"$set": {"_date": {"$ifNull": ["$timestamp_utc", {"$convert": {
                "input": "$timestamp", "to": "date", "onError": null, "onNull": null
            }}]}}},
            doc! {"$sort": {"vehicle_id": 1, "_date": 1, "_id": 1}},
        ])
        .allow_disk_use(true)
        .await
        .map_err(|e| (StatusCode::INTERNAL_SERVER_ERROR, e.to_string()))?;

    let client = reqwest::Client::builder()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(std::time::Duration::from_secs(120))
        .build()
        .map_err(|e| (StatusCode::INTERNAL_SERVER_ERROR, e.to_string()))?;

    let mut results = Vec::new();
    let mut api_calls = 0;

    let mut current_vehicle = String::new();
    let mut current_day = String::new();
    let mut csv_text = String::new();
    let mut point_count = 0;

    while let Some(point) = cursor
        .try_next()
        .await
        .map_err(|e| (StatusCode::INTERNAL_SERVER_ERROR, e.to_string()))?
    {
        let vehicle_id = match point.get_str("vehicle_id") {
            Ok(v) => v.to_string(),
            Err(_) => continue,
        };

        let timestamp = match point.get("timestamp").and_then(read_timestamp) {
            Some(t) => t,
            None => continue,
        };

        let day = timestamp.format("%Y-%m-%d").to_string();

        if let Some(ref selected_day) = request.date {
            if &day != selected_day {
                continue;
            }
        }

        let lat = read_number(point.get("latitude"));
        let lon = read_number(point.get("longitude"));

        let (lat, lon) = match (lat, lon) {
            (Some(a), Some(b))
                if a.is_finite()
                    && b.is_finite()
                    && (-90.0..=90.0).contains(&a)
                    && (-180.0..=180.0).contains(&b) =>
            {
                (a, b)
            }
            _ => continue,
        };

        // When vehicle/day changes, send the previous group.
        if !current_vehicle.is_empty() && (current_vehicle != vehicle_id || current_day != day) {
            if point_count >= 2 {
                let (called, result) = calculate_group(
                    &db,
                    &client,
                    &api_url,
                    &api_key,
                    &current_vehicle,
                    &current_day,
                    &csv_text,
                )
                .await;

                if called {
                    api_calls += 1;
                }
                results.push(result);
            }

            if api_calls >= max_calls {
                return Ok(Json(CalculateResponse { api_calls, results }));
            }

            csv_text.clear();
            point_count = 0;
        }

        if current_vehicle != vehicle_id || current_day != day {
            current_vehicle = vehicle_id;
            current_day = day;
            csv_text = "latitude,longitude,timestamp\n".to_string();
        }

        csv_text.push_str(&format!(
            "{},{},{}\n",
            lat,
            lon,
            timestamp.format("%Y-%m-%dT%H:%M:%SZ")
        ));

        point_count += 1;
    }

    // Process the final vehicle/day.
    if point_count >= 2 && api_calls < max_calls {
        let (called, result) = calculate_group(
            &db,
            &client,
            &api_url,
            &api_key,
            &current_vehicle,
            &current_day,
            &csv_text,
        )
        .await;

        if called {
            api_calls += 1;
        }
        results.push(result);
    }

    Ok(Json(CalculateResponse { api_calls, results }))
}
