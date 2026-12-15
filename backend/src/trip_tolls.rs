use axum::{extract::{Path, State}, http::StatusCode, Json};
use chrono::DateTime;
use futures::TryStreamExt;
use mongodb::{
    bson::{self, doc, Bson, Document},
    Database,
};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, BTreeSet},
    time::Duration,
};

use crate::api::{self, Error};

#[derive(Deserialize)]
pub struct ProcessRequest {
    pub(crate) vehicles: String,
    date: Option<String>,
    max_calls: Option<usize>,
}

#[derive(Debug)]
pub(crate) struct Failure {
    pub(crate) code: &'static str,
    pub(crate) message: String,
}

impl Failure {
    fn new(code: &'static str, message: impl Into<String>) -> Self {
        Self {
            code,
            message: message.into(),
        }
    }
}

pub fn coordinates(csv: &str) -> Result<Vec<[f64; 2]>, &'static str> {
    let mut reader = csv::Reader::from_reader(csv.as_bytes());
    if reader.headers().map_err(|_| "Invalid GPS CSV")?.iter().ne([
        "latitude",
        "longitude",
        "timestamp",
    ]) {
        return Err("Invalid GPS CSV header");
    }
    let mut coordinates = Vec::new();
    let mut previous = None;
    for row in reader.records() {
        let row = row.map_err(|_| "Invalid GPS CSV row")?;
        let lat: f64 = row[0].parse().map_err(|_| "Invalid latitude")?;
        let lon: f64 = row[1].parse().map_err(|_| "Invalid longitude")?;
        if !(-90.0..=90.0).contains(&lat) || !(-180.0..=180.0).contains(&lon) {
            return Err("GPS coordinates are out of range");
        }
        let time = DateTime::parse_from_rfc3339(&row[2]).map_err(|_| "Invalid GPS timestamp")?;
        if time.offset().local_minus_utc() != 0 || previous.is_some_and(|before| time < before) {
            return Err("GPS timestamps must be in chronological UTC order");
        }
        previous = Some(time);
        coordinates.push([lon, lat]);
    }
    if coordinates.len() < 2 {
        return Err("At least two GPS points are required");
    }
    Ok(coordinates)
}

pub(crate) fn value<'a>(object: &'a Value, keys: &[&str]) -> &'a Value {
    keys.iter()
        .map(|key| &object[*key])
        .find(|value| !value.is_null())
        .unwrap_or(&Value::Null)
}

pub(crate) fn time(value: &Value) -> Option<bson::DateTime> {
    let millis = if let Some(text) = value.as_str() {
        DateTime::parse_from_rfc3339(text).ok()?.timestamp_millis()
    } else {
        let timestamp = value.as_i64()?;
        if timestamp.abs_diff(0) < 100_000_000_000 {
            timestamp.checked_mul(1000)?
        } else {
            timestamp
        }
    };
    DateTime::from_timestamp_millis(millis)?;
    Some(bson::DateTime::from_millis(millis))
}

pub(crate) fn point(object: &Value) -> Option<[f64; 2]> {
    let coords = &object["point"]["geometry"]["coordinates"];
    let lon = value(object, &["lng", "lon", "longitude"])
        .as_f64()
        .or_else(|| coords[0].as_f64())?;
    let lat = value(object, &["lat", "latitude"])
        .as_f64()
        .or_else(|| coords[1].as_f64())?;
    ((-180.0..=180.0).contains(&lon) && (-90.0..=90.0).contains(&lat)).then_some([lon, lat])
}

pub(crate) fn event_time(object: &Value) -> Option<bson::DateTime> {
    time(value(
        object,
        &["timestamp_formatted", "timestamp", "time", "arrivalTime"],
    ))
    .or_else(|| time(&object["arrival"]["time"]))
}

fn price(value: &Value) -> Option<f64> {
    let amount = match value {
        Value::Number(number) => number.as_f64(),
        Value::String(text) => text.trim().parse::<f64>().ok(),
        Value::Object(object) => ["value", "amount"]
            .into_iter()
            .find_map(|key| object.get(key).and_then(price)),
        _ => None,
    }?;
    (amount.is_finite() && amount >= 0.0).then_some(amount)
}

