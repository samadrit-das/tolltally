use axum::{extract::State, http::StatusCode, Json};
use chrono::{DateTime, SecondsFormat, Utc};
use mongodb::{
    bson::{self, doc, oid::ObjectId, Bson, Document},
    ClientSession, Database,
};
use serde::Deserialize;
use serde_json::{json, Value};

use crate::{
    api::{self, Error},
    trip_tolls as tolls,
};

#[path = "ticket_bridge_guard.rs"]
mod bridge_guard;
pub(crate) use bridge_guard::guard_boundaries;

const MAX_POINTS: usize = 20_000;
const MAX_GAP_SECONDS: i64 = 24 * 60 * 60;
const JOIN_RADIUS_KM: f64 = 2.0;
const MATCH_RADIUS_KM: f64 = 1.0;

type Position = [f64; 2];

#[derive(Clone, Debug, PartialEq)]
struct Point {
    time: DateTime<Utc>,
    position: Position,
}

#[derive(Clone)]
struct Part {
    id: ObjectId,
    trace: Vec<Point>,
    bookmarked: bool,
    pending_entry: Option<DateTime<Utc>>,
}

struct Visit {
    event: Value,
    entry: usize,
    exit: Option<usize>,
    ticket: bool,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Input {
    vehicle_id: String,
    max_calls: usize,
}

fn trace(csv: &str) -> Result<Vec<Point>, Error> {
    let positions = tolls::coordinates(csv).map_err(api::bad)?;
    let mut points = csv::Reader::from_reader(csv.as_bytes())
        .into_records()
        .zip(positions)
        .map(|(row, position)| {
            let row = row.map_err(|error| api::bad(error.to_string()))?;
            let time = DateTime::parse_from_rfc3339(&row[2])
                .map_err(|error| api::bad(error.to_string()))?
                .to_utc();
            Ok(Point { time, position })
        })
        .collect::<Result<Vec<_>, Error>>()?;
    points.dedup();
    if points.len() < 2 {
        return Err(api::bad("At least two distinct GPS points are required"));
    }
    Ok(points)
}

fn gps_csv(points: &[Point]) -> String {
    use std::fmt::Write;
    let mut csv = String::from("latitude,longitude,timestamp\n");
    for p in points {
        let [lng, lat] = p.position;
        let time = p.time.to_rfc3339_opts(SecondsFormat::AutoSi, true);
        let _ = writeln!(csv, "{lat:.7},{lng:.7},{time}");
    }
    csv
}

fn km([a_lng, a_lat]: Position, [b_lng, b_lat]: Position) -> f64 {
    let a = a_lat.to_radians();
    let b = b_lat.to_radians();
    let h = ((b - a) / 2.0).sin().powi(2)
        + a.cos() * b.cos() * ((b_lng - a_lng).to_radians() / 2.0).sin().powi(2);
    12_742.0 * h.clamp(0.0, 1.0).sqrt().asin()
}

fn continuation<'a>(trace: &[Point], next: &'a [Point]) -> Option<&'a [Point]> {
    let end = trace.last()?;
    let overlap = next.partition_point(|point| point.time <= end.time);
    if overlap > 0 {
        let start = trace.partition_point(|point| point.time < next[0].time);
        if trace[start..] != next[..overlap] {
            return None;
        }
    }
    let next = &next[overlap..];
    let start = next.first()?;
    (start.time > end.time
        && (start.time - end.time).num_seconds() <= MAX_GAP_SECONDS
        && km(end.position, start.position) <= JOIN_RADIUS_KM)
        .then_some(next)
}

