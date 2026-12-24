use axum::{
    extract::{Path, Query, State},
    http::header,
    response::{IntoResponse, Response},
    Json,
};
use futures::TryStreamExt;
use mongodb::{
    bson::{doc, Bson, Document},
    Database,
};
use serde::Deserialize;
use serde_json::{json, Value};

use crate::api::{self, Error};

#[derive(Default, Deserialize)]
pub struct Filters {
    #[serde(alias = "vehicle_id", alias = "vehicleId")]
    pub vehicle: Option<String>,
    pub from: Option<String>,
    pub to: Option<String>,
    pub status: Option<String>,
    pub page: Option<u32>,
    #[serde(alias = "pageSize")]
    pub limit: Option<u32>,
    pub sort: Option<String>,
    pub configuration: Option<bool>,
    pub charged: Option<bool>,
    pub bookmarked: Option<bool>,
    pub high_cost_cad: Option<f64>,
}

impl Filters {
    pub(crate) fn matches(&self) -> Result<Document, Error> {
        let mut filter = Document::new();
        if let Some(vehicle) = &self.vehicle {
            if vehicle.is_empty() || vehicle.len() > 128 {
                return Err(api::bad("Invalid vehicle ID"));
            }
            filter.insert("vehicle_id", vehicle);
        }
        let from = self.from.as_deref().map(api::day).transpose()?;
        let to = self.to.as_deref().map(api::day).transpose()?;
        if from.zip(to).is_some_and(|(from, to)| from > to) {
            return Err(api::bad("from must be on or before to"));
        }
        let mut range = Document::new();
        if let Some(day) = from {
            range.insert("$gte", day.to_string());
        }
        if let Some(day) = to {
            range.insert("$lte", day.to_string());
        }
        if !range.is_empty() {
            filter.insert("date", range);
        }
        Ok(filter)
    }

    pub(crate) fn pagination(&self) -> Result<(i64, i64, i32), Error> {
        let (page, limit) = (self.page.unwrap_or(1), self.limit.unwrap_or(50));
        if page == 0 || !(1..=200).contains(&limit) {
            return Err(api::bad(
                "page starts at 1 and limit must be between 1 and 200",
            ));
        }
        let sort = match self.sort.as_deref() {
            None | Some("desc") => -1,
            Some("asc") => 1,
            _ => return Err(api::bad("sort must be asc or desc")),
        };
        Ok((i64::from(page), i64::from(limit), sort))
    }

    fn trip_matches(&self) -> Result<Document, Error> {
        let mut filter = self.matches()?;
        if self.bookmarked == Some(true) {
            filter.insert("bookmarked", true);
        }
        if self.charged == Some(true) {
            filter.insert("$and", vec![doc! {"status": "completed", "$or": [
                {"toll_cost": {"$gt": 0}},
                {"cost_by_currency": {"$elemMatch": {"cost": {"$gt": 0}}}},
            ]}]);
        }
        Ok(filter)
    }
}

pub(crate) fn plain(value: Bson) -> Value {
    match value {
        Bson::DateTime(date) => api::timestamp(&Bson::DateTime(date)).map_or(Value::Null, |date| {
            json!(date.to_rfc3339_opts(chrono::SecondsFormat::Millis, true))
        }),
        Bson::ObjectId(id) => json!(id.to_hex()),
        Bson::Array(values) => Value::Array(values.into_iter().map(plain).collect()),
        Bson::Document(document) => Value::Object(
            document
                .into_iter()
                .map(|(key, value)| (key, plain(value)))
                .collect(),
        ),
        value => serde_json::to_value(value).unwrap_or(Value::Null),
    }
}

fn rows(document: &Document, key: &str) -> Value {
    plain(Bson::Array(
        document.get_array(key).cloned().unwrap_or_default(),
    ))
}

pub(crate) async fn aggregate(
    db: &Database,
    collection: &str,
    pipeline: Vec<Document>,
) -> Result<Vec<Document>, Error> {
    db.collection::<Document>(collection)
        .aggregate(pipeline)
        .await
        .map_err(api::internal)?
        .try_collect()
        .await
        .map_err(api::internal)
}

pub(crate) fn as_date(input: Bson) -> Document {
    doc! {"$convert": {"input": input, "to": "date", "onError": null, "onNull": null}}
}

pub(crate) fn trip_dates() -> Document {
    let start = as_date(doc! {"$ifNull": ["$start_time", "$start"]}.into());
    let end = as_date(doc! {"$ifNull": ["$end_time", "$end"]}.into());
    doc! {"$set": {
        "start_time": start.clone(),
        "end_time": end,
        "date": {"$ifNull": ["$date", {"$dateToString": {"format": "%Y-%m-%d", "date": start, "timezone": "UTC"}}]},
    }}
}

fn trip_list_projection() -> Document {
    doc! {"$project": {"_id": 0, "gps_csv": 0, "source_hash": 0, "request_hash": 0, "pricing_input_hash": 0, "route": 0, "route_geometry": 0, "toll_config_revision": 0}}
}

pub(crate) fn trip_scope(filter: Document) -> Vec<Document> {
    let mut indexed = filter.clone();
    if let Some(date) = indexed.remove("date") {
        indexed.insert("$or", vec![doc! {"date": date}, doc! {"date": Bson::Null}]);
    }
    vec![doc! {"$match": indexed}, doc! {"$project": {"gps_csv": 0, "route": 0, "route_geometry": 0}}, trip_dates(), doc! {"$match": filter}]
}