const PRICE_FIELDS: [&str; 8] = [
        "tagCost",
        "tagPriCost",
        "cashCost",
        "licensePlateCost",
        "prepaidCardCost",
        "cost",
        "tagSecCost",
        "creditCardCost",
    ];

fn charge(event: &Value) -> Option<(f64, &'static str)> {
    PRICE_FIELDS
    .into_iter()
    .find_map(|key| price(&event[key]).map(|amount| (amount, key)))
}

pub(crate) struct Normalized {
    pub(crate) events: Vec<Document>,
    pub(crate) totals: Document,
}

pub(crate) fn normalize(body: &Value, trip: &Document, hash: &str) -> Result<Normalized, Failure> {
    let invalid = |message| Failure::new("INVALID_UPSTREAM_RESPONSE", message);
    if body.get("status").is_some_and(|status| {
        !status
            .as_str()
            .is_some_and(|s| s.eq_ignore_ascii_case("ok"))
    }) {
        return Err(invalid("TollGuru returned an unsuccessful result"));
    }
    let route = &body["route"];
    if !route.is_object() {
        return Err(invalid("TollGuru response is missing the matched route"));
    }
    let events = match &route["tolls"] {
        Value::Array(tolls) => tolls.as_slice(),
        Value::Null if route["hasTolls"] == false => &[],
        _ => return Err(invalid("TollGuru did not report an explicit toll list")),
    };
    if (events.is_empty() && route["hasTolls"] == true)
        || (!events.is_empty() && route["hasTolls"] == false)
    {
        return Err(invalid("TollGuru returned inconsistent toll information"));
    }
    let route_currency = value(&body["summary"], &["currency"])
        .as_str()
        .or_else(|| route["currency"].as_str())
        .filter(|currency| !currency.is_empty());
    let trip_id = trip
        .get_str("trip_id")
        .map_err(|_| invalid("Stored trip ID is missing"))?;
    let mut totals = BTreeMap::<String, (f64, i64)>::new();
    let mut records = Vec::new();
    for (index, event) in events.iter().enumerate() {
        let (charge, basis) = charge(event).ok_or_else(|| {
            Failure::new(
                "INVALID_UPSTREAM_RESPONSE",
                format!("Toll event {} has no usable charge", index + 1),
            )
        })?;
        let currency = event["currency"]
            .as_str()
            .filter(|currency| !currency.is_empty())
            .or_else(|| event[basis]["currency"].as_str().filter(|s| !s.is_empty()))
            .or(route_currency)
            .ok_or_else(|| invalid("A toll event has no currency"))?
            .to_uppercase();
        let payment_rates: Document = PRICE_FIELDS.into_iter().filter(|key| *key != "cost").filter_map(|key| {
            let amount = &event[key];
            let same_currency = amount["currency"].as_str().is_none_or(|code| code.eq_ignore_ascii_case(&currency));
            price(amount).filter(|_| same_currency).map(|amount| (key.to_owned(), Bson::Double(amount)))
        }).collect();
        let entry = value(event, &["entry", "start"]);
        let exit = value(event, &["exit", "end"]);
        let entry_name = entry["name"]
            .as_str()
            .or_else(|| event["entryName"].as_str());
        let exit_name = exit["name"].as_str().or_else(|| event["exitName"].as_str());
        let provider_type = value(event, &["type", "tollType", "collectionType"]).as_str();
        let toll_type = match provider_type.map(str::to_ascii_lowercase).as_deref() {
            Some(kind) if kind.contains("ticket") || kind.contains("closed") => "ticket",
            Some("barrier" | "open" | "plaza") => "barrier",
            _ if entry.is_object() || exit.is_object() => "ticket",
            _ => "unknown",
        };
        let entry_time =
            event_time(entry).or_else(|| time(value(event, &["entryTime", "entryTimestamp"])));
        let exit_time =
            event_time(exit).or_else(|| time(value(event, &["exitTime", "exitTimestamp"])));
        let timestamp = event_time(event).or(exit_time).or(entry_time);
        let position = point(event)
            .or_else(|| point(exit))
            .or_else(|| point(entry));
        let date = timestamp
            .as_ref()
            .and_then(|time| api::timestamp(&Bson::DateTime(*time)))
            .map(|instant| instant.date_naive().to_string())
            .or_else(|| trip.get_str("date").ok().map(str::to_owned));
        let total = totals.entry(currency.clone()).or_default();
        total.0 += charge;
        total.1 += 1;
        records.push(doc! {
            "toll_id": api::fingerprint(&[trip_id, hash, &index.to_string()]),
            "trip_id": trip_id, "request_hash": hash, "event_number": index as i64 + 1,
            "vehicle_id": trip.get_str("vehicle_id").unwrap_or_default(),
            "toll_name": event["name"].as_str().or(exit_name).or(entry_name),
            "road": event["road"].as_str().or_else(|| exit["road"].as_str()).or_else(|| entry["road"].as_str()),
            "toll_type": toll_type, "provider_type": provider_type,
            "provider_id": bson::to_bson(&event["id"]).map_err(|_| invalid("Invalid upstream toll ID"))?,
            "charge": charge, "charge_basis": basis, "currency": currency, "timestamp": timestamp, "date": date,
            "payment_rates": payment_rates,
            "entry_name": entry_name, "exit_name": exit_name, "entry_time": entry_time, "exit_time": exit_time,
            "entry_coordinates": point(entry).map(|p| p.to_vec()),
            "exit_coordinates": point(exit).map(|p| p.to_vec()),
            "coordinates": position.map(|p| p.to_vec()),
        });
    }
    if totals.is_empty() {
        if let Some(currency) = route_currency {
            totals.insert(currency.to_uppercase(), (0.0, 0));
        }
    }
    let breakdown: Vec<_> = totals
        .iter()
        .map(|(currency, (cost, count))| {
            doc! {"currency": currency, "cost": cost, "toll_count": count}
        })
        .collect();
    let currency = (totals.len() == 1)
        .then(|| totals.keys().next().map(String::as_str))
        .flatten();
    let cost = match totals.len() {
        0 if records.is_empty() => Some(0.0),
        1 => totals.values().next().map(|total| total.0),
        _ => None,
    };
    let price_range = currency.and_then(|currency| {
        let first = records.first()?.get_document("payment_rates").ok()?;
        let totals: Vec<f64> = first.keys().filter_map(|method| {
            records.iter().map(|event| event.get_document("payment_rates").ok()?.get_f64(method).ok()).sum::<Option<f64>>()
        }).collect();
        (totals.len() >= 2).then(|| doc! {"currency": currency,
            "min": totals.iter().copied().reduce(f64::min), "max": totals.iter().copied().reduce(f64::max)})
    });
    let mut stored_route = doc! {"polyline": route["polyline"].as_str().or_else(|| route["geometry"].as_str())};
    if route["geometry"]["type"] == "LineString" {
        if let Ok(geometry) = bson::to_bson(&route["geometry"]) {
            stored_route.insert("geometry", geometry);
        }
    }
    Ok(Normalized {
        events: records,
        totals: doc! {
            "toll_cost": cost, "currency": currency, "cost_by_currency": breakdown,
            "toll_count": events.len() as i64,
            "route": stored_route,
            "toll_price_range": price_range,
        },
    })
}