fn match_point(
    points: &[Point],
    from: usize,
    coords: Option<Position>,
    time: Option<bson::DateTime>,
) -> Option<usize> {
    let tail = points.get(from..)?;
    if let Some(time) = time {
        let max_offset = 15 * 60 * 1000;
        let before = time.timestamp_millis() - max_offset;
        let after = time.timestamp_millis() + max_offset;
        let start = tail.partition_point(|p| p.time.timestamp_millis() < before);
        let end = tail.partition_point(|p| p.time.timestamp_millis() <= after);
        return tail
            .get(start..end)?
            .iter()
            .enumerate()
            .filter_map(|(idx, p)| {
                let distance = coords.map(|pos| km(pos, p.position)).unwrap_or_default();
                let offset = p.time.timestamp_millis().abs_diff(time.timestamp_millis());
                (distance <= MATCH_RADIUS_KM).then_some((idx, distance + offset as f64 / 60_000.0))
            })
            .min_by(|a, b| a.1.total_cmp(&b.1))
            .map(|(idx, _)| from + start + idx);
    }
    let coords = coords?;
    let first = tail
        .iter()
        .position(|p| km(coords, p.position) <= MATCH_RADIUS_KM)?;
    tail[first..]
        .iter()
        .enumerate()
        .map(|(i, p)| (i, km(coords, p.position)))
        .take_while(|(_, distance)| *distance <= MATCH_RADIUS_KM)
        .min_by(|a, b| a.1.total_cmp(&b.1))
        .map(|(i, _)| from + first + i)
}

fn locate(body: &Value, points: &[Point]) -> Result<Vec<Visit>, &'static str> {
    let route = &body["route"];
    if !route.is_object()
        || body["status"]
            .as_str()
            .is_some_and(|s| !s.eq_ignore_ascii_case("ok"))
    {
        return Err("TollGuru did not return a usable route");
    }
    let events = match route.get("tolls") {
        Some(Value::Array(events)) => events.as_slice(),
        None | Some(Value::Null) if route["hasTolls"] == false => &[],
        _ => return Err("TollGuru did not return a toll list"),
    };
    if (events.is_empty() && route["hasTolls"] == true)
        || (!events.is_empty() && route["hasTolls"] == false)
    {
        return Err("TollGuru returned inconsistent toll information");
    }
    let mut visits = Vec::new();
    let mut from = 0;
    let mut next_ticket = 0;
    for event in events {
        let start = tolls::value(event, &["entry", "start"]);
        let end = tolls::value(event, &["exit", "end"]);
        let kind = tolls::value(event, &["type", "tollType", "collectionType"])
            .as_str()
            .unwrap_or_default()
            .to_ascii_lowercase();
        let ticket = kind.contains("ticket")
            || kind.contains("closed")
            || (kind.is_empty() && (start.is_object() || end.is_object()));
        let coords = if ticket {
            tolls::point(start)
        } else {
            tolls::point(event)
        };
        let time = if ticket {
            tolls::event_time(start).or_else(|| {
                tolls::time(tolls::value(
                    event,
                    &["entryTime", "entry_time", "entryTimestamp"],
                ))
            })
        } else {
            tolls::event_time(event)
        };
        let lower = if ticket { from.max(next_ticket) } else { from };
        let entry = match_point(points, lower, coords, time)
            .ok_or("Could not locate a toll entry on the GPS trace")?;
        let exit = if ticket {
            let position = tolls::point(end);
            let time = tolls::event_time(end).or_else(|| {
                tolls::time(tolls::value(
                    event,
                    &["exitTime", "exit_time", "exitTimestamp"],
                ))
            });
            if position.is_none() && time.is_none() {
                None
            } else {
                let exit = match_point(points, entry + 1, position, time)
                    .ok_or("Could not locate a reported ticket exit after its entry")?;
                (exit < points.len() - 1).then_some(exit)
            }
        } else {
            Some(entry)
        };
        // Barriers can occur inside a ticket visit. The next ticket visit must start after a verified exit.
        from = entry;
        if ticket {
            next_ticket = exit.unwrap_or(entry) + 1;
        }
        visits.push(Visit {
            event: event.clone(),
            entry,
            exit,
            ticket,
        });
    }
    Ok(visits)
}

struct Pricing<'a> {
    db: &'a Database,
    client: reqwest::Client,
    url: String,
    config: Document,
    kind: &'a str,
    vehicle: &'a str,
    remaining: usize,
}

