use super::{continuation, km, locate, match_point, trace, Point, MAX_GAP_SECONDS};
use crate::{
    api::{self, Error},
    trip_tolls as tolls,
};
use axum::http::StatusCode;
use chrono::{DateTime, SecondsFormat, Utc};
use mongodb::{
    bson::{self, doc, Document},
    Database,
};
use serde_json::{json, Value};

const BRIDGE_GAP_SECONDS: i64 = 30 * 60;
const BRIDGE_WINDOW_MINUTES: i64 = 90;
const BRIDGE_WINDOW_KM: f64 = 100.0;
const MAX_TRIP_HOURS: i64 = 24;

fn bridge_side(points: &[Point], reverse: bool) -> usize {
    let length = points.len();
    let index = |step| if reverse { length - 1 - step } else { step };
    let anchor = &points[index(0)];
    let mut distance = 0.0;
    for step in 1..length {
        let point = &points[index(step)];
        distance += km(points[index(step - 1)].position, point.position);
        if distance > BRIDGE_WINDOW_KM
            || (point.time - anchor.time).abs() > chrono::Duration::minutes(BRIDGE_WINDOW_MINUTES)
        {
            return step;
        }
    }
    length
}

fn route_events(body: &Value) -> Option<&[Value]> {
    if !body["route"].is_object()
        || body["status"]
            .as_str()
            .is_some_and(|status| !status.eq_ignore_ascii_case("ok"))
    {
        return None;
    }
    match &body["route"]["tolls"] {
        Value::Array(events)
            if !(events.is_empty() && body["route"]["hasTolls"] == true)
                && !(!events.is_empty() && body["route"]["hasTolls"] == false) =>
        {
            Some(events)
        }
        Value::Null if body["route"]["hasTolls"] == false => Some(&[]),
        _ => None,
    }
}

fn is_ticket(event: &Value) -> bool {
    let kind = tolls::value(event, &["type", "tollType", "collectionType"])
        .as_str()
        .unwrap_or_default()
        .to_ascii_lowercase();
    kind.contains("ticket")
        || kind.contains("closed")
        || ["entry", "exit", "start", "end"]
            .iter()
            .any(|key| event[key].is_object())
}

fn ticket_endpoint(event: &Value, points: &[Point], entry: bool) -> Option<usize> {
    let (keys, time_keys) = if entry {
        (
            ["entry", "start"],
            ["entryTime", "entry_time", "entryTimestamp"],
        )
    } else {
        (["exit", "end"], ["exitTime", "exit_time", "exitTimestamp"])
    };
    let endpoint = tolls::value(event, &keys);
    let time = tolls::event_time(endpoint).or_else(|| tolls::time(tolls::value(event, &time_keys)));
    let position = tolls::point(endpoint);
    if let Some(time) = time {
        let millis = time.timestamp_millis();
        if millis < points.first()?.time.timestamp_millis()
            || millis > points.last()?.time.timestamp_millis()
        {
            return None;
        }
    }
    match_point(points, 0, position, time)
}

fn edge_unmatched(body: Option<&Value>, points: &[Point], left: bool) -> Option<bool> {
    let events = route_events(body?)?;
    let edge = if left { events.last() } else { events.first() }?;
    if !is_ticket(edge) {
        return Some(false);
    }
    ticket_endpoint(edge, points, left)?;
    Some(ticket_endpoint(edge, points, !left).is_none())
}

fn missing_id_from_pair(event: &Value) -> Option<[String; 2]> {
    fn id(value: &Value) -> Option<String> {
        match value {
            Value::String(id) if !id.trim().is_empty() => Some(id.trim().to_owned()),
            Value::Number(id) => Some(id.to_string()),
            _ => None,
        }
    }
    if id(tolls::value(event, &["id", "tollId"])).is_some() {
        return None;
    }
    let plaza_id = |keys: &[&str]| {
        id(tolls::value(
            tolls::value(event, keys),
            &["id", "tollId", "plazaId"],
        ))
    };
    Some([plaza_id(&["entry", "start"])?, plaza_id(&["exit", "end"])?])
}

#[derive(Debug, PartialEq)]
struct CrossingTicket {
    interval: (DateTime<Utc>, DateTime<Utc>),
    plaza_ids: Option<[String; 2]>,
}