pub(crate) fn stored_payment_details(trip: &Document, hash: &str, body: &str, events: &mut [Document]) -> Option<Bson> {
    let normalized = normalize(&serde_json::from_str(body).ok()?, trip, hash).ok()?;
    for event in events {
        if let Some(rates) = normalized.events.iter().find(|candidate| candidate.get("toll_id") == event.get("toll_id"))
            .and_then(|candidate| candidate.get("payment_rates")) {
            event.insert("payment_rates", rates.clone());
        }
    }
    normalized.totals.get("toll_price_range").cloned()
}

fn log_upstream(
    id: &str,
    url: &str,
    csv: &str,
    vehicle: &str,
    status: Option<u16>,
    body: &str,
    failure: &Failure,
) {
    let key = std::env::var("TOLLGURU_API_KEY").unwrap_or_default();
    let redact = |value: &str| {
        if key.is_empty() {
            value.to_owned()
        } else {
            value.replace(&key, "[redacted]")
        }
    };
    let endpoint = reqwest::Url::parse(url).ok().map(|mut url| {
        let _ = url.set_username("");
        let _ = url.set_password(None);
        url.set_query(None);
        url.set_fragment(None);
        redact(url.as_str())
    });
    api::log(
        "tollguru_failure",
        json!({
            "summary": {"trip_id": id, "code": failure.code, "message": failure.message, "http_status": status},
            "request": {"method": "POST", "url": endpoint, "content_type": "text/csv",
                "query": {"mapProvider": "osrm", "vehicle": {"type": vehicle}, "isAsync": "false"},
                "body": redact(csv)},
            "response": {"status": status, "body": redact(body)}
        }),
    );
}