fn public_trip_fields() -> Document {
    doc! {"$set": {
        "bookmarked": {"$ifNull": ["$bookmarked", false]},
        "toll_count": {"$cond": [{"$eq": ["$status", "completed"]}, {"$ifNull": ["$toll_count", null]}, null]},
        "toll_cost": {"$cond": [{"$eq": ["$status", "completed"]}, {"$ifNull": ["$toll_cost", null]}, null]},
        "currency": {"$cond": [{"$eq": ["$status", "completed"]}, {"$ifNull": ["$currency", null]}, null]},
        "cost_by_currency": {"$cond": [{"$eq": ["$status", "completed"]}, "$cost_by_currency", "$$REMOVE"]},
        "toll_price_range": {"$cond": [{"$eq": ["$status", "completed"]}, "$toll_price_range", "$$REMOVE"]},
    }}
}

pub fn canonical_tolls() -> [Document; 3] {
    [
        doc! {"$lookup": {
            "from": "trips", "localField": "trip_id", "foreignField": "trip_id",
            "let": {"hash": "$request_hash"},
            "pipeline": [
                {"$match": {"status": "completed", "request_hash": {"$type": "string"},
                    "$expr": {"$eq": ["$request_hash", "$$hash"]}}},
                {"$project": {"_id": 1}},
            ],
            "as": "_trip"
        }},
        doc! {"$match": {"_trip.0": {"$exists": true}}},
        doc! {"$project": {"_id": 0, "_trip": 0, "request_hash": 0}},
    ]
}

fn costs_by(keys: &[&str]) -> Vec<Document> {
    let group: Document = keys
        .iter()
        .map(|key| (key.to_string(), format!("${key}").into()))
        .collect();
    let mut output: Document = keys
        .iter()
        .map(|key| (key.to_string(), format!("$_id.{key}").into()))
        .collect();
    output.extend(doc! {"_id": 0, "cost": 1});
    let sorting: Document = keys
        .iter()
        .map(|key| (key.to_string(), Bson::Int32(1)))
        .collect();
    vec![
        doc! {"$match": {"status": "completed"}},
        doc! {"$unwind": "$cost_by_currency"},
        doc! {"$set": {"currency": "$cost_by_currency.currency"}},
        doc! {"$group": {"_id": group, "cost": {"$sum": "$cost_by_currency.cost"}}},
        doc! {"$project": output},
        doc! {"$sort": sorting},
    ]
}

fn cost(breakdown: &Value) -> (Value, Value) {
    if breakdown.as_array().is_some_and(|rows| rows.len() == 1) {
        (
            breakdown[0]["cost"].clone(),
            breakdown[0]["currency"].clone(),
        )
    } else if breakdown.as_array().is_some_and(Vec::is_empty) {
        (json!(0.0), Value::Null)
    } else {
        (Value::Null, Value::Null)
    }
}

async fn page(
    db: &Database,
    collection: &str,
    mut pipeline: Vec<Document>,
    filters: &Filters,
    time: &str,
    id: &str,
    item_stages: Vec<Document>,
) -> Result<Json<Value>, Error> {
    let (page, limit, direction) = filters.pagination()?;
    let mut items = vec![doc! {"$sort": {time: direction, id: direction}},
        doc! {"$skip": (page - 1) * limit}, doc! {"$limit": limit}];
    items.extend(item_stages);
    pipeline.push(doc! {"$facet": {
        "items": items,
        "count": [{"$count": "total"}]
    }});
    let mut result = aggregate(db, collection, pipeline)
        .await?
        .pop()
        .unwrap_or_default();
    let mut items = rows(&result, "items");
    if collection == "trips" {
        for trip in items.as_array_mut().into_iter().flatten() {
            attach_trip_places(trip);
        }
    }
    let counts = rows(&result, "count");
    result.clear();
    Ok(Json(json!({"items": items, "page": page, "limit": limit,
        "total": counts[0]["total"].as_u64().unwrap_or_default()})))
}

async fn trip_list(db: Database, filters: Filters) -> Result<Json<Value>, Error> {
    let mut filter = filters.trip_matches()?;
    filter.insert(
        "status",
        match filters.status.as_deref() {
            None => Bson::Document(doc! {"$ne": "superseded"}),
            Some(value @ ("completed" | "detected" | "failed")) => Bson::String(value.into()),
            Some(_) => return Err(api::bad("Unknown trip status")),
        },
    );
    let mut items = crate::vehicle_settings::toll_staleness().to_vec();
    items.extend([
        public_trip_fields(),
        crate::pricing::projection(), crate::pricing::status(),
        doc! {"$lookup": {
            "from": "tolls", "localField": "trip_id", "foreignField": "trip_id",
            "let": {"hash": {"$cond": [{"$eq": ["$status", "completed"]}, "$request_hash", null]}},
            "pipeline": [
                {"$match": {"request_hash": {"$type": "string"}, "charge": {"$type": "number"},
                    "currency": {"$type": "string"}, "$expr": {"$eq": ["$request_hash", "$$hash"]}}},
                {"$group": {"_id": "$currency", "min": {"$min": "$charge"}, "max": {"$max": "$charge"}}},
                {"$sort": {"_id": 1}},
                {"$project": {"_id": 0, "currency": "$_id", "min": 1, "max": 1}},
            ],
            "as": "toll_charge_ranges",
        }},
        doc! {"$lookup": {
            "from": "trips", "localField": "trip_id", "foreignField": "trip_id", "as": "_endpoints",
            "pipeline": [{"$project": {
                "_id": 0,
                "_start_line": {"$arrayElemAt": [{"$split": [
                    {"$substrCP": [{"$ifNull": ["$gps_csv", ""]}, 0, 256]}, "\n"
                ]}, 1]},
                "_end_line": {"$let": {"vars": {"csv": {"$ifNull": ["$gps_csv", ""]}}, "in": {
                    "$arrayElemAt": [{"$split": [{"$trim": {"input": {"$substrCP": [
                        "$$csv", {"$max": [0, {"$subtract": [{"$strLenCP": "$$csv"}, 256]}]}, 256
                    ]}}}, "\n"]}, -1]
                }}},
            }}],
        }},
        doc! {"$set": {"_start_line": {"$arrayElemAt": ["$_endpoints._start_line", 0]},
            "_end_line": {"$arrayElemAt": ["$_endpoints._end_line", 0]}}},
        doc! {"$unset": "_endpoints"},
        trip_list_projection(),
    ]);
    page(
        &db,
        "trips",
        trip_scope(filter),
        &filters,
        "start_time",
        "trip_id",
        items,
    )
    .await
}