fn crossing_tickets(events: &[Value], left: &[Point], right: &[Point]) -> Vec<CrossingTicket> {
    events
        .iter()
        .filter(|event| is_ticket(event))
        .filter_map(|event| {
            let entry = ticket_endpoint(event, left, true)?;
            let exit = ticket_endpoint(event, right, false)?;
            // Location-only endpoints must match their own side unambiguously.
            let on_other_side = ticket_endpoint(event, right, true).is_some()
                || ticket_endpoint(event, left, false).is_some();
            (!on_other_side && left[entry].time < right[exit].time).then(|| CrossingTicket {
                interval: (left[entry].time, right[exit].time),
                plaza_ids: missing_id_from_pair(event),
            })
        })
        .collect()
}

struct BoundaryPricing<'a> {
    db: &'a Database,
    client: &'a reqwest::Client,
    url: &'a str,
    budget: &'a tolls::CallBudget,
    vehicle: &'a str,
    kind: &'a str,
    revision: Option<&'a str>,
}

impl BoundaryPricing<'_> {
    fn hash(&self, csv: &str) -> String {
        tolls::pricing_hash(csv, self.kind, self.url, self.revision)
    }

    async fn cached(&self, hash: &str) -> Result<Option<String>, Error> {
        let bridge = self
            .db
            .collection::<Document>("ticket_window_cache")
            .find_one(doc! {"_id": hash})
            .projection(doc! {"response": 1})
            .await
            .map_err(api::internal)?;
        if let Some(body) = bridge.as_ref().and_then(|row| row.get_str("response").ok()) {
            return Ok(Some(body.into()));
        }
        let original = self
            .db
            .collection::<Document>("api_responses")
            .find_one(doc! {"request_hash": hash})
            .projection(doc! {"response": 1})
            .await
            .map_err(api::internal)?;
        Ok(original
            .as_ref()
            .and_then(|row| row.get_str("response").ok())
            .map(str::to_owned))
    }

    async fn price(
        &self,
        csv: &str,
        hash: &str,
        remaining: &mut usize,
    ) -> Result<Option<(String, Value)>, Error> {
        let raw = match self.cached(hash).await? {
            Some(raw) => raw,
            None => match tolls::request(
                self.client,
                self.url,
                csv,
                self.kind,
                remaining,
                self.vehicle,
                Some(self.budget),
            )
            .await
            {
                Ok((raw, _)) => raw,
                Err(failure) => {
                    if matches!(failure.code, "RATE_LIMIT" | "CONFIGURATION_ERROR") {
                        self.budget.stop();
                    }
                    api::log(
                        "ticket_bridge_request_failed",
                        json!({
                            "vehicle_id": self.vehicle, "request_hash": hash, "code": failure.code,
                        }),
                    );
                    return Ok(None);
                }
            },
        };
        let Some(parsed) = serde_json::from_str::<Value>(&raw)
            .ok()
            .filter(|body| route_events(body).is_some())
        else {
            return Ok(None);
        };
        self.db
            .collection::<Document>("ticket_window_cache")
            .update_one(
                doc! {"_id": hash},
                doc! {"$setOnInsert": {"response": &raw, "created_at": bson::DateTime::now()}},
            )
            .upsert(true)
            .await
            .map_err(api::internal)?;
        Ok(Some((raw, parsed)))
    }

    async fn prefilter(
        &self,
        csv: &str,
        trace: &[Point],
        left: bool,
    ) -> Result<Option<bool>, Error> {
        let parsed = self
            .cached(&self.hash(csv))
            .await?
            .and_then(|raw| serde_json::from_str::<Value>(&raw).ok());
        Ok(edge_unmatched(parsed.as_ref(), trace, left))
    }
}