pub(crate) async fn request(
    client: &reqwest::Client,
    url: &str,
    csv: &str,
    vehicle: &str,
    remaining: &mut usize,
    id: &str,
) -> Result<(String, u16), Failure> {
    if *remaining == 0 {
        return Err(Failure::new(
            "CALL_BUDGET_EXHAUSTED",
            "TollGuru call budget exhausted",
        ));
    }
    let key = std::env::var("TOLLGURU_API_KEY")
        .ok()
        .filter(|key| !key.trim().is_empty())
        .ok_or_else(|| Failure::new("CONFIGURATION_ERROR", "TOLLGURU_API_KEY is missing"))?;
    let vehicle_type = vehicle;
    let vehicle = json!({"type": vehicle}).to_string();
    for attempt in 0..3 {
        *remaining -= 1;
        let response = client
            .post(url)
            .header("x-api-key", &key)
            .header("Content-Type", "text/csv")
            .query(&[
                ("mapProvider", "osrm"),
                ("vehicle", vehicle.as_str()),
                ("isAsync", "false"),
            ])
            .body(csv.to_owned())
            .send()
            .await;
        let network_error = response.is_err();
        let (failure, delay, retryable) = match response {
            Ok(mut response) => {
                let status = response.status().as_u16();
                let mut body = Vec::new();
                loop {
                    let fail = match response.chunk().await {
                        Ok(None) => break,
                        Ok(Some(chunk)) if body.len() + chunk.len() <= 12_000_000 => {
                            body.extend_from_slice(&chunk);
                            continue;
                        }
                        Ok(Some(chunk)) => {
                            body.extend_from_slice(&chunk[..12_000_000 - body.len()]);
                            Failure::new(
                                "RESPONSE_TOO_LARGE",
                                "TollGuru response exceeded the storage limit (logged prefix)",
                            )
                        }
                        Err(_) => Failure::new(
                            "UPSTREAM_READ_ERROR",
                            "Reading the TollGuru response failed (logged prefix)",
                        ),
                    };
                    log_upstream(
                        id,
                        url,
                        csv,
                        vehicle_type,
                        Some(status),
                        &String::from_utf8_lossy(&body),
                        &fail,
                    );
                    return Err(fail);
                }
                if response.status().is_success() {
                    return match String::from_utf8(body) {
                        Ok(body) => Ok((body, status)),
                        Err(error) => {
                            let fail = Failure::new(
                                "INVALID_UPSTREAM_RESPONSE",
                                "TollGuru response is not UTF-8",
                            );
                            log_upstream(
                                id,
                                url,
                                csv,
                                vehicle_type,
                                Some(status),
                                &String::from_utf8_lossy(error.as_bytes()),
                                &fail,
                            );
                            Err(fail)
                        }
                    };
                }
                let retry_after = response
                    .headers()
                    .get("Retry-After")
                    .and_then(|header| header.to_str().ok())
                    .and_then(|header| {
                        header.parse::<u64>().ok().or_else(|| {
                            DateTime::parse_from_rfc2822(header).ok().map(|time| {
                                (time.to_utc() - chrono::Utc::now()).num_seconds().max(0) as u64
                            })
                        })
                    });
                let code = match status {
                    400 | 422 => "UPSTREAM_INPUT_ERROR",
                    429 => "RATE_LIMIT",
                    _ => "UPSTREAM_HTTP_ERROR",
                };
                let failure = Failure::new(code, format!("TollGuru returned HTTP {status}"));
                log_upstream(
                    id,
                    url,
                    csv,
                    vehicle_type,
                    Some(status),
                    &String::from_utf8_lossy(&body),
                    &failure,
                );
                (
                    failure,
                    retry_after.unwrap_or(1 << attempt),
                    matches!(status, 429 | 500 | 502 | 503 | 504),
                )
            }
            Err(error) => (
                Failure::new(
                    if error.is_timeout() {
                        "UPSTREAM_TIMEOUT"
                    } else {
                        "UPSTREAM_NETWORK_ERROR"
                    },
                    "TollGuru request did not complete",
                ),
                1 << attempt,
                error.is_timeout() || error.is_connect(),
            ),
        };
        if network_error {
            log_upstream(id, url, csv, vehicle_type, None, "", &failure);
        }
        if !retryable || attempt == 2 || *remaining == 0 || delay > 10 {
            return Err(failure);
        }
        tokio::time::sleep(Duration::from_secs(delay)).await;
    }
    unreachable!("Request loop always returns")
}

