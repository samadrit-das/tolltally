use axum::{extract::{Path, Query, State}, http::StatusCode, Json};
use chrono::DateTime;
use futures::StreamExt;
use mongodb::{
    bson::{self, doc, Bson, Document},
    Database,
};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, BTreeSet},
    sync::Mutex,
    time::Duration,
};

use crate::api::{self, Error};

#[derive(Deserialize)]
pub struct ProcessRequest {
    pub(crate) vehicles: String,
    date: Option<String>,
    pub(crate) from: Option<String>,
    pub(crate) to: Option<String>,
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

pub(crate) struct CallBudget {
    state: Mutex<BudgetState>,
}

pub(crate) fn worker_count() -> usize {
    std::env::var("TOLLTALLY_TOLL_WORKERS")
        .ok()
        .and_then(|value| value.parse::<usize>().ok())
        .unwrap_or(5)
        .clamp(1, 16)
}

struct BudgetState {
    remaining: usize,
    stopped: bool,
}

impl BudgetState {
    fn check(&self) -> Result<(), Failure> {
        if self.stopped {
            return Err(Failure::new("BATCH_STOPPED", "A provider error stopped new calls"));
        }
        if self.remaining == 0 {
            return Err(Failure::new("CALL_BUDGET_EXHAUSTED", "TollGuru call budget exhausted"));
        }
        Ok(())
    }
}

impl CallBudget {
    pub(crate) fn new(max: usize) -> Self {
        Self { state: Mutex::new(BudgetState { remaining: max, stopped: false }) }
    }

    pub(crate) fn take(&self) -> Result<(), Failure> {
        let mut state = self.state.lock().expect("call budget lock");
        state.check()?;
        state.remaining -= 1;
        Ok(())
    }

    pub(crate) fn remaining(&self) -> usize {
        self.state.lock().expect("call budget lock").remaining
    }

    pub(crate) fn stop(&self) {
        self.state.lock().expect("call budget lock").stopped = true;
    }