fn length_parts<'a>(
    points: &'a [Point],
    stops: &[DateTime<Utc>],
    protected: &[(DateTime<Utc>, DateTime<Utc>)],
    body: &Value,
) -> Vec<&'a [Point]> {
    let limit = chrono::Duration::hours(MAX_TRIP_HOURS);
    let mut parts = Vec::new();
    let mut start = 0;
    if points.last().unwrap().time - points[0].time <= limit {
        return vec![points];
    }
    let Ok(visits) = locate(body, points) else {
        return vec![points];
    };
    let mut events = Vec::with_capacity(visits.len() * 2);
    for visit in &visits {
        events.push((visit.entry, visit.ticket));
        if visit.ticket {
            if let Some(exit) = visit.exit {
                events.push((exit, false));
            }
        }
    }
    let candidates: Vec<_> = stops
        .iter()
        .filter_map(|time| {
            let cut = points.partition_point(|point| point.time < *time);
            if cut < 2 || cut + 2 > points.len() {
                return None;
            }
            let (before, after) = (points[cut - 1].time, points[cut].time);
            if protected
                .iter()
                .any(|(entry, exit)| *entry <= after && before <= *exit)
                || visits.iter().any(|visit| {
                    visit.ticket && visit.entry <= cut && visit.exit.is_none_or(|exit| exit >= cut)
                })
            {
                return None;
            }
            let nearest = events
                .iter()
                .map(|(index, entry)| ((points[*index].time - after).abs(), *entry))
                .min_by_key(|&(distance, entry)| (distance, !entry));
            (!nearest.is_some_and(|(_, entry)| entry)).then_some(cut)
        })
        .collect();
    let enough_movement = |section: &[Point]| {
        section
            .windows(2)
            .map(|pair| km(pair[0].position, pair[1].position))
            .sum::<f64>()
            >= 1.0
    };
    while points.last().unwrap().time - points[start].time > limit {
        let deadline = points[start].time + limit;
        let end = candidates.partition_point(|&cut| points[cut - 1].time <= deadline);
        let Some(cut) = candidates[..end]
            .iter()
            .rev()
            .chain(&candidates[end..])
            .copied()
            .find(|&cut| {
                cut >= start + 2
                    && enough_movement(&points[start..cut])
                    && enough_movement(&points[cut..])
            })
        else {
            break;
        };
        parts.push(&points[start..cut]);
        start = cut;
    }
    parts.push(&points[start..]);
    parts
}

fn as_bson(time: DateTime<Utc>) -> bson::DateTime {
    bson::DateTime::from_millis(time.timestamp_millis())
}

fn precise_time(time: DateTime<Utc>) -> String {
    let nanos = time.timestamp_subsec_nanos();
    let format = if nanos == 0 {
        SecondsFormat::Secs
    } else if nanos % 1000 == 0 {
        SecondsFormat::Micros
    } else {
        SecondsFormat::Nanos
    };
    time.to_rfc3339_opts(format, true)
}

fn guard_csv(points: &[Point]) -> String {
    use std::fmt::Write;
    let mut csv = String::from("latitude,longitude,timestamp\n");
    for p in points {
        let [lng, lat] = p.position;
        let time = precise_time(p.time);
        let _ = writeln!(csv, "{lat:.7},{lng:.7},{time}");
    }
    csv
}

fn guarded_trip_id(vehicle: &str, start: DateTime<Utc>) -> String {
    use sha2::{Digest, Sha256};
    let safe: String = vehicle
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || c == '-' || c == '_' {
                c
            } else {
                '_'
            }
        })
        .collect();
    let time = precise_time(start);
    let hash = Sha256::digest(format!("{vehicle}|{time}"));
    let digest: String = hash[..5].iter().map(|byte| format!("{byte:02x}")).collect();
    format!("{safe}_{}_{digest}", start.format("%Y%m%dT%H%M%SZ"))
}