async fn process_trip(
    db: &Database,
    client: &reqwest::Client,
    url: &str,
    trip: &Document,
    remaining: &mut usize,
) -> Result<(bool, usize), Failure> {
    let invalid = |message| Failure::new("INVALID_TRIP", message);
    let database_error = |error| {
        api::internal(error);
        Failure::new(
            "DATABASE_ERROR",
            "Could not persist or read TollGuru processing data",
        )
    };
    let trips = db.collection::<Document>("trips");
    let responses = db.collection::<Document>("api_responses");
    let tolls = db.collection::<Document>("tolls");
    let id = trip
        .get_str("trip_id")
        .map_err(|_| invalid("Trip has no ID"))?;
    let csv = trip
        .get_str("gps_csv")
        .map_err(|_| invalid("Trip has no GPS CSV"))?;
    let vehicle_id = trip
        .get_str("vehicle_id")
        .map_err(|_| invalid("Trip has no vehicle ID"))?;
    coordinates(csv).map_err(invalid)?;
    let config = db
        .collection::<Document>("vehicles")
        .find_one(doc! {"vehicle_id": vehicle_id})
        .await
        .map_err(database_error)?
        .ok_or_else(|| invalid("Vehicle configuration is missing"))?;
    let vehicle = crate::vehicle_settings::configured_class(&config)
        .or_else(|| trip.get_str("tollguru_type").ok()).ok_or_else(|| invalid("Trip has no TollGuru vehicle type"))?;
    let revision = config.get_str("toll_config_revision").ok();
    let mut inputs = vec![csv, vehicle, url, "osrm", "isAsync=false"];
    if let Some(revision) = revision {
        inputs.push(revision);
    }
    let hash = api::fingerprint(&inputs);
    let key = doc! {"trip_id": id, "request_hash": &hash};
    let cached = responses
        .find_one(key.clone())
        .await
        .map_err(database_error)?;
    let (body, http_status) = match cached
        .as_ref()
        .and_then(|response| response.get_str("response").ok())
    {
        Some(body) => (body.to_owned(), 200),
        None => request(client, url, csv, vehicle, remaining, id).await?,
    };
    let normalized = serde_json::from_str(&body)
        .map_err(|_| {
            Failure::new(
                "INVALID_UPSTREAM_RESPONSE",
                "TollGuru returned malformed JSON",
            )
        })
        .and_then(|parsed| normalize(&parsed, trip, &hash))
        .inspect_err(|failure| {
            log_upstream(id, url, csv, vehicle, Some(http_status), &body, failure)
        })?;
    let Normalized { events, mut totals } = normalized;
    if cached.is_none() {
        responses
            .update_one(
                key,
                doc! {"$setOnInsert": {
                    "response": body, "vehicle_id": vehicle_id, "date": trip.get_str("date").ok(),
                    "vehicle_type": vehicle, "created_at": bson::DateTime::now()
                }},
            )
            .upsert(true)
            .await
            .map_err(database_error)?;
    }
    let count = events.len();
    if trip.get_str("status").ok() == Some("completed")
        && trip.get_str("request_hash").ok() == Some(&hash)
    {
        return Ok((true, count));
    }
    if let Ok(previous) = trip.get_str("request_hash") {
        let snapshot: Document = ["vehicle_id", "trip_id", "date", "request_hash", "toll_count", "toll_cost", "currency", "cost_by_currency",
            "toll_price_range", "priced_vehicle_type", "tollguru_type", "toll_config_revision", "updated_at"].into_iter()
            .filter_map(|field| trip.get(field).map(|value| (field.to_owned(), value.clone()))).collect();
        db.collection::<Document>("trip_toll_history").update_one(
            doc! {"_id": api::fingerprint(&[id, previous])}, doc! {"$setOnInsert": snapshot},
        ).upsert(true).await.map_err(database_error)?;
    }
    for event in events {
        tolls
            .update_one(
                doc! {"toll_id": event.get_str("toll_id").expect("normalized toll ID")},
                doc! {"$setOnInsert": event},
            )
            .upsert(true)
            .await
            .map_err(database_error)?;
    }
    totals.extend(
        doc! {"status": "completed", "request_hash": &hash, "updated_at": bson::DateTime::now(),
            "priced_vehicle_type": vehicle, "toll_config_revision": revision},
    );
    let result = trips
        .update_one(
            doc! {"trip_id": id, "source_hash": trip.get("source_hash").cloned(),
            "status": {"$ne": "superseded"}},
            doc! {"$set": totals, "$unset": {"error": ""}},
        )
        .await
        .map_err(database_error)?;
    if result.matched_count != 1 {
        return Err(Failure::new(
            "TRIP_CHANGED",
            "Trip changed during toll processing",
        ));
    }
    Ok((cached.is_some(), count))
}