    pub(crate) fn is_stopped(&self) -> bool {
        self.state.lock().expect("call budget lock").stopped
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

// Prefer a whole-route transponder price, then another whole-route payment
// method. Event fallback uses the same method for every event in a currency.
const METHODS: [(&str, &[&str]); 7] = [
    ("tag", &["tagCost", "tagPriCost"]),
    ("cash", &["cashCost"]),
    ("licensePlate", &["licensePlateCost"]),
    ("prepaidCard", &["prepaidCardCost"]),
    ("tagSecondary", &["tagSecCost"]),
    ("creditCard", &["creditCardCost"]),
    ("unspecified", &["cost"]),
];
const ADDITIONAL_PRICE_FIELDS: [&str; 7] = ["tagCostMin", "tagCostMax", "tagPriCostMin", "tagPriCostMax",
    "licensePlateSecondaryCost", "licensePlateCostMin", "licensePlateCostMax"];

fn event_rate(event: &Document, fields: &[&'static str]) -> Option<(f64, &'static str)> {
    let rates = event.get_document("payment_rates").ok()?;
    fields.iter().find_map(|&field| rates.get_f64(field).ok().map(|amount| (amount, field)))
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
        || (events.is_empty() && ["tag", "cash", "licensePlate", "minimumTollCost", "maximumTollCost"]
            .into_iter().any(|field| price(&route["costs"][field]).is_some_and(|cost| cost > 0.0)))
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
    let mut records = Vec::new();
    for (index, event) in events.iter().enumerate() {
        if !event.is_object() {
            return Err(invalid("Toll event is not an object"));
        }
        let currency = event["currency"]
            .as_str()
            .filter(|currency| !currency.is_empty())
            .or_else(|| PRICE_FIELDS.into_iter().find_map(|key| {
                price(&event[key])?;
                event[key]["currency"].as_str().filter(|code| !code.is_empty())
            }))
            .or(route_currency)
            .map(str::to_ascii_uppercase);
        let payment_rates: Document = PRICE_FIELDS.into_iter().filter_map(|key| {
            let amount = &event[key];
            let same_currency = amount["currency"].as_str().is_none_or(|code| {
                currency.as_deref().is_some_and(|currency| code.eq_ignore_ascii_case(currency))
            });
            price(amount).filter(|_| same_currency).map(|amount| (key.to_owned(), Bson::Double(amount)))
        }).collect();
        let available_rates: Document = PRICE_FIELDS.into_iter().chain(ADDITIONAL_PRICE_FIELDS).filter_map(|key| {
            let amount = price(&event[key])?;
            let rate_currency = event[key]["currency"].as_str().or(currency.as_deref());
            Some((key.to_owned(), Bson::Document(doc! {"amount": amount, "currency": rate_currency})))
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
        records.push(doc! {
            "toll_id": api::fingerprint(&[trip_id, hash, &index.to_string()]),
            "trip_id": trip_id, "request_hash": hash, "event_number": index as i64 + 1,
            "vehicle_id": trip.get_str("vehicle_id").unwrap_or_default(),
            "toll_name": event["name"].as_str().or(exit_name).or(entry_name),
            "road": event["road"].as_str().or_else(|| exit["road"].as_str()).or_else(|| entry["road"].as_str()),
            "toll_type": toll_type, "provider_type": provider_type,
            "provider_id": bson::to_bson(&event["id"]).map_err(|_| invalid("Invalid upstream toll ID"))?,
            "charge": Bson::Null, "charge_basis": Bson::Null, "pricing_status": "unknown",
            "currency": currency, "timestamp": timestamp, "date": date,
            "payment_rates": payment_rates, "available_payment_rates": available_rates,
            "is_express_toll": event["isExpressToll"].as_bool(),
            "entry_name": entry_name, "exit_name": exit_name, "entry_time": entry_time, "exit_time": exit_time,
            "entry_coordinates": point(entry).map(|p| p.to_vec()),
            "exit_coordinates": point(exit).map(|p| p.to_vec()),
            "coordinates": position.map(|p| p.to_vec()),
        });
    }
    let mut groups = BTreeMap::<String, Vec<usize>>::new();
    for (i, event) in records.iter().enumerate() {
        if let Ok(currency) = event.get_str("currency") {
            groups.entry(currency.to_owned()).or_default().push(i);
        }
    }
    if records.is_empty() {
        if let Some(currency) = route_currency {
            groups.insert(currency.to_ascii_uppercase(), Vec::new());
        }
    }
    let single_currency = (groups.len() == 1).then(|| groups.keys().next()).flatten();
    let route_cost = |field: &str| {
        let currency = single_currency?;
        let rate = &route["costs"][field];
        let reported = rate["currency"].as_str().or(route_currency);
        if reported.is_some_and(|reported| !reported.eq_ignore_ascii_case(currency)) {
            return None;
        }
        price(rate)
    };
    let mut breakdown = Vec::new();
    let mut complete = records.iter().all(|event| event.get_str("currency").is_ok());
    for (currency, indices) in &groups {
        let choices = METHODS.map(|(method, fields)| {
            let authoritative = route_cost(method);
            let event_total = indices.iter().map(|&index| event_rate(&records[index], fields).map(|rate| rate.0)).sum::<Option<f64>>();
            (method, fields, authoritative, event_total)
        });
        let chosen = choices.iter().find(|choice| choice.2.is_some())
            .or_else(|| choices.iter().find(|choice| choice.3.is_some()))
            .or_else(|| choices.iter().find(|choice| indices.iter().any(|&i| event_rate(&records[i], choice.1).is_some())));
        let amount = if let Some(&(method, fields, route_total, event_total)) = chosen {
            for &index in indices {
                let event = &mut records[index];
                if let Some((amount, basis)) = event_rate(event, fields) {
                    event.extend(doc! {"charge": amount, "charge_basis": basis, "pricing_status": "known"});
                }
            }
            let amount = route_total.or(event_total);
            if let Some(cost) = amount {
                breakdown.push(doc! {"currency": currency, "cost": cost, "toll_count": indices.len() as i64,
                    "pricing_method": method, "pricing_source": if route_total.is_some() { "route" } else { "events" }});
            }
            amount
        } else {
            None
        };
        complete &= amount.is_some();
    }
    let currency = single_currency.map(String::as_str);
    let cost = if records.is_empty() { Some(0.0) } else if complete && currency.is_some() {
        breakdown.first().and_then(|row| row.get_f64("cost").ok())
    } else { None };
    let zero = records.is_empty().then_some(0.0);
    let minimum = zero.or_else(|| route_cost("minimumTollCost"));
    let maximum = zero.or_else(|| route_cost("maximumTollCost"));
    let range = minimum.zip(maximum).filter(|(min, max)| min <= max)
        .and_then(|(min, max)| currency.map(|currency| doc! {"currency": currency, "min": min, "max": max}));
    let express_rates: Document = ["tagCostMin", "tagCost", "tagCostMax", "licensePlateCostMin", "licensePlateCost", "licensePlateCostMax"]
        .into_iter().filter_map(|field| price(&route["costs"]["expressLanes"][field]).map(|amount| (field.to_owned(), Bson::Double(amount)))).collect();
    let flat_express = route_cost("expressLaneToll").or_else(|| route_cost("expressTollCost"));
    let no_express = (route["hasExpressTolls"] == false || route["summary"]["hasExpressTolls"] == false
        || body["summary"]["hasExpressTolls"] == false).then_some(0.0);
    let nested_rate = |field| currency.and_then(|_| express_rates.get_f64(field).ok());
    let express = zero.or(flat_express).or_else(|| nested_rate("tagCost")).or(no_express);
    // A variable express price has its own bounds. A tag estimate alone
    // cannot supply an unknown express maximum.
    let express_minimum = flat_express.or_else(|| nested_rate("tagCostMin")).or(no_express)
        .or_else(|| express.filter(|&cost| cost == 0.0));
    let express_maximum = flat_express.or_else(|| nested_rate("tagCostMax")).or(no_express)
        .or_else(|| express.filter(|&cost| cost == 0.0 && express_rates.values().all(|rate| rate.as_f64() == Some(0.0))));
    let minimum_with_express = zero.or_else(|| route_cost("minimumTollCostWithExpress"))
        .or_else(|| minimum.zip(express_minimum).map(|(base, express)| base + express));
    let maximum_with_express = zero.or_else(|| route_cost("maximumTollCostWithExpress"))
        .or_else(|| maximum.zip(express_maximum).map(|(base, express)| base + express));
    let scenarios = [minimum, maximum, express, minimum_with_express, maximum_with_express];
    let priced = scenarios.iter().filter(|amount| amount.is_some()).count();
    let pricing_source = if zero.is_some() { "confirmed_toll_free" } else if priced > 0 { "provider_route" } else { "unavailable" };
    let route_rates: Document = ["tag", "cash", "licensePlate", "prepaidCard", "tagAndCash", "minimumTollCost", "maximumTollCost",
        "expressLaneToll", "expressTollCost"].into_iter().filter_map(|field| {
            let rate = &route["costs"][field];
            price(rate).map(|amount| (field.to_owned(), Bson::Document(doc! {"amount": amount,
                "currency": rate["currency"].as_str().or(route_currency).or(currency)})))
        }).collect();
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
            "toll_price_range": range, "pricing_complete": priced == scenarios.len(),
            "pricing_source": pricing_source,
            "pricing_status": if priced == scenarios.len() { "complete" } else if priced == 0 { "unavailable" } else { "partial" },
            "minimum_toll_cost": minimum, "maximum_toll_cost": maximum,
            "minimum_with_express": minimum_with_express, "maximum_with_express": maximum_with_express,
            "route_payment_rates": route_rates, "comparable_minimum_toll": minimum,
            "express_lane_toll": express, "express_lane_rates": express_rates,
            "comparable_minimum_with_express": minimum_with_express,
        },
    })
}

pub(crate) fn stored_payment_details(trip: &Document, hash: &str, body: &str, events: &mut [Document]) {
    let Ok(parsed) = serde_json::from_str(body) else { return };
    let Ok(normalized) = normalize(&parsed, trip, hash) else { return };
    for event in events {
        if let Some(rates) = normalized.events.iter().find(|candidate| candidate.get("toll_id") == event.get("toll_id"))
            .and_then(|candidate| candidate.get("payment_rates")) {
            event.insert("payment_rates", rates.clone());
        }
    }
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
    budget: Option<&CallBudget>,
) -> Result<(String, u16), Failure> {
    if *remaining == 0 {
        return Err(Failure::new(
            "CALL_BUDGET_EXHAUSTED",
            "TollGuru call budget exhausted",
        ));
    }
    if let Some(budget) = budget {
        budget.state.lock().expect("call budget lock").check()?;
    }
    let key = std::env::var("TOLLGURU_API_KEY")
        .ok()
        .filter(|key| !key.trim().is_empty())
        .ok_or_else(|| Failure::new("CONFIGURATION_ERROR", "TOLLGURU_API_KEY is missing"))?;
    let vehicle_type = vehicle;
    let vehicle = json!({"type": vehicle}).to_string();
    for attempt in 0..3 {
        if let Some(budget) = budget {
            budget.take()?;
        }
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
        if !retryable || attempt == 2 || *remaining == 0 || budget.is_some_and(|budget| budget.remaining() == 0) || delay > 10 {
            return Err(failure);
        }
        tokio::time::sleep(Duration::from_secs(delay)).await;
    }
    unreachable!("Request loop always returns")
}

pub(crate) fn pricing_hash(csv: &str, vehicle: &str, url: &str, revision: Option<&str>) -> String {
    let mut inputs = vec![csv, vehicle, url, "osrm", "isAsync=false"];
    inputs.extend(revision);
    api::fingerprint(&inputs)
}

pub(crate) async fn process_trip(
    db: &Database,
    client: &reqwest::Client,
    url: &str,
    trip: &Document,
    remaining: &mut usize,
    budget: Option<&CallBudget>,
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
    let vehicle = crate::vehicle_settings::pricing_class(&config, trip.get_str("tollguru_type").ok())
        .ok_or_else(|| invalid("Trip has no TollGuru vehicle type"))?;
    let revision = config.get_str("toll_config_revision").ok();
    let hash = pricing_hash(csv, vehicle, url, revision);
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
        None => request(client, url, csv, vehicle, remaining, id, budget).await?,
    };
    // Stage a full, deterministic event set before switching the canonical trip.
    // The raw cache keeps its original key so a normalization upgrade costs no API call.
    let publication = api::fingerprint(&[&hash, "payment-methods-v3", &body]);
    let normalized = serde_json::from_str(&body)
        .map_err(|_| {
            Failure::new(
                "INVALID_UPSTREAM_RESPONSE",
                "TollGuru returned malformed JSON",
            )
        })
        .and_then(|parsed| normalize(&parsed, trip, &publication))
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
    if trip.get_str("request_hash").ok() != Some(publication.as_str()) {
        archive_pricing(db, id, trip).await.map_err(database_error)?;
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
        doc! {"status": "completed", "request_hash": &publication, "pricing_input_hash": &hash,
            "priced_vehicle_type": vehicle, "toll_config_revision": revision},
    );
    if totals.iter().all(|(field, value)| trip.get(field) == Some(value)) {
        return Ok((cached.is_some(), count));
    }
    totals.insert("updated_at", bson::DateTime::now());
    let result = trips
        .update_one(
            doc! {"trip_id": id, "source_hash": trip.get("source_hash").cloned(),
            "request_hash": trip.get("request_hash").cloned(),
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

pub(crate) async fn archive_pricing(db: &Database, id: &str, trip: &Document) -> mongodb::error::Result<()> {
    let Ok(previous) = trip.get_str("request_hash") else { return Ok(()); };
    let snapshot: Document = ["vehicle_id", "trip_id", "date", "request_hash", "toll_count", "toll_cost", "currency", "cost_by_currency",
        "toll_price_range", "priced_vehicle_type", "tollguru_type", "toll_config_revision", "updated_at",
        "pricing_input_hash", "pricing_complete", "route_payment_rates", "comparable_minimum_toll",
        "express_lane_toll", "express_lane_rates", "comparable_minimum_with_express", "minimum_toll_cost", "maximum_toll_cost",
        "minimum_with_express", "maximum_with_express", "pricing_source", "pricing_status"].into_iter()
        .filter_map(|field| trip.get(field).map(|value| (field.to_owned(), value.clone()))).collect();
    db.collection::<Document>("trip_toll_history").update_one(
        doc! {"_id": api::fingerprint(&[id, previous])}, doc! {"$setOnInsert": snapshot},
    ).upsert(true).await?;
    Ok(())
}

#[derive(Deserialize)]
pub struct RecalculateOptions {
    #[serde(default)]
    cache_only: bool,
}

pub async fn recalculate(
    State(db): State<Database>,
    Path(id): Path<String>,
    Query(options): Query<RecalculateOptions>,
) -> Result<Json<Value>, Error> {
    let _processing = api::PROCESSING.try_lock().map_err(|_| (StatusCode::CONFLICT, "Trip or toll processing is already running".into()))?;
    let trip = db.collection::<Document>("trips").find_one(doc! {"trip_id": &id, "status": {"$ne": "superseded"}})
        .await.map_err(api::internal)?.ok_or_else(|| api::not_found("Trip does not exist"))?;
    if trip.get_bool("ticket_split_generated") == Ok(true) {
        return Err((StatusCode::CONFLICT, "This trip is managed by ticket-aware pricing".into()));
    }
    let (client, url) = client()?;
    let budget = if options.cache_only { 0 } else { 3 };
    let mut remaining = budget;
    let (cached, count) = process_trip(&db, &client, &url, &trip, &mut remaining, None).await
        .map_err(|error| {
            if options.cache_only && error.code == "CALL_BUDGET_EXHAUSTED" {
                (StatusCode::CONFLICT, "No cached TollGuru response matches this trip and its current pricing configuration".into())
            } else {
                (StatusCode::BAD_GATEWAY, error.message)
            }
        })?;
    Ok(Json(json!({"trip_id": id, "status": "completed", "cached": cached, "toll_count": count, "api_calls": budget - remaining})))
}

pub async fn process(
    State(db): State<Database>,
    Json(input): Json<ProcessRequest>,
) -> Result<Json<Value>, Error> {
    let filter = trip_filter(&input)?;
    let max = input.max_calls.unwrap_or(10);
    if max > 100 {
        return Err(api::bad("max_calls must be between 0 and 100"));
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
    let legacy_day = input.date.as_deref().map(api::day).transpose()?;
    let from = input.from.as_deref().map(api::day).transpose()?.or(legacy_day.clone());
    let to = input.to.as_deref().map(api::day).transpose()?.or(legacy_day);
    if from.zip(to).is_some_and(|(from, to)| from > to) {
        return Err(api::bad("from must be on or before to"));
    }
    if let Some((from, to)) = from.zip(to) {
        let from_text = from.to_string();
        let to_text = to.to_string();
        let date_range = doc! {"$gte": &from_text, "$lte": &to_text};
        let start_range = doc! {
            "$gte": format!("{from_text}T00:00:00"),
            "$lte": format!("{to_text}T23:59:59.999999"),
        };
        filter.insert(
            "$or",
            vec![
                doc! {"date": date_range},
                doc! {"date": {"$exists": false}, "start": start_range},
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
                    "status": {"$nin": ["completed", "superseded"]}}, doc! {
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
    budget: &CallBudget,
) -> Document {
    let id = trip.get_str("trip_id").unwrap_or_default();
    let mut remaining = 3;
    let mut row = match process_trip(db, client, url, trip, &mut remaining, Some(budget)).await {
        Ok((cached, count)) => {
            let mut row =
                doc! {"status": "completed", "cached": cached, "toll_count": count as i64};
            if let Ok(Some(saved)) = db
                .collection::<Document>("trips")
                .find_one(doc! {"trip_id": id})
                .projection(doc! {"toll_cost": 1, "currency": 1, "cost_by_currency": 1, "_id": 0})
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
        Err(error) if error.code == "BATCH_STOPPED" => {
            doc! {"status": "deferred", "code": error.code, "reason": error.message}
        }
        Err(error) => {
            let persisted = if matches!(
                error.code,
                "CONFIGURATION_ERROR" | "DATABASE_ERROR" | "RATE_LIMIT"
            ) {
                budget.stop();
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
    let budget = CallBudget::new(max);
    crate::ticket_splitting::guard_boundaries(&db, &client, &url, &filter, &budget).await?;
    let trips = db.collection::<Document>("trips");
    let cursor = trips
        .find(filter)
        .sort(doc! {"start_time": 1, "trip_id": 1})
        .await
        .map_err(api::internal)?;
    let mut workers = cursor
        .take_while(|_| futures::future::ready(!budget.is_stopped()))
        .enumerate()
        .map(|(index, row)| {
            let (db, client, url, budget) = (&db, &client, &url, &budget);
            async move {
                let trip = row.map_err(|error| {
                    budget.stop();
                    api::internal(error)
                })?;
                let id = trip.get_str("trip_id").map_err(|error| {
                    budget.stop();
                    api::internal(error)
                })?;
                let mut remaining = 3;
                let result = match process_trip(db, client, url, &trip, &mut remaining, Some(budget)).await {
                    Ok((cached, count)) => json!({"trip_id": id, "status": "completed", "cached": cached, "toll_count": count}),
                    Err(error) if matches!(error.code, "CALL_BUDGET_EXHAUSTED" | "BATCH_STOPPED") =>
                        json!({"trip_id": id, "status": "deferred", "error": {"code": error.code, "message": error.message}}),
                    Err(error) => {
                        if matches!(error.code, "RATE_LIMIT" | "CONFIGURATION_ERROR") {
                            budget.stop();
                        }
                        let persisted = persist_failure(db, &trip, id, &error).await;
                        json!({"trip_id": id, "status": "failed", "failure_persisted": persisted,
                            "error": {"code": error.code, "message": error.message}})
                    }
                };
                Ok::<_, Error>((index, result))
            }
        })
        .buffer_unordered(worker_count());
    let mut rows = Vec::new();
    let mut first_error = None;
    while let Some(row) = workers.next().await {
        match row {
            Ok(row) => rows.push(row),
            Err(error) => { first_error.get_or_insert(error); }
        }
    }
    if let Some(error) = first_error { return Err(error); }
    rows.sort_unstable_by_key(|(index, _)| *index);
    let results: Vec<_> = rows.into_iter().map(|(_, result)| result).collect();
    Ok(Json(
        json!({"api_calls": max - budget.remaining(), "results": results}),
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
    fn preserves_unpriced_events_and_uses_authoritative_total() {
        let trip = doc! {"trip_id": "one", "vehicle_id": "19"};
        assert!(normalize(&json!({"route":{}}), &trip, "hash").is_err());
        let result = normalize(
            &json!({"summary":{"currency":"USD"},"route":{
                "costs":{"tag":7.0,"minimumTollCost":6.0,"maximumTollCost":8.0,"expressLaneToll":1.0},
                "tolls":[{"tagCost":5.0},{"type":"barrier","tagCost":false,"cashCost":{"amount":-1}}]
            }}),
            &trip,
            "hash",
        )
        .unwrap();
        assert_eq!(result.events[1]["charge"], Bson::Null);
        assert_eq!(result.events[1].get_str("pricing_status"), Ok("unknown"));
        assert_eq!(result.totals.get_f64("toll_cost"), Ok(7.0));
        assert_eq!(result.totals.get_f64("comparable_minimum_toll"), Ok(6.0));
        assert_eq!(result.totals.get_f64("comparable_minimum_with_express"), Ok(7.0));
        assert_eq!(result.totals.get_bool("pricing_complete"), Ok(true));
        let result = normalize(&json!({"route":{"hasTolls":false}}), &trip, "hash").unwrap();
        assert!(result.events.is_empty());
        assert_eq!(result.totals.get_f64("toll_cost").unwrap(), 0.0);
        assert!(normalize(&json!({"status":"failed","route":{"tolls":[]}}), &trip, "hash").is_err());
    }

    #[test]
    fn selects_one_complete_payment_method_and_keeps_alternatives() {
        let trip = doc! {"trip_id": "one", "vehicle_id": "19"};
        let result = normalize(
            &json!({"route":{"currency":"USD","tolls":[
                {"tagCost":{"value":null,"amount":" 2.50 ","currency":"USD"},"cashCost":10},
                {"cashCost":2,"tagSecCost":1.5},
                {"cashCost":3,"creditCardCost":{"value":3.0}},
                {"cashCost":{"value":0},"licensePlateCost":4.0}
            ]}}),
            &trip,
            "hash",
        )
        .unwrap();
        assert_eq!(result.totals.get_f64("toll_cost").unwrap(), 15.0);
        assert_eq!(result.totals["toll_price_range"], Bson::Null);
        assert_eq!(result.events[0].get_document("payment_rates").unwrap().get_f64("tagCost"), Ok(2.5));
        for (event, amount) in result.events.iter().zip([10.0, 2.0, 3.0, 0.0]) {
            assert_eq!(event.get_f64("charge").unwrap(), amount);
            assert_eq!(event.get_str("charge_basis").unwrap(), "cashCost");
        }
        assert_eq!(result.events.len(), 4);
    }

    #[test]
    fn incomplete_method_never_substitutes_other_event_prices() {
        let trip = doc! {"trip_id": "one", "vehicle_id": "19"};
        let result = normalize(&json!({"route":{"currency":"USD","tolls":[
            {"tagCost":2.5}, {"cashCost":8}, {"licensePlateCost":9}, {}
        ]}}), &trip, "hash").unwrap();
        assert_eq!(result.totals["toll_cost"], Bson::Null);
        assert_eq!(result.totals.get_bool("pricing_complete"), Ok(false));
        assert_eq!(result.events.iter().filter(|event| event["charge"] != Bson::Null).count(), 1);
        assert_eq!(result.events.len(), 4);
    }

    #[test]
    fn scenario_bounds_stay_independent_of_selected_payment_and_express() {
        let trip = doc! {"trip_id": "one", "vehicle_id": "19"};
        let result = normalize(&json!({"route":{"currency":"USD","costs":{
            "tag":8.0,"licensePlate":99.0,"minimumTollCost":7.0,
            "expressLanes":{"tagCostMin":1.0,"tagCost":2.0,"tagCostMax":3.0}
        },"tolls":[{}]}}), &trip, "test").unwrap();
        assert_eq!(result.totals.get_f64("minimum_toll_cost"), Ok(7.0));
        assert_eq!(result.totals["maximum_toll_cost"], Bson::Null);
        assert_eq!(result.totals["maximum_with_express"], Bson::Null);
        assert_eq!(result.totals.get_f64("minimum_with_express"), Ok(8.0));
        assert_eq!(result.totals.get_f64("express_lane_toll"), Ok(2.0));
        assert_eq!(result.totals.get_str("pricing_status"), Ok("partial"));
        assert_eq!(result.events[0]["charge"], Bson::Null);

        let known = normalize(&json!({"route":{"currency":"USD","costs":{
            "tag":8.0,"maximumTollCost":30.0,"maximumTollCostWithExpress":34.0
        },"tolls":[{}]}}), &trip, "test").unwrap();
        assert_eq!(known.totals["minimum_toll_cost"], Bson::Null);
        assert_eq!(known.totals.get_f64("maximum_toll_cost"), Ok(30.0));
        assert_eq!(known.totals.get_f64("maximum_with_express"), Ok(34.0));
        assert_eq!(known.totals["express_lane_toll"], Bson::Null);

        let free = normalize(&json!({"route":{"hasTolls":false}}), &trip, "test").unwrap();
        for field in crate::pricing::FIELDS {
            assert_eq!(free.totals.get_f64(field), Ok(0.0));
        }
    }

    #[test]
    #[ignore = "requires the archived priority-vehicle response as TOLLTALLY_REPLAY_RESPONSE"]
    fn archived_december_route_preserves_unknown_ticket_and_total() {
        let path = std::env::var_os("TOLLTALLY_REPLAY_RESPONSE").expect("provide an archived response path");
        let body = serde_json::from_slice(&std::fs::read(path).unwrap()).unwrap();
        let trip = doc! {"trip_id": "archived", "vehicle_id": "901286213253844"};
        let result = normalize(&body, &trip, "replay").unwrap();
        assert_eq!(result.events.len(), 3);
        assert_eq!(result.events[0]["charge"], Bson::Null);
        assert_eq!(result.totals.get_f64("toll_cost"), Ok(57.79));
        assert_eq!(result.totals.get_f64("comparable_minimum_toll"), Ok(57.79));
        assert_eq!(result.totals.get_f64("comparable_minimum_with_express"), Ok(57.79));
        assert_eq!(result.totals.get_f64("maximum_toll_cost"), Ok(111.83));
        assert_eq!(result.totals.get_bool("pricing_complete"), Ok(true));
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