fn replacement(
    left: &Document,
    right: &Document,
    points: &[Point],
    csv: String,
    id: &str,
    kind: &str,
    stops: &[DateTime<Utc>],
) -> Document {
    let first = points[0].time;
    let last = points.last().unwrap().time;
    let start = precise_time(first);
    let end = precise_time(last);
    let distance = points
        .windows(2)
        .map(|pair| km(pair[0].position, pair[1].position))
        .sum::<f64>();
    let keep = [
        "vehicle_id",
        "vehicle_class",
        "trip_number",
        "gps_snapshot",
        "min_trip_km",
        "boundary_before",
    ];
    let mut trip: Document = keep
        .into_iter()
        .filter_map(|key| left.get(key).cloned().map(|value| (key.into(), value)))
        .collect();
    let (mut driving, mut idle, mut gap_count, mut gap_seconds) = (0.0, 0.0, 0, 0.0);
    for pair in points.windows(2) {
        let elapsed = (pair[1].time - pair[0].time).num_milliseconds() as f64 / 1000.0;
        if elapsed >= 900.0 {
            gap_count += 1;
            gap_seconds += elapsed;
        } else if km(pair[0].position, pair[1].position) > 0.020 {
            driving += elapsed;
        } else {
            idle += elapsed;
        }
    }
    for (instant, field, keys) in [
        (first, "start_time", ["origin_stay_id", "origin_facility_id"]),
        (last, "end_time", ["dest_stay_id", "dest_facility_id"]),
    ] {
        if let Some(source) = [left, right].into_iter()
            .find(|source| source.get(field).and_then(api::timestamp) == Some(instant))
        {
            trip.extend(keys.into_iter().filter_map(|key| source.get(key).cloned().map(|value| (key.into(), value))));
        }
    }
    trip.extend(doc! {
        "trip_id": id, "start": start, "end": end, "start_time": as_bson(first), "end_time": as_bson(last),
        "date": first.date_naive().to_string(), "detection_date": first.date_naive().to_string(),
        "gps_points": points.len() as i64, "gps_point_count": points.len() as i64, "distance_km": distance,
        "duration_seconds": (last - first).num_milliseconds() as f64 / 1000.0,
        "driving_seconds": driving, "idle_seconds":idle,
        "gps_gap_count":gap_count,"gps_gap_seconds":gap_seconds,
        "tollguru_type": kind, "source_hash": api::fingerprint(&[&csv, kind]), "gps_csv": csv,
        "bookmarked": left.get_bool("bookmarked").unwrap_or(false) || right.get_bool("bookmarked").unwrap_or(false),
        "length_stops": stops.iter().filter(|t| **t > first && **t < last)
            .map(|t| t.to_rfc3339_opts(SecondsFormat::AutoSi, true)).collect::<Vec<_>>(),
        "split_length_review": last - first > chrono::Duration::hours(MAX_TRIP_HOURS),
    });
    trip
}

async fn publish_guarded(
    db: &Database,
    client: &reqwest::Client,
    url: &str,
    left: &Document,
) -> Result<Option<Document>, Error> {
    let Ok(plan) = left.get_document("bridge_publication") else {
        return Ok(None);
    };
    let trips = db.collection::<Document>("trips");
    let manifests = db.collection::<Document>("trip_split_manifests");
    let left_id = left.get_str("trip_id").map_err(api::internal)?;
    let right_id = plan.get_str("right").map_err(api::internal)?;
    let vehicle = left.get_str("vehicle_id").map_err(api::internal)?;
    let protections = plan.get_array("protections").map_err(api::internal)?;
    manifests
        .update_one(
            doc! {"_id": vehicle},
            doc! {"$addToSet": {"merged_boundaries": {"$each": protections}}},
        )
        .upsert(true)
        .await
        .map_err(api::internal)?;
    let write = trips
        .update_one(
            doc! {"trip_id": right_id, "$or": [
                {"source_hash": plan.get("right_source"), "status": {"$ne": "superseded"}},
                {"status": "superseded", "superseded_by": left_id},
            ]},
            doc! {"$set": {"status": "superseded", "superseded_by": left_id,
            "updated_at": bson::DateTime::now()}},
        )
        .await
        .map_err(api::internal)?;
    if write.matched_count != 1 {
        return Err((
            StatusCode::CONFLICT,
            "Ticket bridge source trip changed before publication".into(),
        ));
    }
    let mut last = None;
    for row in plan.get_array("trips").map_err(api::internal)? {
        let replacement = row
            .as_document()
            .ok_or_else(|| api::internal("Invalid ticket bridge plan"))?;
        let id = replacement.get_str("trip_id").map_err(api::internal)?;
        crate::day2_routes::save_trip(db, id, replacement.clone())
            .await
            .map_err(api::internal)?;
        let stored = trips
            .find_one(doc! {"trip_id": id, "status": {"$ne": "superseded"}})
            .await
            .map_err(api::internal)?
            .ok_or_else(|| api::internal("Ticket bridge replacement missing"))?;
        tolls::process_trip(db, client, url, &stored, &mut 0, None)
            .await
            .map_err(|failure| (StatusCode::CONFLICT, failure.message))?;
        last = Some(stored);
    }
    let decision_field = plan.get_str("decision_field").map_err(api::internal)?;
    let decision = plan.get_document("decision").map_err(api::internal)?;
    manifests
        .update_one(
            doc! {"_id": vehicle},
            doc! {"$set": {decision_field: decision}},
        )
        .await
        .map_err(api::internal)?;
    trips
        .update_one(
            doc! {"trip_id": left_id},
            doc! {"$unset": {"bridge_publication": ""}},
        )
        .await
        .map_err(api::internal)?;
    Ok(last)
}