pub async fn recalculate(State(db): State<Database>, Path(id): Path<String>) -> Result<Json<Value>, Error> {
    let _processing = api::PROCESSING.try_lock().map_err(|_| (StatusCode::CONFLICT, "Trip or toll processing is already running".into()))?;
    let trip = db.collection::<Document>("trips").find_one(doc! {"trip_id": &id, "status": {"$ne": "superseded"}})
        .await.map_err(api::internal)?.ok_or_else(|| api::not_found("Trip does not exist"))?;
    if trip.get_bool("ticket_split_generated") == Ok(true) {
        return Err((StatusCode::CONFLICT, "This trip is managed by ticket-aware pricing".into()));
    }
    let (client, url) = client()?;
    let mut remaining = 3;
    let (cached, count) = process_trip(&db, &client, &url, &trip, &mut remaining).await
        .map_err(|error| (StatusCode::BAD_GATEWAY, error.message))?;
    Ok(Json(json!({"trip_id": id, "status": "completed", "cached": cached, "toll_count": count, "api_calls": 3 - remaining})))
}

pub async fn process(
    State(db): State<Database>,
    Json(input): Json<ProcessRequest>,
) -> Result<Json<Value>, Error> {
    let filter = trip_filter(&input)?;
    let max = input.max_calls.unwrap_or(10);
    if !(1..=100).contains(&max) {
        return Err(api::bad("max_calls must be between 1 and 100"));
    }
    process_request(db, filter, max).await
}

pub(crate) fn trip_filter(input: &ProcessRequest) -> Result<Document, Error> {
    let ids: BTreeSet<_> = input
        .vehicles
        .split(',')
        .map(str::trim)
        .filter(|id| !id.is_empty())
        .collect();
    if ids.is_empty() || ids.len() > 50 {
        return Err(api::bad(
            "Provide 1 to 50 comma-separated vehicle IDs or all",
        ));
    }
    let mut filter = doc! {"status": {"$ne": "superseded"}, "ticket_split_generated": {"$ne": true}};
    if !input.vehicles.trim().eq_ignore_ascii_case("all") {
        filter.insert(
            "vehicle_id",
            doc! {"$in": ids.into_iter().collect::<Vec<_>>()},
        );
    }
    if let Some(day) = input.date.as_deref().map(api::day).transpose()? {
        filter.insert(
            "$or",
            vec![
                doc! {"date": day.to_string()},
                doc! {"date": {"$exists": false}, "start": {"$regex": format!("^{day}T")}},
            ],
        );
    }
    Ok(filter)
}