impl Pricing<'_> {
    async fn price(&mut self, points: &[Point]) -> Result<Value, Error> {
        let csv = gps_csv(points);
        let revision = self.config.get_str("toll_config_revision").ok();
        let mut inputs = vec![
            csv.as_str(),
            self.kind,
            self.url.as_str(),
            "osrm",
            "isAsync=false",
        ];
        if let Some(revision) = revision {
            inputs.push(revision);
        }
        let hash = api::fingerprint(&inputs);
        let cache = self.db.collection::<Document>("ticket_window_cache");
        let key = doc! {"_id": &hash};
        if let Some(row) = cache.find_one(key.clone()).await.map_err(api::internal)? {
            return serde_json::from_str(row.get_str("response").map_err(api::internal)?)
                .map_err(api::internal);
        }
        if let Some(row) = self
            .db
            .collection::<Document>("api_responses")
            .find_one(doc! {"request_hash": &hash})
            .projection(doc! {"response": 1})
            .await
            .map_err(api::internal)?
        {
            if let Ok(body) = row.get_str("response") {
                return serde_json::from_str(body).map_err(api::internal);
            }
        }
        let (body, _) = tolls::request(
            &self.client,
            &self.url,
            &csv,
            self.kind,
            &mut self.remaining,
            self.vehicle,
            None,
        )
        .await
        .map_err(|error| {
            let status = if error.code == "CALL_BUDGET_EXHAUSTED" {
                StatusCode::TOO_MANY_REQUESTS
            } else {
                StatusCode::BAD_GATEWAY
            };
            (status, error.message)
        })?;
        let parsed = serde_json::from_str::<Value>(&body).map_err(|_| {
            (
                StatusCode::BAD_GATEWAY,
                "TollGuru returned malformed JSON".into(),
            )
        })?;
        if !parsed["route"].is_object()
            || parsed["status"]
                .as_str()
                .is_some_and(|s| !s.eq_ignore_ascii_case("ok"))
        {
            return Err((
                StatusCode::BAD_GATEWAY,
                "TollGuru did not return a usable route".into(),
            ));
        }
        cache
            .update_one(
                key,
                doc! {"$setOnInsert": {"response": body, "created_at": bson::DateTime::now()}},
            )
            .upsert(true)
            .await
            .map_err(api::internal)?;
        Ok(parsed)
    }
}

async fn next_part(
    db: &Database,
    vehicle: &str,
    after: Option<ObjectId>,
) -> Result<Option<Part>, Error> {
    let trips = db.collection::<Document>("trips");
    let mut filter = doc! {"vehicle_id": vehicle, "status": {"$ne": "superseded"},
    "ticket_split_generated": {"$ne": true}, "gps_csv": {"$type": "string"}};
    if let Some(id) = after {
        let part = trips
            .find_one(doc! {"_id": id})
            .projection(doc! {"start_time": 1})
            .await
            .map_err(api::internal)?
            .ok_or_else(|| api::not_found("Trip part disappeared"))?;
        let time = part.get_datetime("start_time").map_err(api::internal)?;
        filter.insert(
            "$or",
            vec![
                doc! {"start_time": {"$gt": *time}},
                doc! {"start_time": *time, "_id": {"$gt": id}},
            ],
        );
    }
    let row = trips
        .find_one(filter)
        .sort(doc! {"start_time": 1, "_id": 1})
        .projection(doc! {"gps_csv": 1, "bookmarked": 1})
        .await
        .map_err(api::internal)?;
    row.map(|row| {
        Ok(Part {
            id: row.get_object_id("_id").map_err(api::internal)?,
            trace: trace(row.get_str("gps_csv").map_err(api::internal)?)?,
            bookmarked: row.get_bool("bookmarked").unwrap_or(false),
            pending_entry: None,
        })
    })
    .transpose()
}

struct SavedTrip {
    document: Document,
    events: Vec<Document>,
}

fn response_for_window(body: &Value, visits: &[Visit], whole_route: bool) -> Value {
    let mut body = body.clone();
    let route = body["route"].as_object_mut().expect("validated route");
    route.insert("tolls".into(), json!(visits.iter().map(|visit| &visit.event).collect::<Vec<_>>()));
    route.insert("hasTolls".into(), json!(!visits.is_empty()));
    route.remove("polyline");
    route.remove("geometry");
    if !whole_route {
        route.remove("costs");
        route.remove("hasExpressTolls");
    }
    body
}