async fn guard_pair(
    db: &Database,
    client: &reqwest::Client,
    url: &str,
    budget: &tolls::CallBudget,
    left: &Document,
    right: &Document,
) -> Result<Option<Document>, Error> {
    if right.get_document("boundary_before").ok().and_then(|stop| stop.get_str("kind").ok()) == Some("discontinuity") {
        return Ok(None);
    }
    let vehicle = left.get_str("vehicle_id").map_err(api::internal)?;
    let left_id = left.get_str("trip_id").map_err(api::internal)?;
    let right_id = right.get_str("trip_id").map_err(api::internal)?;
    let (Some(end), Some(start)) = (
        left.get("end_time").and_then(api::timestamp),
        right.get("start_time").and_then(api::timestamp),
    ) else {
        return Ok(None);
    };
    let gap = start - end;
    if gap < chrono::Duration::zero() || gap > chrono::Duration::seconds(MAX_GAP_SECONDS) {
        return Ok(None);
    }
    let (Ok(left_csv), Ok(right_csv)) = (left.get_str("gps_csv"), right.get_str("gps_csv")) else {
        return Ok(None);
    };
    let Some(config) = db
        .collection::<Document>("vehicles")
        .find_one(doc! {"vehicle_id": vehicle})
        .await
        .map_err(api::internal)?
    else {
        return Ok(None);
    };
    let Some(kind) =
        crate::vehicle_settings::pricing_class(&config, left.get_str("tollguru_type").ok())
    else {
        return Ok(None);
    };
    if crate::vehicle_settings::pricing_class(&config, right.get_str("tollguru_type").ok())
        != Some(kind)
    {
        return Ok(None);
    }
    let (Ok(a), Ok(b)) = (trace(left_csv), trace(right_csv)) else {
        return Ok(None);
    };
    let long_gap = gap > chrono::Duration::seconds(BRIDGE_GAP_SECONDS);
    if long_gap && continuation(&a, &b).is_none_or(|suffix| suffix.len() != b.len()) {
        return Ok(None);
    }
    let pricing = BoundaryPricing {
        db,
        client,
        url,
        budget,
        vehicle,
        kind,
        revision: config.get_str("toll_config_revision").ok(),
    };
    let tail = &a[a.len() - bridge_side(&a, true)..];
    let head = &b[..bridge_side(&b, false)];
    let bridge_csv = guard_csv(&[tail, head].concat());
    let bridge_hash = pricing.hash(&bridge_csv);
    let complete_edges = !long_gap
        && pricing.cached(&bridge_hash).await?.is_none()
        && pricing.prefilter(left_csv, &a, true).await? == Some(false)
        && pricing.prefilter(right_csv, &b, false).await? == Some(false);
    let field = format!(
        "pricing_boundary_decisions.{}",
        api::fingerprint(&[left_id, right_id])
    );
    let manifest = db.collection::<Document>("trip_split_manifests");
    let record = |decision: &str, hash: Option<&str>| {
        doc! {
            "left_trip_id": left_id, "right_trip_id": right_id, "before": as_bson(end), "after": as_bson(start),
            "decision": decision, "protected": matches!(decision, "ticket_bridge_verified" | "ticket_bridge_merged"), "request_hash": hash,
        }
    };
    if complete_edges {
        manifest
            .update_one(
                doc! {"_id": vehicle},
                doc! {"$set": {field: record("prefilter_clear", None)}},
            )
            .upsert(true)
            .await
            .map_err(api::internal)?;
        return Ok(None);
    }
    let mut remaining = 3;
    let bridge = pricing
        .price(&bridge_csv, &bridge_hash, &mut remaining)
        .await?;
    let calls = 3 - remaining;
    let crossing = bridge
        .as_ref()
        .and_then(|(_, body)| route_events(body))
        .map(|events| crossing_tickets(events, tail, head))
        .unwrap_or_default();
    let protections: Vec<_> = crossing.iter().map(|ticket| ticket.interval).collect();
    let decision = if bridge.is_none() {
        "bridge_deferred"
    } else if protections.is_empty() {
        "no_crossing_ticket"
    } else {
        "ticket_bridge_verified"
    };
    manifest.update_one(doc! {"_id": vehicle}, doc! {
        "$set": {&field: record(decision, Some(&bridge_hash))}, "$inc": {"bridge_calls": calls as i64},
    }).upsert(true).await.map_err(api::internal)?;
    if protections.is_empty() {
        return Ok(None);
    }

    let joined = [a.as_slice(), b.as_slice()].concat();
    let joined_csv = guard_csv(&joined);
    let hash = pricing.hash(&joined_csv);
    let Some((raw, body)) = pricing.price(&joined_csv, &hash, &mut 3).await? else {
        return Ok(None);
    };
    let mut stops: Vec<_> = [left, right]
        .into_iter()
        .flat_map(|trip| trip.get_array("length_stops").into_iter().flatten())
        .filter_map(api::timestamp)
        .collect();
    stops.sort_unstable();
    stops.dedup();
    let parts = length_parts(&joined, &stops, &protections, &body);
    let mut replacements = Vec::with_capacity(parts.len());
    let mut crossing_repriced = !long_gap;
    for (index, part) in parts.into_iter().enumerate() {
        let id = if index == 0 {
            left_id.into()
        } else {
            guarded_trip_id(vehicle, part[0].time)
        };
        let csv = guard_csv(part);
        let part_hash = pricing.hash(&csv);
        let result = if part_hash == hash {
            Some((raw.clone(), body.clone()))
        } else {
            pricing.price(&csv, &part_hash, &mut 3).await?
        };
        let Some((part_raw, part_body)) = result else {
            return Ok(None);
        };
        if !crossing_repriced {
            let boundary = part.partition_point(|point| point.time < b[0].time);
            if boundary > 0 && boundary < part.len() {
                crossing_repriced = route_events(&part_body).is_some_and(|events| {
                    !crossing_tickets(events, &part[..boundary], &part[boundary..]).is_empty()
                });
            }
        }
        let trip = replacement(left, right, part, csv, &id, kind, &stops);
        let Ok(normalized) = tolls::normalize(&part_body, &trip, &part_hash) else {
            return Ok(None);
        };
        if api::number(normalized.totals.get("minimum_toll_cost")).is_none() {
            return Ok(None);
        }
        db.collection::<Document>("api_responses").update_one(
            doc! {"trip_id": &id, "request_hash": &part_hash},
            doc! {"$setOnInsert": {"response": part_raw, "vehicle_id": vehicle,
                "vehicle_type": kind, "date": trip.get_str("date").ok(), "created_at": bson::DateTime::now()}},
        ).upsert(true).await.map_err(api::internal)?;
        replacements.push(trip);
    }
    if !crossing_repriced {
        manifest
            .update_one(
                doc! {"_id": vehicle},
                doc! {"$set": {&field: record("no_crossing_ticket_on_reprice", Some(&bridge_hash))}},
            )
            .await
            .map_err(api::internal)?;
        return Ok(None);
    }
    let protection_rows: Vec<_> = crossing
        .iter()
        .map(|ticket| {
            let (entry, exit) = ticket.interval;
            let mut row = doc! {
                "entry": entry.to_rfc3339(), "exit": exit.to_rfc3339(),
                "kept_trip_id": left_id, "superseded_trip_id": right_id, "protected": true,
            };
            if let Some([entry_id, exit_id]) = &ticket.plaza_ids {
                row.insert(
                    "ticket_plaza_ids",
                    doc! {"entry": entry_id, "exit": exit_id},
                );
            }
            row
        })
        .collect();
    let mut stage = left.clone();
    stage.insert(
        "bridge_publication",
        doc! {"right": right_id, "right_source": right.get("source_hash"),
        "trips": replacements, "protections": protection_rows, "decision_field": &field,
        "decision": record("ticket_bridge_merged", Some(&bridge_hash))},
    );
    let saved = db.collection::<Document>("trips").update_one(
        doc! {"trip_id": left_id, "source_hash": left.get("source_hash"), "status": {"$ne": "superseded"}},
        doc! {"$set": {"bridge_publication": stage.get("bridge_publication")}},
    ).await.map_err(api::internal)?;
    if saved.matched_count != 1 {
        return Err((
            StatusCode::CONFLICT,
            "Ticket bridge source trip changed before staging".into(),
        ));
    }
    publish_guarded(db, client, url, &stage).await
}