pub async fn trips(
    State(db): State<Database>,
    Query(filters): Query<Filters>,
) -> Result<Json<Value>, Error> {
    trip_list(db, filters).await
}

pub async fn vehicle_trips(
    State(db): State<Database>,
    Path(id): Path<String>,
    Query(mut filters): Query<Filters>,
) -> Result<Json<Value>, Error> {
    filters.vehicle = Some(id);
    trip_list(db, filters).await
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TripBookmark {
    bookmarked: bool,
}

pub async fn bookmark_trip(
    State(db): State<Database>,
    Path(id): Path<String>,
    Json(bookmark): Json<TripBookmark>,
) -> Result<Json<Value>, Error> {
    let result = db.collection::<Document>("trips").update_one(
        doc! {"trip_id": id, "status": {"$ne": "superseded"}},
        doc! {"$set": {"bookmarked": bookmark.bookmarked}},
    ).await.map_err(api::internal)?;
    if result.matched_count == 0 {
        return Err(api::not_found("Trip does not exist"));
    }
    Ok(Json(json!({"bookmarked": bookmark.bookmarked})))
}

pub async fn tolls(
    State(db): State<Database>,
    Query(filters): Query<Filters>,
) -> Result<Json<Value>, Error> {
    let mut pipeline = vec![doc! {"$match": filters.matches()?}];
    pipeline.extend(canonical_tolls());
    page(
        &db,
        "tolls",
        pipeline,
        &filters,
        "timestamp",
        "toll_id",
        vec![doc! {"$project": {"_id": 0}}],
    )
    .await
}

pub async fn toll(
    State(db): State<Database>,
    Path(id): Path<String>,
) -> Result<Json<Value>, Error> {
    let mut pipeline = vec![doc! {"$match": {"toll_id": id}}];
    pipeline.extend(canonical_tolls());
    aggregate(&db, "tolls", pipeline)
        .await?
        .pop()
        .map(|event| Json(plain(event.into())))
        .ok_or_else(|| api::not_found("Toll does not exist"))
}

pub async fn trip(
    State(db): State<Database>,
    Path(id): Path<String>,
) -> Result<Json<Value>, Error> {
    let mut stages = vec![doc! {"$match": {"trip_id": &id, "status": {"$ne": "superseded"}}},
        trip_dates(), public_trip_fields(), crate::pricing::projection(), crate::pricing::status(),
        doc! {"$project": {"_id": 0, "source_hash": 0}}];
    stages.extend(crate::vehicle_settings::toll_staleness());
    let mut trip = aggregate(&db, "trips", stages)
    .await?
    .pop()
    .ok_or_else(|| api::not_found("Trip does not exist"))?;
    trip.remove("toll_config_revision");
    let input_hash = trip.remove("pricing_input_hash");
    let tolls = if let Some(Bson::String(hash)) = trip.remove("request_hash").filter(|_| trip.get_str("status").ok() == Some("completed")) {
        let mut events = aggregate(
            &db,
            "tolls",
            vec![
                doc! {"$match": {"trip_id": &id, "request_hash": &hash}},
                doc! {"$sort": {"event_number": 1}},
                doc! {"$project": {"_id": 0, "request_hash": 0}},
            ],
        )
        .await?;
        if events.iter().any(|event| !event.contains_key("payment_rates")) {
            let cache_hash = input_hash.as_ref().and_then(Bson::as_str).unwrap_or(&hash);
            let cached = db.collection::<Document>("api_responses").find_one(doc! {"trip_id": &id, "request_hash": cache_hash})
                .projection(doc! {"response": 1}).await.map_err(api::internal)?;
            if let Some(body) = cached.as_ref().and_then(|row| row.get_str("response").ok()) {
                crate::trip_tolls::stored_payment_details(&trip, &hash, body, &mut events);
            }
        }
        events
    } else {
        vec![]
    };
    let stored_shape = trip.remove("route_geometry").as_ref().and_then(shape_coordinates)
        .or_else(|| shape_coordinates(trip.get_document("route").ok()?.get("geometry")?));
    if let Some(route) = trip.remove("route") {
        if let Some(polyline) = route.as_document().and_then(|route| route.get_str("polyline").ok()) {
            trip.insert("route", doc! {"polyline": polyline});
        }
    }
    let trace = trip.remove("gps_csv");
    let coordinates = match stored_shape.or_else(|| crate::trip_tolls::coordinates(trace.as_ref()?.as_str()?).ok()) {
        Some(points) => points,
        None => trip_gps(&db, &trip).await?,
    };
    let mut result = plain(trip.into());
    result["tolls"] = plain(Bson::Array(tolls.into_iter().map(Bson::Document).collect()));
    result["start_coordinates"] = json!(coordinates.first());
    result["end_coordinates"] = json!(coordinates.last());
    attach_trip_places(&mut result);
    result["route_geometry"] = if coordinates.is_empty() {
        Value::Null
    } else {
        json!({"type": "LineString", "coordinates": coordinates})
    };
    Ok(Json(result))
}

fn valid_position(lng: f64, lat: f64) -> Option<[f64; 2]> {
    ((-180.0..=180.0).contains(&lng) && (-90.0..=90.0).contains(&lat)).then_some([lng, lat])
}

fn attach_trip_places(trip: &mut Value) {
    let Some(trip) = trip.as_object_mut() else { return };
    for (line, coordinate, name) in [
        ("_start_line", "start_coordinates", "origin_name"),
        ("_end_line", "end_coordinates", "destination_name"),
    ] {
        let gps = trip.remove(line);
        let point = trip.get(coordinate).and_then(|value| {
            valid_position(value[0].as_f64()?, value[1].as_f64()?)
        }).or_else(|| {
            let mut fields = gps.as_ref()?.as_str()?.split(',');
            let lat = fields.next()?.parse().ok()?;
            let lng = fields.next()?.parse().ok()?;
            valid_position(lng, lat)
        });
        if let Some(point) = point {
            trip.insert(coordinate.to_owned(), json!(point));
            let has_name = trip.get(name).and_then(Value::as_str).is_some_and(|name| !name.trim().is_empty());
            if !has_name {
                if let Some(city) = crate::places::nearby_city(point) {
                    trip.insert(name.to_owned(), json!(city));
                }
            }
        }
    }
}

fn shape_coordinates(shape: &Bson) -> Option<Vec<[f64; 2]>> {
    let shape = shape.as_document()?;
    if shape.get_str("type").ok()? != "LineString" { return None; }
    let points: Vec<_> = shape.get_array("coordinates").ok()?.iter().map(|row| {
        let coords = row.as_array()?;
        valid_position(api::number(coords.first())?, api::number(coords.get(1))?)
    }).collect::<Option<_>>()?;
    (points.len() >= 2).then_some(points)
}

async fn trip_gps(db: &Database, trip: &Document) -> Result<Vec<[f64; 2]>, Error> {
    let (Ok(vehicle), Ok(start), Ok(end)) = (trip.get_str("vehicle_id"), trip.get_datetime("start_time"), trip.get_datetime("end_time")) else {
        return Ok(vec![]);
    };
    let interval = doc! {"$gte": *start, "$lte": *end};
    let rows = aggregate(db, "gps_points", vec![
        doc! {"$match": {"vehicle_id": vehicle, "$or": [{"timestamp_utc": &interval}, {"timestamp_utc": null}]}},
        doc! {"$project": {"latitude": 1, "longitude": 1, "time": {"$ifNull": ["$timestamp_utc", as_date("$timestamp".into())]}}},
        doc! {"$match": {"time": interval}}, doc! {"$sort": {"time": 1, "_id": 1}},
    ]).await?;
    let points: Vec<_> = rows.into_iter().filter_map(|row| valid_position(api::number(row.get("longitude"))?, api::number(row.get("latitude"))?)).collect();
    Ok(if points.len() >= 2 { points } else { vec![] })
}

pub async fn summary(
    State(db): State<Database>,
    Query(filters): Query<Filters>,
) -> Result<Json<Value>, Error> {
    let filter = filters.matches()?;
    let date_or_vehicle_filter = !filter.is_empty();
    let rollup = aggregate(&db, "trips", vec![
        doc! {"$match": {"status": {"$ne": "superseded"}}},
        trip_dates(),
        doc! {"$match": filter.clone()},
        doc! {"$facet": {
            "counts": [
                {"$match": {"status": {"$ne": "failed"}}},
                {"$group": {"_id": "$vehicle_id", "trips": {"$sum": 1}, "tolls": {"$sum": {
                    "$cond": [{"$eq": ["$status", "completed"]}, "$toll_count", 0]}}}},
                {"$group": {"_id": null, "trips": {"$sum": "$trips"}, "tolls": {"$sum": "$tolls"},
                    "vehicles": {"$sum": 1}}},
            ],
            "totals_by_currency": costs_by(&["currency"]),
            "pricing_scenarios": crate::pricing::rollup(Bson::Null),
            "priced_trip_count": [{"$match": {"status": "completed", "toll_cost": {"$type": "number"}}}, {"$count": "trips"}],
            "incomplete_pricing": [{"$match": {"status": "completed", "pricing_complete": false}}, {"$count": "trips"}],
            "cost_by_vehicle": costs_by(&["vehicle_id", "currency"]),
            "daily_cost_trend": costs_by(&["date", "currency"]),
            "recent_trips": [{"$sort": {"start_time": -1, "trip_id": -1}}, {"$limit": 10},
                crate::pricing::projection(), crate::pricing::status(), trip_list_projection()],
        }}
    ]).await?.pop().unwrap_or_default();
    let counts = rows(&rollup, "counts");
    let pricing_scenarios = crate::pricing::totals(rollup.get_array("pricing_scenarios").into_iter().flatten().filter_map(Bson::as_document));
    let breakdown = rows(&rollup, "totals_by_currency");
    let incomplete_pricing = rows(&rollup, "incomplete_pricing")[0]["trips"].as_u64().unwrap_or_default();
    let (mut cost, currency) = cost(&breakdown);
    if incomplete_pricing > 0 && breakdown.as_array().is_some_and(Vec::is_empty) {
        cost = Value::Null;
    }
    let mut recent_tolls = vec![doc! {"$match": filter}];
    recent_tolls.extend(canonical_tolls());
    recent_tolls.extend([
        doc! {"$sort": {"timestamp": -1, "toll_id": -1}},
        doc! {"$limit": 10},
    ]);
    let recent_tolls: Vec<_> = aggregate(&db, "tolls", recent_tolls)
        .await?
        .into_iter()
        .map(|row| plain(row.into()))
        .collect();
    let total_vehicles = if date_or_vehicle_filter {
        counts[0]["vehicles"].as_u64().unwrap_or_default()
    } else {
        db.collection::<Document>("vehicles")
            .count_documents(doc! {})
            .await
            .map_err(api::internal)?
    };
    Ok(Json(json!({
        "total_toll_cost": cost, "currency": currency, "totals_by_currency": breakdown,
        "pricing_scenarios": pricing_scenarios,
        "total_trips": counts[0]["trips"].as_u64().unwrap_or_default(),
        "total_tolls": counts[0]["tolls"].as_u64().unwrap_or_default(),
        "total_vehicles": total_vehicles,
        "priced_trip_count": rows(&rollup, "priced_trip_count")[0]["trips"].as_u64().unwrap_or_default(),
        "incomplete_pricing_trips": incomplete_pricing,
        "cost_by_vehicle": rows(&rollup, "cost_by_vehicle"),
        "daily_cost_trend": rows(&rollup, "daily_cost_trend"),
        "recent_trips": rows(&rollup, "recent_trips"),
        "recent_tolls": recent_tolls,
    })))
}

pub async fn headlines(
    State(db): State<Database>,
    Query(filters): Query<Filters>,
) -> Result<Json<Value>, Error> {
    let scope = filters.matches()?;
    let mut match_trips = scope.clone();
    match_trips.insert("status", doc! {"$ne": "superseded"});
    let mut pipeline = trip_scope(match_trips);
    pipeline.push(doc! {"$project": {"vehicle_id": 1, "status": 1, "distance_km": 1,
        "toll_count": 1, "toll_cost": 1, "currency": 1, "cost_by_currency": 1}});
    pipeline.push(doc! {"$facet": {
        "counts": [
            {"$group": {"_id": "$vehicle_id", "trips": {"$sum": 1}, "distance": {"$sum": "$distance_km"},
                "failed": {"$sum": {"$cond": [{"$eq": ["$status", "failed"]}, 1, 0]}},
                "tolls": {"$sum": {"$cond": [{"$eq": ["$status", "completed"]}, "$toll_count", 0]}},
                "toll_trips": {"$sum": {"$cond": [{"$and": [{"$eq": ["$status", "completed"]},
                    {"$gt": ["$toll_count", 0]}]}, 1, 0]}}}},
            {"$group": {"_id": null, "trips": {"$sum": "$trips"}, "distance": {"$sum": "$distance"},
                "failed": {"$sum": "$failed"}, "vehicles": {"$sum": 1},
                "tolls": {"$sum": "$tolls"}, "toll_trips": {"$sum": "$toll_trips"}}},
        ],
        "costs": [
            {"$match": {"status": "completed"}},
            {"$set": {"cost_by_currency": {"$ifNull": ["$cost_by_currency",
                {"$cond": [{"$and": [{"$isNumber": "$toll_cost"}, {"$eq": [{"$type": "$currency"}, "string"]}]},
                    [{"currency": "$currency", "cost": "$toll_cost"}], []]}]}}},
            {"$unwind": "$cost_by_currency"},
            {"$group": {"_id": "$cost_by_currency.currency", "cost": {"$sum": "$cost_by_currency.cost"}}},
            {"$project": {"_id": 0, "currency": "$_id", "cost": 1}},
            {"$sort": {"currency": 1}},
        ],
        "priced": [{"$match": {"status": "completed", "$or": [
            {"toll_cost": {"$type": "number"}}, {"cost_by_currency.0": {"$exists": true}}
        ]}}, {"$count": "trips"}],
    }});

    let cad = filters.high_cost_cad.unwrap_or(25.0 * 1.3978);
    if !cad.is_finite() || cad <= 0.0 {
        return Err(api::bad("Invalid CAD high toll threshold"));
    }
    let all_vehicles = scope.is_empty();
    let mut toll_scope = scope;
    toll_scope.insert("$or", vec![
        doc! {"currency": "USD", "charge": {"$gte": 25.0}},
        doc! {"currency": "CAD", "charge": {"$gte": cad}},
    ]);
    let mut high_tolls = vec![doc! {"$match": toll_scope}];
    high_tolls.extend(canonical_tolls());
    high_tolls.push(doc! {"$count": "total"});
    let vehicle_count = async {
        if all_vehicles {
            db.collection::<Document>("vehicles").count_documents(doc! {}).await
                .map(Some).map_err(api::internal)
        } else {
            Ok(None)
        }
    };
    let (mut rollup, high, vehicle_count) = tokio::try_join!(
        aggregate(&db, "trips", pipeline), aggregate(&db, "tolls", high_tolls), vehicle_count
    )?;
    let rollup = rollup.pop().unwrap_or_default();
    let counts = &rows(&rollup, "counts")[0];
    let breakdown = rows(&rollup, "costs");
    let (mut total, currency) = cost(&breakdown);
    if breakdown.as_array().is_some_and(Vec::is_empty)
        && counts["tolls"].as_u64().unwrap_or(0) > 0
        && rows(&rollup, "priced")[0]["trips"].as_u64().unwrap_or(0) == 0
    {
        total = Value::Null;
    }
    Ok(Json(json!({
        "total_toll_cost": total, "currency": currency, "totals_by_currency": breakdown,
        "total_trips": counts["trips"].as_u64().unwrap_or(0),
        "total_distance_km": counts["distance"].as_f64().unwrap_or(0.0),
        "total_tolls": counts["tolls"].as_u64().unwrap_or(0),
        "toll_trips": counts["toll_trips"].as_u64().unwrap_or(0),
        "failed_trips": counts["failed"].as_u64().unwrap_or(0),
        "total_vehicles": vehicle_count.unwrap_or_else(|| counts["vehicles"].as_u64().unwrap_or(0)),
        "high_cost_tolls": high.first().and_then(|row| api::number(row.get("total"))).unwrap_or(0.0),
    })))
}

pub async fn latest_reporting_date(State(db): State<Database>) -> Result<Json<Value>, Error> {
    let trips = db.collection::<Document>("trips");
    let indexed = async {
        trips.find_one(doc! {"status": {"$ne": "superseded"}, "date": {"$type": "string"}})
            .sort(doc! {"date": -1}).projection(doc! {"date": 1, "_id": 0})
            .await.map_err(api::internal)
    };
    let legacy = aggregate(&db, "trips", vec![
        doc! {"$match": {"status": {"$ne": "superseded"}, "date": null}},
        trip_dates(),
        doc! {"$group": {"_id": null, "date": {"$max": "$date"}}},
    ]);
    let (indexed, legacy) = tokio::try_join!(indexed, legacy)?;
    let latest = indexed.iter().chain(&legacy)
        .filter_map(|row| row.get_str("date").ok())
        .filter(|date| api::day(date).is_ok())
        .max();
    Ok(Json(json!({"latest_date": latest})))
}

async fn vehicle_rows(db: &Database, filters: Filters) -> Result<Vec<Value>, Error> {
    let mut filter = filters.matches()?;
    let vehicle = filter.remove("vehicle_id");
    let range = filter
        .remove("date")
        .map(|date| doc! {"date": date})
        .unwrap_or_default();
    let gps_date = as_date(Bson::String("$timestamp".into()));
    let documents = aggregate(db, "vehicles", vec![
        doc! {"$match": vehicle.map(|id| doc! {"vehicle_id": id}).unwrap_or_default()},
        doc! {"$sort": {"vehicle_id": 1}},
        doc! {"$lookup": {
            "from": "gps_points", "localField": "vehicle_id", "foreignField": "vehicle_id",
            "pipeline": [{"$group": {"_id": null, "last": {"$max": {"$ifNull": ["$timestamp_utc", gps_date]}}}}],
            "as": "_gps",
        }},
        doc! {"$lookup": {
            "from": "trips", "localField": "vehicle_id", "foreignField": "vehicle_id",
            "pipeline": [
                {"$match": {"status": {"$ne": "superseded"}}}, trip_dates(), {"$match": range},
                {"$facet": {"counts": [
                    {"$group": {"_id": null, "trip_count": {"$sum": 1}, "toll_count": {"$sum": {
                        "$cond": [{"$eq": ["$status", "completed"]}, "$toll_count", 0]}}}},
                ], "totals_by_currency": costs_by(&["currency"]), "latest_class": [
                    {"$match": {"vehicle_class": {"$type": "string"}}},
                    {"$sort": {"start_time": -1, "trip_id": -1}}, {"$limit": 1},
                    {"$project": {"_id": 0, "vehicle_class": 1}},
                ]}}
            ],
            "as": "_stats",
        }},
        doc! {"$project": {"_id": 0}},
    ]).await?;
    Ok(documents
        .into_iter()
        .map(|document| {
            let mut vehicle = plain(document.into());
            let stats = vehicle["_stats"][0].clone();
            let vehicle_type = ["vehicle_type", "type", "vehicle_class", "class"]
                .iter()
                .find_map(|field| vehicle[*field].as_str())
                .map(str::to_owned);
            let axles = ["axle_count", "axles", "number_of_axles"]
                .iter()
                .find_map(|field| {
                    let value = &vehicle[*field];
                    value
                        .as_u64()
                        .or_else(|| value.as_str()?.parse().ok())
                        .filter(|count| *count > 0)
                })
                .or_else(|| {
                    let kind = vehicle_type.as_ref()?.trim().to_ascii_lowercase();
                    let separator = kind.find(|character: char| !character.is_ascii_digit())?;
                    let (count, suffix) = kind.split_at(separator);
                    suffix
                        .trim_start_matches([' ', '-', '_'])
                        .starts_with("axle")
                        .then(|| count.parse().ok())
                        .flatten()
                });
            vehicle["vehicle_type"] = json!(vehicle_type);
            vehicle["axle_count"] = json!(axles);
            if vehicle["vehicle_class"].is_null() {
                vehicle["vehicle_class"] = stats["latest_class"][0]["vehicle_class"].clone();
            }
            let breakdown = stats["totals_by_currency"].clone();
            let breakdown = if breakdown.is_array() {
                breakdown
            } else {
                json!([])
            };
            let (cost, currency) = cost(&breakdown);
            vehicle["latest_gps_timestamp"] = vehicle["_gps"][0]["last"].clone();
            vehicle["trip_count"] = json!(stats["counts"][0]["trip_count"]
                .as_u64()
                .unwrap_or_default());
            vehicle["toll_count"] = json!(stats["counts"][0]["toll_count"]
                .as_u64()
                .unwrap_or_default());
            vehicle["total_toll_cost"] = cost;
            vehicle["currency"] = currency;
            vehicle["totals_by_currency"] = breakdown;
            let object = vehicle.as_object_mut().expect("MongoDB document");
            object.remove("_stats");
            object.remove("_gps");
            vehicle
        })
        .collect())
}

pub async fn vehicles(
    State(db): State<Database>,
    Query(filters): Query<Filters>,
) -> Result<Json<Value>, Error> {
    if filters.configuration == Some(true) {
        let mut filter = filters.matches()?;
        filter.remove("date");
        let rows = aggregate(&db, "vehicles", vec![doc! {"$match": filter}, doc! {"$sort": {"vehicle_id": 1}}, doc! {"$project": {"_id": 0, "toll_config_revision": 0}}]).await?;
        return Ok(Json(json!(rows.into_iter().map(config_value).collect::<Vec<_>>())));
    }
    Ok(Json(json!(vehicle_rows(&db, filters).await?)))
}

pub(crate) fn config_value(document: Document) -> Value {
    let class = crate::vehicle_settings::configured_class(&document);
    let mut value = plain(document.into());
    if let Some(kind) = ["vehicle_type", "type", "vehicle_class", "class"].iter().find_map(|key| value[*key].as_str()) {
        value["vehicle_type"] = json!(kind);
    }
    let axles = ["axle_count", "axles", "number_of_axles"].iter().find_map(|key| {
        value[*key].as_u64().or_else(|| value[*key].as_str()?.parse().ok()).filter(|count| *count > 0)
    }).or_else(|| class.and_then(|kind| crate::vehicle_settings::CLASSES.iter().find(|(label, _)| *label == kind).map(|(_, n)| *n as u64)));
    value["axle_count"] = json!(axles);
    if let Some(class) = class {
        value["tollguru_type"] = json!(class);
    }
    value
}

pub(crate) async fn vehicle_config(db: &Database, id: &str) -> Result<Value, Error> {
    Filters { vehicle: Some(id.into()), ..Filters::default() }.matches()?;
    let row = db.collection::<Document>("vehicles").find_one(doc! {"vehicle_id": id})
        .projection(doc! {"_id": 0, "toll_config_revision": 0}).await.map_err(api::internal)?
        .ok_or_else(|| api::not_found("Vehicle does not exist"))?;
    let gps = db.collection::<Document>("gps_points");
    let canonical = gps.find_one(doc! {"vehicle_id": id, "timestamp_utc": {"$type": "date"}})
        .sort(doc! {"timestamp_utc": -1}).projection(doc! {"timestamp_utc": 1});
    let legacy = aggregate(db, "gps_points", vec![doc! {"$match": {"vehicle_id": id, "timestamp_utc": null}},
        doc! {"$group": {"_id": null, "last": {"$max": as_date("$timestamp".into())}}}]);
    let (canonical, legacy) = tokio::try_join!(async { canonical.await.map_err(api::internal) }, legacy)?;
    let latest = [canonical.as_ref().and_then(|row| row.get("timestamp_utc")), legacy.first().and_then(|row| row.get("last"))]
        .into_iter().flatten().filter_map(api::timestamp).max();
    let mut value = config_value(row);
    value["latest_gps_timestamp"] = json!(latest.map(|time| time.to_rfc3339_opts(chrono::SecondsFormat::Millis, true)));
    Ok(value)
}

pub async fn vehicle(
    State(db): State<Database>,
    Path(id): Path<String>,
    Query(mut filters): Query<Filters>,
) -> Result<Json<Value>, Error> {
    if filters.configuration == Some(true) {
        return Ok(Json(vehicle_config(&db, &id).await?));
    }
    filters.vehicle = Some(id);
    vehicle_rows(&db, filters)
        .await?
        .pop()
        .map(Json)
        .ok_or_else(|| api::not_found("Vehicle does not exist"))
}

pub async fn reports(
    State(db): State<Database>,
    Query(filters): Query<Filters>,
) -> Result<Json<Value>, Error> {
    page(
        &db,
        "import_reports",
        vec![],
        &filters,
        "created_at",
        "_id",
        vec![doc! {"$project": {"_id": 0}}],
    )
    .await
}

pub async fn status(State(db): State<Database>) -> Result<Json<Value>, Error> {
    let result = aggregate(&db, "trips", vec![
        doc! {"$match": {"status": {"$ne": "superseded"}}},
        doc! {"$group": {"_id": "$status", "count": {"$sum": 1}, "last": {"$max": "$updated_at"}}},
    ]).await?;
    let counts = |status| {
        result
            .iter()
            .find(|row| row.get_str("_id").ok() == Some(status))
            .and_then(|row| api::number(row.get("count")))
            .unwrap_or_default() as u64
    };
    let last = result
        .iter()
        .filter_map(|row| row.get_datetime("last").ok())
        .max()
        .copied();
    let vehicles_processed = db
        .collection::<Document>("trips")
        .distinct("vehicle_id", doc! {"status": {"$ne": "superseded"}})
        .await
        .map_err(api::internal)?
        .len();
    let detected: u64 = result
        .iter()
        .filter_map(|row| api::number(row.get("count")))
        .map(|n| n as u64)
        .sum();
    Ok(Json(json!({
        "vehicles_processed": vehicles_processed,
        "trips_detected": detected,
        "completed_trips": counts("completed"),
        "pending_trips": counts("detected"),
        "failed_trips": counts("failed"),
        "last_processed_at": last.map(|date| plain(Bson::DateTime(date))),
    })))
}

pub(crate) fn csv_response(
    file: &str,
    columns: &[(&str, &str)],
    documents: Vec<Document>,
) -> Result<Response, Error> {
    let mut writer = csv::Writer::from_writer(Vec::new());
    writer
        .write_record(columns.iter().map(|(header, _)| *header))
        .map_err(api::internal)?;
    for row in documents {
        writer
            .write_record(columns.iter().map(|(_, field)| {
                match row.get(field).cloned().map(plain).unwrap_or_default() {
                    Value::String(text) => text,
                    Value::Null => String::new(),
                    other => other.to_string(),
                }
            }))
            .map_err(api::internal)?;
    }
    let bytes = writer.into_inner().map_err(api::internal)?;
    Ok((
        [
            (header::CONTENT_TYPE, "text/csv; charset=utf-8".to_owned()),
            (
                header::CONTENT_DISPOSITION,
                format!("attachment; filename=\"{file}\""),
            ),
        ],
        bytes,
    )
        .into_response())
}

pub async fn export_trips(
    State(db): State<Database>,
    Query(filters): Query<Filters>,
) -> Result<Response, Error> {
    let documents = aggregate(
        &db,
        "trips",
        vec![
            doc! {"$match": {"status": "completed"}},
            trip_dates(),
            doc! {"$match": filters.trip_matches()?},
            crate::pricing::projection(), crate::pricing::status(),
            doc! {"$sort": {"vehicle_id": 1, "start_time": 1, "trip_id": 1}},
            trip_list_projection(),
        ],
    )
    .await?;
    csv_response(
        "trips.csv",
        &[
            ("trip_id", "trip_id"),
            ("vehicle_id", "vehicle_id"),
            ("start_time", "start_time"),
            ("end_time", "end_time"),
            ("distance_km", "distance_km"),
            ("toll_count", "toll_count"),
            ("toll_cost", "toll_cost"),
            ("currency", "currency"),
            ("priced_vehicle_type", "priced_vehicle_type"),
            ("pricing_complete", "pricing_complete"),
            ("pricing_source", "pricing_source"),
            ("pricing_status", "pricing_status"),
            ("minimum_toll_cost", "minimum_toll_cost"),
            ("maximum_toll_cost", "maximum_toll_cost"),
            ("minimum_with_express", "minimum_with_express"),
            ("maximum_with_express", "maximum_with_express"),
            ("comparable_minimum_toll", "comparable_minimum_toll"),
            ("express_lane_toll", "express_lane_toll"),
            ("comparable_minimum_with_express", "comparable_minimum_with_express"),
        ],
        documents,
    )
}

pub async fn export_tolls(
    State(db): State<Database>,
    Query(filters): Query<Filters>,
) -> Result<Response, Error> {
    let mut pipeline = vec![doc! {"$match": filters.matches()?}];
    pipeline.extend(canonical_tolls());
    pipeline.push(doc! {"$sort": {"vehicle_id": 1, "trip_id": 1, "event_number": 1}});
    csv_response(
        "tolls.csv",
        &[
            ("vehicle_id", "vehicle_id"),
            ("trip_id", "trip_id"),
            ("toll_name", "toll_name"),
            ("road", "road"),
            ("toll_type", "toll_type"),
            ("entry_name", "entry_name"),
            ("exit_name", "exit_name"),
            ("time", "timestamp"),
            ("cost", "charge"),
            ("currency", "currency"),
        ],
        aggregate(&db, "tolls", pipeline).await?,
    )
}

pub async fn export_daily(
    State(db): State<Database>,
    Query(filters): Query<Filters>,
) -> Result<Response, Error> {
    let documents = aggregate(&db, "trips", vec![
        doc! {"$match": {"status": "completed"}}, trip_dates(), doc! {"$match": filters.matches()?},
        doc! {"$unwind": {"path": "$cost_by_currency", "preserveNullAndEmptyArrays": true}},
        doc! {"$group": {
            "_id": {"vehicle_id": "$vehicle_id", "date": "$date", "currency": "$cost_by_currency.currency"},
            "trips": {"$sum": 1}, "toll_count": {"$sum": "$cost_by_currency.toll_count"},
            "total_cost": {"$sum": "$cost_by_currency.cost"}
        }},
        doc! {"$project": {"_id": 0, "vehicle_id": "$_id.vehicle_id", "date": "$_id.date", "currency": "$_id.currency",
            "trips": 1, "toll_count": 1, "total_cost": 1}},
        doc! {"$sort": {"vehicle_id": 1, "date": 1, "currency": 1}},
    ]).await?;
    csv_response(
        "daily_summary.csv",
        &[
            ("vehicle_id", "vehicle_id"),
            ("date", "date"),
            ("trips", "trips"),
            ("toll_count", "toll_count"),
            ("total_cost", "total_cost"),
            ("currency", "currency"),
        ],
        documents,
    )
}