fn save_fields(
    price: &Pricing<'_>,
    points: &[Point],
    visits: &[Visit],
    body: Option<(&Value, bool)>,
    status: &str,
    note: Option<&str>,
    bookmarked: bool,
) -> Result<SavedTrip, Error> {
    let (Some(first), Some(last)) = (points.first(), points.last()) else {
        return Err(api::bad("The ticket window is empty"));
    };
    let csv = gps_csv(points);
    let id = format!("ticket-{}", api::fingerprint(&[price.vehicle, &csv]));
    let as_bson = |t: DateTime<Utc>| bson::DateTime::from_millis(t.timestamp_millis());
    let date = first.time.date_naive().to_string();
    let distance: f64 = points
        .windows(2)
        .map(|pair| km(pair[0].position, pair[1].position))
        .sum();
    let mut document = doc! {"trip_id": &id, "vehicle_id": price.vehicle, "source_hash": api::fingerprint(&[&csv, price.kind]),
    "date": date, "start_time": as_bson(first.time), "end_time": as_bson(last.time), "gps_csv": csv,
    "gps_point_count": points.len() as i64, "duration_seconds": (last.time - first.time).num_milliseconds() as f64 / 1000.0,
    "distance_km": distance, "tollguru_type": price.kind, "ticket_split_generated": true, "ticket_split_status": status,
    "bookmarked": bookmarked, "updated_at": bson::DateTime::now(),
    "status": "detected", "toll_count": null, "toll_cost": null, "currency": null};
    let mut events = Vec::new();
    if let Some(note) = note {
        document.insert("ticket_split_note", note);
    }
    if let Some((body, whole_route)) = body {
        let body = response_for_window(body, visits, whole_route);
        let hash = api::fingerprint(&[
            &id,
            &body["route"].to_string(),
            "payment-methods-v3",
            price.kind,
            price
                .config
                .get_str("toll_config_revision")
                .unwrap_or_default(),
        ]);
        let normalized = tolls::normalize(&body, &document, &hash)
            .map_err(|error| (StatusCode::BAD_GATEWAY, error.message))?;
        document.extend(normalized.totals);
        document.extend(
            doc! {"status": "completed", "request_hash": &hash, "priced_vehicle_type": price.kind,
            "toll_config_revision": price.config.get_str("toll_config_revision").ok()},
        );
        events = normalized.events;
        for (event, visit) in events.iter_mut().zip(visits) {
            let entry = &points[visit.entry];
            let provider_id = visit.event["id"].to_string();
            let entry_identity = format!("{:.7},{:.7}", entry.position[0], entry.position[1]);
            let toll_id = api::fingerprint(&[
                price.vehicle,
                &entry_identity,
                &entry.time.to_rfc3339(),
                &provider_id,
            ]);
            let timestamp = event
                .get_datetime("timestamp")
                .ok()
                .and_then(|date| api::timestamp(&Bson::DateTime(*date)))
                .unwrap_or(entry.time);
            event.insert("toll_id", toll_id);
            event.insert("timestamp", as_bson(timestamp));
            event.insert("date", timestamp.date_naive().to_string());
        }
        let unique: std::collections::HashSet<_> = events
            .iter()
            .filter_map(|event| event.get_str("toll_id").ok())
            .collect();
        if unique.len() != events.len() {
            return Err((
                StatusCode::CONFLICT,
                "TollGuru returned duplicate visits for the same trace position".into(),
            ));
        }
    }
    Ok(SavedTrip { document, events })
}