pub(crate) async fn guard_boundaries(
    db: &Database,
    client: &reqwest::Client,
    url: &str,
    filter: &Document,
    budget: &tolls::CallBudget,
) -> Result<(), Error> {
    use futures::TryStreamExt;
    let trips = db.collection::<Document>("trips");
    let mut staged = trips
        .find(doc! {"$and": [filter.clone(), doc! {"bridge_publication": {"$exists": true}}]})
        .await
        .map_err(api::internal)?;
    while let Some(row) = staged.try_next().await.map_err(api::internal)? {
        publish_guarded(db, client, url, &row).await?;
    }
    let mut cursor = trips
        .find(filter.clone())
        .sort(doc! {"vehicle_id": 1, "start_time": 1, "trip_id": 1})
        .await
        .map_err(api::internal)?;
    let mut previous: Option<Document> = None;
    while let Some(right) = cursor.try_next().await.map_err(api::internal)? {
        if budget.is_stopped() {
            break;
        }
        if let Some(left) = previous
            .as_ref()
            .filter(|left| left.get("vehicle_id") == right.get("vehicle_id"))
        {
            if let Some(merged) = guard_pair(db, client, url, budget, left, &right).await? {
                previous = Some(merged);
                continue;
            }
        }
        previous = Some(right);
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn point(minute: i64, latitude: f64) -> Point {
        Point {
            time: DateTime::parse_from_rfc3339("2026-12-01T00:00:00Z")
                .unwrap()
                .to_utc()
                + chrono::Duration::minutes(minute),
            position: [-74.0, latitude],
        }
    }

    #[test]
    fn bridge_side_uses_the_first_time_or_distance_limit() {
        let distances = [point(0, 40.0), point(20, 40.5), point(40, 41.0)];
        assert_eq!(bridge_side(&distances, false), 2);
        assert_eq!(bridge_side(&distances, true), 2);
        let times = [point(0, 40.0), point(90, 40.05), point(91, 40.10)];
        assert_eq!(bridge_side(&times, false), 2);
    }

    #[test]
    fn bridge_requires_entry_and_exit_on_opposite_sides() {
        let left = [point(0, 40.0), point(4, 40.02), point(8, 40.04)];
        let right = [point(15, 40.08), point(19, 40.10), point(23, 40.12)];
        let entry = json!({"id":12, "lat":40.02, "lng":-74.0, "arrival":{"time":"2026-11-30T19:04:00-05:00"}});
        let exit = json!({"id":"exit", "lat":40.10, "lng":-74.0, "arrival":{"time":"2026-12-01T00:19:00Z"}});
        let complete = json!({"type":"ticket", "start":entry, "end":exit});
        assert_eq!(
            crossing_tickets(&[complete], &left, &right),
            vec![CrossingTicket {
                interval: (left[1].time, right[1].time),
                plaza_ids: Some(["12".into(), "exit".into()]),
            }]
        );
        let toll_free = json!({"route":{"hasTolls":false,"tolls":[]}});
        assert_eq!(edge_unmatched(Some(&toll_free), &left, true), None);
        let unmatched = json!({"type":"ticket", "start":entry});
        assert!(crossing_tickets(&[unmatched.clone()], &left, &right).is_empty());
        assert_eq!(
            edge_unmatched(Some(&json!({"route":{"tolls":[unmatched]}})), &left, true),
            Some(true)
        );
        let exit_only = json!({"type":"ticket", "end":exit});
        assert_eq!(
            edge_unmatched(Some(&json!({"route":{"tolls":[exit_only]}})), &right, false),
            Some(true)
        );
    }

    #[tokio::test]
    #[ignore = "requires a local MongoDB instance"]
    async fn cached_bridge_merges_once_and_retires_only_the_later_trip() {
        use mongodb::{bson::oid::ObjectId, Client};

        let uri = std::env::var("TOLLTALLY_TEST_MONGO").expect("set TOLLTALLY_TEST_MONGO");
        let client = Client::with_uri_str(uri).await.unwrap();
        let db = client.database(&format!(
            "tolltally_guard_test_{}",
            ObjectId::new().to_hex()
        ));
        let vehicle = "test-vehicle";
        let kind = "2AxlesAuto";
        let url = "http://127.0.0.1:1";
        let a = [point(0, 40.0), point(4, 40.02), point(8, 40.04)];
        let b = [point(75, 40.05), point(79, 40.10), point(83, 40.12)];
        db.collection::<Document>("vehicles")
            .insert_one(doc! {"vehicle_id": vehicle, "vehicle_type": kind})
            .await
            .unwrap();
        let trips = db.collection::<Document>("trips");
        for (id, points) in [("earlier", &a), ("later", &b)] {
            let csv = guard_csv(points);
            trips
                .insert_one(doc! {
                    "trip_id": id, "vehicle_id": vehicle, "status": "detected", "gps_csv": &csv,
                    "start_time": as_bson(points[0].time), "end_time": as_bson(points[2].time),
                    "tollguru_type": kind, "date": "2026-12-01",
                    "source_hash": api::fingerprint(&[&csv, kind]),
                })
                .await
                .unwrap();
        }
        let joined = guard_csv(&[a, b].concat());
        let cached = json!({"route": {"currency":"USD", "costs":{"minimumTollCost":7.25,"maximumTollCost":9.75},
            "hasTolls":true, "tolls":[{"type":"ticket","cashCost":9.75,"tagCost":7.25,
                "start":{"lat":40.02,"lng":-74.0,"arrival":{"time":"2026-12-01T00:04:00Z"}},
                "end":{"lat":40.10,"lng":-74.0,"arrival":{"time":"2026-12-01T01:19:00Z"}}}]}});
        db.collection::<Document>("ticket_window_cache")
            .insert_one(doc! {"_id": tolls::pricing_hash(&joined, kind, url, None), "response": cached.to_string()})
            .await.unwrap();
        let filter = doc! {"vehicle_id": vehicle, "status": {"$ne": "superseded"}};
        let http = reqwest::Client::new();
        for _ in 0..2 {
            guard_boundaries(&db, &http, url, &filter, &tolls::CallBudget::new(0))
                .await
                .unwrap();
        }
        let left = trips
            .find_one(doc! {"trip_id":"earlier"})
            .await
            .unwrap()
            .unwrap();
        assert_eq!(left.get_str("status"), Ok("completed"));
        assert_eq!(left.get_str("gps_csv"), Ok(joined.as_str()));
        assert_eq!(left.get_f64("minimum_toll_cost"), Ok(7.25));
        assert_eq!(left.get_f64("maximum_toll_cost"), Ok(9.75));
        let right = trips
            .find_one(doc! {"trip_id":"later"})
            .await
            .unwrap()
            .unwrap();
        assert_eq!(right.get_str("status"), Ok("superseded"));
        assert_eq!(right.get_str("superseded_by"), Ok("earlier"));
        assert_eq!(
            db.collection::<Document>("tolls")
                .count_documents(doc! {})
                .await
                .unwrap(),
            1
        );
        let manifest = db
            .collection::<Document>("trip_split_manifests")
            .find_one(doc! {"_id":vehicle})
            .await
            .unwrap()
            .unwrap();
        assert_eq!(manifest.get_i64("bridge_calls"), Ok(0));
        assert_eq!(manifest.get_array("merged_boundaries").unwrap().len(), 1);
        db.drop().await.unwrap();
    }

    #[test]
    fn long_merge_can_only_cut_at_an_unprotected_stop() {
        let points = [
            point(0, 40.0),
            point(1200, 40.1),
            point(1260, 40.2),
            point(1300, 40.3),
            point(1450, 40.4),
            point(1600, 40.5),
        ];
        let route = json!({"route":{"hasTolls":false}});
        let stops = [points[2].time, points[3].time];
        let protection = [(points[3].time, points[4].time)];
        let parts = length_parts(&points, &stops, &protection, &route);
        assert_eq!(
            parts.iter().map(|part| part.len()).collect::<Vec<_>>(),
            [2, 4]
        );
        assert_eq!(
            length_parts(&points, &stops[1..], &protection, &route).len(),
            1
        );
    }
}