pub(crate) fn client() -> Result<(reqwest::Client, String), Error> {
    let url = std::env::var("TOLLGURU_API_URL").map_err(api::internal)?;
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(65))
        .redirect(reqwest::redirect::Policy::none())
        .build()
        .map_err(api::internal)?;
    Ok((client, url))
}

async fn persist_failure(db: &Database, trip: &Document, id: &str, error: &Failure) -> bool {
    if trip.get_str("status").ok() == Some("completed") {
        return false;
    }
    let trips = db.collection::<Document>("trips");
    let details = doc! {"code": error.code, "message": &error.message};
    trips.update_one(doc! {"trip_id": id, "source_hash": trip.get("source_hash").cloned(),
                    "status": {"$ne": "superseded"}}, doc! {
                        "$set": {"status": "failed", "error": details, "toll_count": null, "toll_cost": null,
                            "currency": null, "updated_at": bson::DateTime::now()},
                        "$unset": {"request_hash": "", "route": "", "cost_by_currency": ""}
                    }).await.map(|result| result.matched_count == 1).unwrap_or(false)
}

pub(crate) async fn job_trip(
    db: &Database,
    client: &reqwest::Client,
    url: &str,
    trip: &Document,
) -> Document {
    let id = trip.get_str("trip_id").unwrap_or_default();
    let mut remaining = 3;
    let mut row = match process_trip(db, client, url, trip, &mut remaining).await {
        Ok((cached, count)) => {
            let mut row =
                doc! {"status": "completed", "cached": cached, "toll_count": count as i64};
            if let Ok(Some(saved)) = db
                .collection::<Document>("trips")
                .find_one(doc! {"trip_id": id})
                .await
            {
                for field in ["toll_cost", "currency", "cost_by_currency"] {
                    if let Some(value) = saved.get(field) {
                        row.insert(field, value.clone());
                    }
                }
            }
            row
        }
        Err(error) => {
            let persisted = if matches!(
                error.code,
                "CONFIGURATION_ERROR" | "DATABASE_ERROR" | "RATE_LIMIT"
            ) {
                false
            } else {
                persist_failure(db, trip, id, &error).await
            };
            api::log(
                "toll_trip_failed",
                json!({"trip_id": id, "code": error.code, "reason": error.message}),
            );
            doc! {"status": "failed", "code": error.code, "reason": error.message, "failure_persisted": persisted}
        }
    };
    row.extend(doc! {"trip_id": id, "vehicle_id": trip.get_str("vehicle_id").ok(), "api_calls": (3 - remaining) as i64});
    row
}