async fn write_window(
    db: &Database,
    session: &mut ClientSession,
    vehicle: &str,
    retired: &[ObjectId],
    rows: Vec<SavedTrip>,
    pending: Option<&str>,
) -> Result<(), Error> {
    let trips = db.collection::<Document>("trips");
    let state = db.collection::<Document>("ticket_split_state");
    let tolls = db.collection::<Document>("tolls");
    session.start_transaction().await.map_err(api::internal)?;
    let result = async {
        let result = trips
            .update_many(
                doc! {"_id": {"$in": retired}, "status": {"$ne": "superseded"}},
                doc! {"$set": {"status": "superseded", "ticket_split_replaced": true}},
            )
            .session(&mut *session)
            .await
            .map_err(api::internal)?;
        if result.matched_count != retired.len() as u64 {
            return Err((
                StatusCode::CONFLICT,
                "Trip parts changed during pricing".into(),
            ));
        }
        for row in rows {
            let id = row
                .document
                .get_str("trip_id")
                .map_err(api::internal)?
                .to_owned();
            trips
                .replace_one(doc! {"trip_id": &id}, row.document)
                .upsert(true)
                .session(&mut *session)
                .await
                .map_err(api::internal)?;
            for event in row.events {
                let event_id = event.get_str("toll_id").map_err(api::internal)?.to_owned();
                if let Some(previous) = tolls
                    .find_one(doc! {"toll_id": &event_id})
                    .projection(doc! {"trip_id": 1})
                    .session(&mut *session)
                    .await
                    .map_err(api::internal)?
                {
                    let owner = previous.get_str("trip_id").map_err(api::internal)?;
                    if owner != id
                        && trips
                            .find_one(doc! {"trip_id": owner, "status": "completed"})
                            .projection(doc! {"_id": 1})
                            .session(&mut *session)
                            .await
                            .map_err(api::internal)?
                            .is_some()
                    {
                        return Err((
                            StatusCode::CONFLICT,
                            "A ticket or barrier visit already belongs to a completed trip".into(),
                        ));
                    }
                }
                tolls
                    .replace_one(doc! {"toll_id": event_id}, event)
                    .upsert(true)
                    .session(&mut *session)
                    .await
                    .map_err(api::internal)?;
            }
        }
        state
            .update_one(
                doc! {"_id": vehicle},
                doc! {"$set": {"pending": pending, "updated_at": bson::DateTime::now()}},
            )
            .upsert(true)
            .session(&mut *session)
            .await
            .map_err(api::internal)?;
        Ok(())
    }
    .await;
    if let Err(error) = result {
        let _ = session.abort_transaction().await;
        return Err(error);
    }
    // Retrying the commit is safe when MongoDB could not confirm the result.
    for _ in 0..3 {
        match session.commit_transaction().await {
            Ok(()) => return Ok(()),
            Err(error) if error.contains_label("UnknownTransactionCommitResult") => continue,
            Err(error) => return Err(api::internal(error)),
        }
    }
    Err(api::internal(
        "MongoDB could not confirm the ticket window commit",
    ))
}

async fn pending_part(db: &Database, vehicle: &str) -> Result<Option<Part>, Error> {
    let state = db
        .collection::<Document>("ticket_split_state")
        .find_one(doc! {"_id": vehicle})
        .await
        .map_err(api::internal)?;
    let Some(id) = state.as_ref().and_then(|row| row.get_str("pending").ok()) else {
        return Ok(None);
    };
    let row = db
        .collection::<Document>("trips")
        .find_one(doc! {"trip_id": id, "ticket_split_status": "pending", "status": "detected"})
        .await
        .map_err(api::internal)?
        .ok_or_else(|| api::not_found("Pending ticket window disappeared"))?;
    Ok(Some(Part {
        id: row.get_object_id("_id").map_err(api::internal)?,
        trace: trace(row.get_str("gps_csv").map_err(api::internal)?)?,
        bookmarked: row.get_bool("bookmarked").unwrap_or(false),
        pending_entry: row.get("ticket_pending_entry").and_then(api::timestamp),
    }))
}