async fn process_request(db: Database, filter: Document, max: usize) -> Result<Json<Value>, Error> {
    let _processing = api::PROCESSING.try_lock().map_err(|_| {
        (
            StatusCode::CONFLICT,
            "Trip or toll processing is already running".into(),
        )
    })?;
    let (client, url) = client()?;
    let trips = db.collection::<Document>("trips");
    let mut cursor = trips
        .find(filter)
        .sort(doc! {"start_time": 1, "trip_id": 1})
        .await
        .map_err(api::internal)?;
    let mut remaining = max;
    let mut results = Vec::new();
    while let Some(trip) = cursor.try_next().await.map_err(api::internal)? {
        let id = trip.get_str("trip_id").map_err(api::internal)?;
        match process_trip(&db, &client, &url, &trip, &mut remaining).await {
            Ok((cached, count)) => results.push(json!({"trip_id": id, "status": "completed", "cached": cached, "toll_count": count})),
            Err(error) if error.code == "CALL_BUDGET_EXHAUSTED" => {
                results.push(json!({"trip_id": id, "status": "deferred", "error": {"code": error.code, "message": error.message}}));
            }
            Err(error) => {
                let persisted = persist_failure(&db, &trip, id, &error).await;
                results.push(json!({"trip_id": id, "status": "failed", "failure_persisted": persisted,
                    "error": {"code": error.code, "message": error.message}}));
                if matches!(error.code, "RATE_LIMIT" | "CONFIGURATION_ERROR") {
                    break;
                }
            }
        }
    }
    Ok(Json(
        json!({"api_calls": max - remaining, "results": results}),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn validates_csv_order_and_coordinate_range() {
        let header = "latitude,longitude,timestamp\n";
        let first = "41.6,-87.7,2026-12-02T10:00:00Z\n";
        let second = "41.7,-87.8,2026-12-02T10:01:00Z\n";
        assert_eq!(
            coordinates(&format!("{header}{first}{second}")).unwrap(),
            [[-87.7, 41.6], [-87.8, 41.7]]
        );
        assert!(coordinates(&format!("{header}{second}{first}")).is_err());
        assert!(coordinates(&format!("{header}{first}95.7,1,2026-12-02T10:01:00Z\n")).is_err());
    }

    #[test]
    fn missing_tolls_and_unpriced_events_fail_explicitly() {
        let trip = doc! {"trip_id": "one", "vehicle_id": "19"};
        assert!(normalize(&json!({"route":{}}), &trip, "hash").is_err());
        let error = normalize(
            &json!({"summary":{"currency":"USD"},"route":{
                "costs":{"tag":5.0},
                "tolls":[{"tagCost":5.0},{"type":"barrier","tagCost":false,"cashCost":{"amount":-1}}]
            }}),
            &trip,
            "hash",
        )
        .err()
        .unwrap();
        assert_eq!(error.code, "INVALID_UPSTREAM_RESPONSE");
        assert_eq!(error.message, "Toll event 2 has no usable charge");
        let result = normalize(&json!({"route":{"hasTolls":false}}), &trip, "hash").unwrap();
        assert!(result.events.is_empty());
        assert_eq!(result.totals.get_f64("toll_cost").unwrap(), 0.0);
    }

    #[test]
    fn accepts_wrapped_amounts_and_additional_payment_rates() {
        let trip = doc! {"trip_id": "one", "vehicle_id": "19"};
        let result = normalize(
            &json!({"route":{"currency":"USD","tolls":[
                {"tagCost":{"value":null,"amount":" 2.50 ","currency":"USD"},"cashCost":10},
                {"tagCost":false,"tagSecCost":1.5},
                {"creditCardCost":{"value":3.0}},
                {"cashCost":{"value":0},"licensePlateCost":4.0}
            ]}}),
            &trip,
            "hash",
        )
        .unwrap();
        assert_eq!(result.totals.get_f64("toll_cost").unwrap(), 7.0);
        for (event, (amount, basis)) in result.events.iter().zip([
            (2.5, "tagCost"),
            (1.5, "tagSecCost"),
            (3.0, "creditCardCost"),
            (0.0, "cashCost"),
        ]) {
            assert_eq!(event.get_f64("charge").unwrap(), amount);
            assert_eq!(event.get_str("charge_basis").unwrap(), basis);
        }
        assert_eq!(result.events.len(), 4);
    }

    #[test]
    fn mixed_currency_preserves_each_event_and_repeated_ticket() {
        let trip = doc! {"trip_id":"one", "vehicle_id":"19"};
        let ticket = json!({"type":"ticketSystem2","currency":"EUR","cashCost":5.5,
            "start":{"name":"Entry"}, "end":{"name":"Exit","arrival":{"time":"2026-12-02T10:00:00Z"}}});
        let normalized = normalize(
            &json!({"summary":{"currency":"USD"},"route":{"tolls":[
                {"type":"barrier","tagCost":1.5}, ticket, ticket
            ]}}),
            &trip,
            "hash",
        )
        .unwrap();
        assert_eq!(normalized.totals.get("toll_cost"), Some(&Bson::Null));
        assert_eq!(normalized.totals.get_i64("toll_count").unwrap(), 3);
        assert_eq!(
            normalized
                .totals
                .get_array("cost_by_currency")
                .unwrap()
                .len(),
            2
        );
        assert_ne!(
            normalized.events[1]["toll_id"],
            normalized.events[2]["toll_id"]
        );
        assert_eq!(normalized.events[1]["entry_time"], Bson::Null);
        assert_eq!(
            normalized.events[1]["entry_name"],
            Bson::String("Entry".into())
        );
    }
}