async fn run(
    price: &mut Pricing<'_>,
    session: &mut ClientSession,
) -> Result<(usize, usize), Error> {
    let mut carry = pending_part(price.db, price.vehicle).await?;
    let (mut committed, mut reviews) = (0, 0);
    while let Some(part) = next_part(price.db, price.vehicle, None).await? {
        let mut window = part.trace;
        let mut retired = vec![part.id];
        let mut bookmark = part.bookmarked;
        let mut pending_entry = None;
        if let Some(previous) = carry.take() {
            match continuation(&previous.trace, &window) {
                Some(suffix) if previous.trace.len() + suffix.len() <= MAX_POINTS => {
                    window = [previous.trace.as_slice(), suffix].concat();
                    retired.push(previous.id);
                    bookmark |= previous.bookmarked;
                    pending_entry = previous.pending_entry;
                }
                _ => {
                    let review = save_fields(price, &previous.trace, &[], None, "needs_review",
                        Some("The next GPS part is discontinuous or the ticket window reached its point limit"), previous.bookmarked)?;
                    write_window(
                        price.db,
                        session,
                        price.vehicle,
                        &[previous.id],
                        vec![review],
                        None,
                    )
                    .await?;
                    reviews += 1;
                }
            }
        }

        let priced = async {
            if window.len() > MAX_POINTS {
                return Ok::<_, Error>(None);
            }
            let mut body = price.price(&window).await?;
            let Ok(mut visits) = locate(&body, &window) else {
                return Ok(None);
            };
            let mut last = part.id;
            // A truncated track may omit its ticket toll. Look one part ahead before sealing the boundary.
            while visits.iter().all(|visit| visit.exit.is_some()) {
                let Some(next) = next_part(price.db, price.vehicle, Some(last)).await? else {
                    break;
                };
                let Some(suffix) = continuation(&window, &next.trace) else {
                    break;
                };
                let boundary = window.len();
                if boundary + suffix.len() > MAX_POINTS {
                    return Ok(None);
                }
                let joined = [window.as_slice(), suffix].concat();
                let joined_body = price.price(&joined).await?;
                let Ok(joined_visits) = locate(&joined_body, &joined) else {
                    retired.push(next.id);
                    bookmark |= next.bookmarked;
                    window = joined;
                    return Ok(None);
                };
                if !joined_visits.iter().any(|visit| {
                    visit.entry < boundary && visit.exit.is_none_or(|exit| exit >= boundary)
                }) {
                    break;
                }
                retired.push(next.id);
                bookmark |= next.bookmarked;
                last = next.id;
                window = joined;
                body = joined_body;
                visits = joined_visits;
            }
            if let Some(entry) = pending_entry {
                if !visits.iter().any(|visit| {
                    visit.ticket
                        && window[visit.entry].time.timestamp_millis() == entry.timestamp_millis()
                }) {
                    return Ok(None);
                }
            }
            Ok(Some((body, visits)))
        }
        .await?;

        let Some((body, visits)) = priced else {
            let review = save_fields(price, &window, &[], None, "needs_review",
                Some("Ticket evidence could not be located reliably or the window exceeded its point limit"), bookmark)?;
            write_window(
                price.db,
                session,
                price.vehicle,
                &retired,
                vec![review],
                None,
            )
            .await?;
            reviews += 1;
            continue;
        };
        if let Some(open) = visits.iter().find(|visit| visit.exit.is_none()) {
            let entry = window[open.entry].time;
            // Keep a GPS point before entry when possible. Never cut another visit across the prefix.
            let mut cut = open.entry.saturating_sub(1);
            for visit in visits.iter().rev() {
                if visit.entry < cut && visit.exit.is_none_or(|exit| exit >= cut) {
                    cut = visit.entry.saturating_sub(1);
                }
            }
            if cut < 2 {
                cut = 0;
            }
            let mut saved = Vec::new();
            if cut > 0 {
                let prefix: Vec<_> = visits
                    .into_iter()
                    .filter(|visit| visit.exit.is_some_and(|exit| exit < cut))
                    .collect();
                let (pricing, status, note) = if prefix.is_empty() {
                    reviews += 1;
                    (None, "needs_review", Some("The upstream route did not price this prefix independently"))
                } else {
                    committed += 1;
                    (Some((&body, false)), "complete", None)
                };
                saved.push(save_fields(
                    price,
                    &window[..cut],
                    &prefix,
                    pricing,
                    status,
                    note,
                    bookmark,
                )?);
            }
            let mut pending = save_fields(
                price,
                &window[cut..],
                &[],
                None,
                "pending",
                Some("Ticket exit is unverified"),
                bookmark,
            )?;
            pending.document.insert(
                "ticket_pending_entry",
                bson::DateTime::from_millis(entry.timestamp_millis()),
            );
            let pending_id = pending
                .document
                .get_str("trip_id")
                .map_err(api::internal)?
                .to_owned();
            saved.push(pending);
            write_window(
                price.db,
                session,
                price.vehicle,
                &retired,
                saved,
                Some(&pending_id),
            )
            .await?;
            carry = pending_part(price.db, price.vehicle).await?;
        } else {
            let saved = save_fields(
                price,
                &window,
                &visits,
                Some((&body, true)),
                "complete",
                None,
                bookmark,
            )?;
            write_window(
                price.db,
                session,
                price.vehicle,
                &retired,
                vec![saved],
                None,
            )
            .await?;
            committed += 1;
        }
    }
    Ok((committed, reviews))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_partial_ticket_window_can_only_use_the_selected_event_prices() {
        let event = json!({"tagCost": 8.0});
        let visits = [Visit { event: event.clone(), entry: 0, exit: Some(0), ticket: false }];
        let body = json!({"summary":{"currency":"USD"},"route":{"tolls":[event,{"tagCost":30}],
            "geometry":{"type":"LineString"},"costs":{"tag":50,"minimumTollCost":40}}});
        let partial = response_for_window(&body, &visits, false);
        let normalized = tolls::normalize(&partial, &doc! {"trip_id":"prefix"}, "test").unwrap();
        assert_eq!(normalized.totals.get_f64("toll_cost"), Ok(8.0));
        assert_eq!(normalized.totals["comparable_minimum_toll"], Bson::Null);
        assert!(partial["route"].get("geometry").is_none());
    }

    #[test]
    fn repeated_ticket_visits_to_the_same_road_match_in_order() {
        let points: Vec<_> = [40.0, 40.01, 40.02, 40.0, 40.01, 40.02]
            .iter()
            .enumerate()
            .map(|(i, lat)| Point {
                time: DateTime::from_timestamp(1_700_000_000 + i as i64 * 60, 0).unwrap(),
                position: [-74.0, *lat],
            })
            .collect();
        let visit = json!({"id":"same road", "type":"ticketSystem2",
            "start":{"latitude":40.0,"longitude":-74.0},"end":{"latitude":40.01,"longitude":-74.0}});
        let body = json!({"route":{"tolls":[visit.clone(), visit]}});
        let located = locate(&body, &points).unwrap();
        assert_eq!((located[0].entry, located[0].exit), (0, Some(1)));
        assert_eq!((located[1].entry, located[1].exit), (3, Some(4)));
    }

    #[test]
    fn a_position_jump_breaks_continuity_even_when_the_gap_is_short() {
        let a = Point {
            time: DateTime::from_timestamp(1_700_000_000, 0).unwrap(),
            position: [-74.0, 40.0],
        };
        let b = Point {
            time: DateTime::from_timestamp(1_700_000_060, 0).unwrap(),
            position: [-76.0, 40.0],
        };
        assert!(continuation(&[a], &[b]).is_none());
    }
}

pub async fn process(
    State(db): State<Database>,
    Json(input): Json<Input>,
) -> Result<Json<Value>, Error> {
    if input.vehicle_id.trim().is_empty()
        || input.vehicle_id.len() > 128
        || !(1..=100).contains(&input.max_calls)
    {
        return Err(api::bad(
            "Supply a vehicle ID and a max_calls budget between 1 and 100",
        ));
    }
    let _processing = api::PROCESSING.try_lock().map_err(|_| {
        (
            StatusCode::CONFLICT,
            "An import, trip detection, or toll job is running".into(),
        )
    })?;
    let topology = db
        .run_command(doc! {"hello": 1})
        .await
        .map_err(api::internal)?;
    if !topology.contains_key("setName") && topology.get_str("msg") != Ok("isdbgrid") {
        return Err((StatusCode::SERVICE_UNAVAILABLE, "Ticket-aware publication requires MongoDB transactions (replica set or sharded cluster)".into()));
    }
    let vehicle = input.vehicle_id.trim();
    let config = db
        .collection::<Document>("vehicles")
        .find_one(doc! {"vehicle_id": vehicle})
        .await
        .map_err(api::internal)?
        .ok_or_else(|| api::not_found("Vehicle does not exist"))?;
    let kind = crate::vehicle_settings::pricing_class(&config, None)
        .ok_or_else(|| api::bad("Vehicle needs a supported TollGuru class"))?;
    let (client, url) = tolls::client()?;
    let mut session = db.client().start_session().await.map_err(api::internal)?;
    let mut pricing = Pricing {
        db: &db,
        client,
        url,
        config,
        kind,
        vehicle,
        remaining: input.max_calls,
    };
    let result = run(&mut pricing, &mut session).await;
    let calls = input.max_calls - pricing.remaining;
    match result {
        Ok((committed, reviews)) => Ok(Json(
            json!({"vehicle_id": vehicle, "committed": committed, "needs_review": reviews,
            "pending": pending_part(&db, vehicle).await?.is_some(), "api_calls": calls, "status": "completed"}),
        )),
        Err((status, message))
            if matches!(
                status,
                StatusCode::TOO_MANY_REQUESTS | StatusCode::BAD_GATEWAY
            ) =>
        {
            Ok(Json(
                json!({"vehicle_id": vehicle, "api_calls": calls, "status": "paused", "reason": message}),
            ))
        }
        Err(error) => Err(error),
    }
}
