use crate::api::{bad, day, internal, midnight, not_found, number, timestamp, Error};
use axum::{
    extract::{Path, Query, State},
    http::header,
    response::IntoResponse,
    routing::get,
    Json, Router,
};
use futures::TryStreamExt;
use mongodb::{
    bson::{doc, Bson, Document},
    Database,
};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};

#[path = "tollmatch_insights.rs"]
mod insights;

const INVOICES: &str = "tollmatch_reconciliation";
const RUNS: &str = "tollmatch_pipeline_runs";
const TRIPS: &str = "tollmatch_trips";
const QUALITY: &str = "tollmatch_quality_logs";
const GAPS: &str = "tollmatch_gps_gaps";
const EVENTS: &str = "tollmatch_toll_events";
const UNBILLED: &str = "tollmatch_unbilled_tolls";
const MISMATCHES: [&str; 13] = [
    "Duplicate",
    "Misread",
    "Max Toll",
    "Unmatched",
    "Unassigned",
    "Non Optimal Tag",
    "Plate Overcharge",
    "Toll Overpaid",
    "Violation",
    "Off-policy Toll",
    "Express Lane Overcharge",
    "Misclassification",
    "Potential Misuse",
];

pub fn routes() -> Router<Database> {
    Router::new()
        .route("/tollmatch/fleets", get(runs))
        .route("/fleet/{id}/summary", get(summary))
        .route("/fleet/{id}/insights", get(insights::overview))
        .route("/fleet/{id}/match-types", get(insights::units_by_type))
        .route("/fleet/{id}/plazas", get(insights::plazas))
        .route("/fleet/{id}/mismatches", get(mismatches))
        .route("/fleet/{id}/reconciliation", get(reconciliation))
        .route("/fleet/{id}/reconciliation.csv", get(export))
        .route("/fleet/{id}/units", get(units))
        .route("/fleet/{id}/units/{unit}/trips", get(unit_trips))
        .route("/fleet/{id}/trips/{trip}", get(trip))
        .route("/fleet/{id}/quality", get(quality))
        .route("/fleet/{id}/unbilled", get(unbilled))
}

#[derive(Default, Deserialize)]
struct Filters {
    from: Option<String>,
    to: Option<String>,
    status: Option<String>,
    unit: Option<String>,
    sort: Option<String>,
    direction: Option<String>,
    page: Option<u32>,
    limit: Option<u32>,
    match_types: Option<String>,
    unassigned: Option<bool>,
    search: Option<String>,
}

impl Filters {
    fn range(&self) -> Result<Document, Error> {
        let from = self.from.as_deref().map(day).transpose()?;
        let to = self.to.as_deref().map(day).transpose()?;
        if matches!((from, to), (Some(a), Some(b)) if a > b) {
            return Err(bad("From date must be on or before To date"));
        }
        let mut range = doc! {};
        if let Some(from) = from {
            range.insert("$gte", midnight(from));
        }
        if let Some(to) = to {
            range.insert(
                "$lt",
                midnight(to.succ_opt().ok_or_else(|| bad("Invalid end date"))?),
            );
        }
        Ok(range)
    }

    fn invoice_filter(&self, id: &str) -> Result<Document, Error> {
        let mut filter = doc! {"run_id": id};
        let range = self.range()?;
        if !range.is_empty() {
            filter.insert("toll_timestamp", range);
        }
        if let Some(unit) = &self.unit {
            filter.insert("unit_id", unit);
        } else if self.unassigned == Some(true) {
            filter.insert("unit_id", Bson::Null);
        }
        if let Some(status) = &self.status {
            if !MISMATCHES.contains(&status.as_str())
                && !["Matched", "No GPS", "Review", "Refund"].contains(&status.as_str())
            {
                return Err(bad("Unknown reconciliation status"));
            }
            filter.insert("status", status);
        }
        Ok(filter)
    }

    fn pagination(&self) -> (u32, u32, u64) {
        let page = self.page.unwrap_or(1).max(1);
        let limit = self.limit.unwrap_or(50).clamp(1, 200);
        (page, limit, u64::from(page - 1) * u64::from(limit))
    }
}

fn database(db: &Database) -> Database {
    let name = std::env::var("TOLLMATCH_DB").unwrap_or_else(|_| "tollmatch".into());
    db.client().database(&name)
}

fn json_value(value: Bson) -> Value {
    match value {
        Bson::Decimal128(value) => json!(value.to_string()),
        Bson::DateTime(value) => {
            json!(timestamp(&Bson::DateTime(value)).map(|date| date.to_rfc3339()))
        }
        Bson::Array(values) => Value::Array(values.into_iter().map(json_value).collect()),
        Bson::Document(values) => Value::Object(
            values
                .into_iter()
                .filter(|(key, _)| key != "_id")
                .map(|(key, value)| (key, json_value(value)))
                .collect(),
        ),
        other => other.into_relaxed_extjson(),
    }
}

fn json_doc(document: Document) -> Value {
    json_value(Bson::Document(document))
}

async fn run(db: &Database, id: &str) -> Result<Document, Error> {
    db.collection::<Document>(RUNS)
        .find_one(doc! {"run_id": id})
        .await
        .map_err(internal)?
        .ok_or_else(|| not_found("TollMatch run not found"))
}

async fn runs(
    State(db): State<Database>,
    Query(filters): Query<Filters>,
) -> Result<Json<Value>, Error> {
    let db = database(&db);
    let (page, limit, skip) = filters.pagination();
    let collection = db.collection::<Document>(RUNS);
    let items: Vec<Document> = collection
        .find(doc! {})
        .sort(doc! {"started_at": -1, "_id": -1})
        .skip(skip)
        .limit(i64::from(limit))
        .await
        .map_err(internal)?
        .try_collect()
        .await
        .map_err(internal)?;
    let total = collection
        .count_documents(doc! {})
        .await
        .map_err(internal)?;
    Ok(Json(
        json!({"items": items.into_iter().map(json_doc).collect::<Vec<_>>(), "page":page,"limit":limit,"total":total}),
    ))
}

async fn paged(
    db: &Database,
    collection: &str,
    filter: Document,
    sort: Document,
    filters: &Filters,
) -> Result<Json<Value>, Error> {
    let collection = db.collection::<Document>(collection);
    let (page, limit, skip) = filters.pagination();
    let total = collection
        .count_documents(filter.clone())
        .await
        .map_err(internal)?;
    let items: Vec<Document> = collection
        .find(filter)
        .sort(sort)
        .skip(skip)
        .limit(i64::from(limit))
        .await
        .map_err(internal)?
        .try_collect()
        .await
        .map_err(internal)?;
    Ok(Json(
        json!({"items": items.into_iter().map(json_doc).collect::<Vec<_>>(), "page":page,"limit":limit,"total":total}),
    ))
}

fn sums(key: Bson) -> Document {
    let is_mismatch = doc! {"$in": ["$status", MISMATCHES.to_vec()]};
    doc! {"$group": {
        "_id": key, "invoice_count": {"$sum": 1},
        "billed": {"$sum": {"$toDecimal":"$billed_amount"}},
        "matched": {"$sum": {"$cond": [{"$eq":["$status","Matched"]},1,0]}},
        "no_gps": {"$sum": {"$cond": [{"$eq":["$status","No GPS"]},1,0]}},
        "mismatch_count": {"$sum": {"$cond": [is_mismatch.clone(),1,0]}},
        "mismatch_amount": {"$sum": {"$cond": [is_mismatch,{"$toDecimal":"$delta"},0]}},
        "unassigned_amount": {"$sum": {"$cond": [{"$eq":["$status","Unassigned"]},{"$toDecimal":"$billed_amount"},0]}}
    }}
}

async fn summary(
    State(db): State<Database>,
    Path(id): Path<String>,
    Query(filters): Query<Filters>,
) -> Result<Json<Value>, Error> {
    let db = database(&db);
    let run = run(&db, &id).await?;
    let filter = filters.invoice_filter(&id)?;
    let grouped: Vec<Document> = db.collection::<Document>(INVOICES)
        .aggregate([doc! {"$match": filter}, doc! {"$facet": {
            "totals": [sums(Bson::Null)],
            "statuses": [{"$group": {"_id":"$status","count":{"$sum":1}}}, {"$sort":{"count":-1,"_id":1}}]
        }}]).await.map_err(internal)?.try_collect().await.map_err(internal)?;
    let result = grouped.into_iter().next().unwrap_or_default();
    let totals = result
        .get_array("totals")
        .ok()
        .and_then(|values| values.first())
        .cloned();
    let statuses: Vec<Value> = result.get_array("statuses").into_iter().flatten().filter_map(Bson::as_document)
        .map(|item| json!({"status":item.get_str("_id").unwrap_or(""),"count":item.get("count").cloned().map(json_value)})).collect();
    let top = statuses.iter().find(|entry| {
        entry["status"]
            .as_str()
            .is_some_and(|value| MISMATCHES.contains(&value))
    });
    Ok(Json(
        json!({"run":json_doc(run),"totals":totals.map(json_value),"statuses":statuses,"top_type":top.map(|value| &value["status"])}),
    ))
}

fn invoice_sort(filters: &Filters) -> Result<Document, Error> {
    let field = match filters.sort.as_deref() {
        None | Some("date") => "toll_timestamp",
        Some("type") => "status",
        Some("amount") => "billed_amount",
        Some("unit") => "unit_id",
        _ => return Err(bad("Unknown sort field")),
    };
    let order = if filters.direction.as_deref() == Some("asc") {
        1
    } else {
        -1
    };
    Ok(doc! {(field):order,"source_index":1,"_id":1})
}

async fn mismatches(
    State(db): State<Database>,
    Path(id): Path<String>,
    Query(filters): Query<Filters>,
) -> Result<Json<Value>, Error> {
    let db = database(&db);
    run(&db, &id).await?;
    insights::invoice_page(&db, &id, &filters, true).await
}

async fn reconciliation(
    State(db): State<Database>,
    Path(id): Path<String>,
    Query(filters): Query<Filters>,
) -> Result<Json<Value>, Error> {
    let db = database(&db);
    run(&db, &id).await?;
    insights::invoice_page(&db, &id, &filters, false).await
}

async fn add_invoice_trip_context(
    db: &Database,
    run_id: &str,
    invoices: &mut [Document],
) -> Result<(), Error> {
    let units: HashSet<_> = invoices.iter()
        .filter(|row| row.get_str("matched_trip_id").is_err() && date(row, "toll_timestamp").is_some())
        .filter_map(|row| row.get_str("unit_id").ok().map(str::to_owned))
        .collect();
    if units.is_empty() {
        return Ok(());
    }
    let mut cursor = db.collection::<Document>(TRIPS)
        .find(doc! {"run_id":run_id,"vehicle_id":{"$in":units.into_iter().collect::<Vec<_>>()}})
        .projection(doc! {"_id":0,"vehicle_id":1,"trip_id":1,"start":1,"end":1})
        .await.map_err(internal)?;
    let mut by_unit = HashMap::<String, Vec<_>>::new();
    while let Some(trip) = cursor.try_next().await.map_err(internal)? {
        if let (Ok(unit), Ok(id), Some(start), Some(end)) = (
            trip.get_str("vehicle_id"), trip.get_str("trip_id"), date(&trip, "start"), date(&trip, "end"),
        ) {
            by_unit.entry(unit.to_owned()).or_default().push((id.to_owned(), start, end));
        }
    }
    for row in invoices.iter_mut().filter(|row| row.get_str("matched_trip_id").is_err()) {
        let (Ok(unit), Some(time)) = (row.get_str("unit_id"), date(row, "toll_timestamp")) else {
            continue;
        };
        let mut covering = by_unit.get(unit).into_iter().flatten().filter(|(_, start, end)| *start <= time && time <= *end);
        if let Some((first, _, _)) = covering.next() {
            if covering.next().is_some() {
                row.insert("trip_context_ambiguous", true);
            } else {
                row.insert("covering_trip_id", first.clone());
            }
        }
    }
    Ok(())
}

async fn export(
    State(db): State<Database>,
    Path(id): Path<String>,
    Query(filters): Query<Filters>,
) -> Result<impl IntoResponse, Error> {
    let db = database(&db);
    run(&db, &id).await?;
    let columns = [
        "run_id",
        "transaction_id",
        "unit_id",
        "tag_no",
        "agency",
        "toll_timestamp",
        "posting_date",
        "entry_plaza",
        "exit_plaza",
        "billed_amount",
        "calculated_amount",
        "delta",
        "status",
        "match_type",
        "invoice_payment_method",
        "tag_rate",
        "plate_rate",
        "matched_trip_id",
        "matched_toll_event_id",
        "matched_plaza",
        "match_time_difference_seconds",
        "gps_confirmed",
        "gps_distance_meters",
        "expected_rate",
        "plaza_evidence",
        "default_vehicle_class",
        "vehicle_type_source",
        "duplicate_candidate_event_id",
        "duplicate_of_transaction_id",
        "match_reason_code",
        "match_reason",
        "subtype",
        "reason_code",
        "confidence",
        "disputable",
        "billing_method_assumed",
        "class_used",
        "class_source",
        "inferred_class",
        "class_vote_scope",
        "trip_class_votes",
        "unit_class_votes",
        "plaza_map_id",
        "plaza_map_unverified",
    ];
    let mut stages = vec![doc! {"$match":filters.invoice_filter(&id)?}];
    insights::append_match_type_filter(&mut stages, &filters)?;
    stages.extend([
        doc! {"$sort":{"source_index":1,"_id":1}},
        doc! {"$set":{"match_type":"$_type"}},
    ]);
    let mut cursor = db
        .collection::<Document>(INVOICES)
        .aggregate(stages)
        .await
        .map_err(internal)?;
    let mut writer = csv::Writer::from_writer(Vec::new());
    writer.write_record(columns).map_err(internal)?;
    while let Some(row) = cursor.try_next().await.map_err(internal)? {
        let record = columns
            .iter()
            .map(|column| match row.get(*column).cloned().map(json_value) {
                None | Some(Value::Null) => String::new(),
                Some(Value::String(value)) => value,
                Some(value) => value.to_string(),
            });
        writer.write_record(record).map_err(internal)?;
    }
    Ok((
        [
            (header::CONTENT_TYPE, "text/csv; charset=utf-8"),
            (
                header::CONTENT_DISPOSITION,
                "attachment; filename=tollmatch-reconciliation.csv",
            ),
        ],
        writer.into_inner().map_err(internal)?,
    ))
}

async fn units(
    State(db): State<Database>,
    Path(id): Path<String>,
    Query(filters): Query<Filters>,
) -> Result<Json<Value>, Error> {
    let db = database(&db);
    run(&db, &id).await?;
    let (page, limit, skip) = filters.pagination();
    let mut trip_filter = doc! {"run_id":&id};
    add_trip_overlap(&mut trip_filter, &filters.range()?);
    if let Some(unit) = &filters.unit {
        trip_filter.insert("vehicle_id", unit);
    }
    let rows: Vec<Document> = db.collection::<Document>(INVOICES).aggregate([
        doc! {"$match":filters.invoice_filter(&id)?},
        sums(Bson::String("$unit_id".into())),
        doc! {"$unionWith":{"coll":TRIPS,"pipeline":[
            {"$match":trip_filter},{"$group":{"_id":"$vehicle_id","trip_count":{"$sum":1}}}
        ]}},
        doc! {"$group":{"_id":"$_id","trip_count":{"$sum":"$trip_count"},"invoice_count":{"$sum":"$invoice_count"},
            "billed":{"$sum":"$billed"},"matched":{"$sum":"$matched"},"no_gps":{"$sum":"$no_gps"},
            "mismatch_count":{"$sum":"$mismatch_count"},"mismatch_amount":{"$sum":"$mismatch_amount"},
            "unassigned_amount":{"$sum":"$unassigned_amount"}}},
        doc! {"$sort":{"billed":-1,"_id":1}},
        doc! {"$project":{"_id":0,"unit_id":"$_id","trip_count":1,"invoice_count":1,"billed":1,"matched":1,"no_gps":1,"mismatch_count":1,"mismatch_amount":1,"unassigned_amount":1}},
        doc! {"$facet":{"items":[{"$skip":skip as i64},{"$limit":i64::from(limit)}],"counts":[{"$count":"total"}]}},
    ]).await.map_err(internal)?.try_collect().await.map_err(internal)?;
    let row = rows.into_iter().next().unwrap_or_default();
    let total = row
        .get_array("counts")
        .ok()
        .and_then(|values| values.first())
        .and_then(Bson::as_document)
        .and_then(|row| row.get("total"))
        .cloned()
        .map(json_value)
        .unwrap_or(json!(0));
    Ok(Json(
        json!({"items":row.get_array("items").ok().cloned().map(Bson::Array).map(json_value).unwrap_or(json!([])),"total":total,"page":page,"limit":limit}),
    ))
}

fn add_trip_overlap(filter: &mut Document, range: &Document) {
    let mut expressions = vec![];
    if let Some(from) = range.get("$gte") {
        expressions.push(doc! {"$gte":[{"$toDate":"$end"},from]});
    }
    if let Some(to) = range.get("$lt") {
        expressions.push(doc! {"$lt":[{"$toDate":"$start"},to]});
    }
    if !expressions.is_empty() {
        filter.insert("$expr", doc! {"$and": expressions});
    }
}

async fn unit_trips(
    State(db): State<Database>,
    Path((id, unit)): Path<(String, String)>,
    Query(filters): Query<Filters>,
) -> Result<Json<Value>, Error> {
    let db = database(&db);
    run(&db, &id).await?;
    let mut trip_filter = doc! {"run_id":&id,"vehicle_id":&unit};
    add_trip_overlap(&mut trip_filter, &filters.range()?);
    let mut invoice_filter = filters.invoice_filter(&id)?;
    invoice_filter.insert("unit_id", &unit);
    let collection = db.collection::<Document>(TRIPS);
    let (page, limit, skip) = filters.pagination();
    let total = collection
        .count_documents(trip_filter.clone())
        .await
        .map_err(internal)?;
    let items: Vec<Document> = collection.aggregate([
        doc! {"$match":trip_filter},
        doc! {"$sort":{"start":1,"_id":1}},
        doc! {"$skip":skip as i64},
        doc! {"$limit":i64::from(limit)},
        doc! {"$lookup":{"from":INVOICES,"localField":"trip_id","foreignField":"matched_trip_id","pipeline":[
            {"$match":invoice_filter}, sums(Bson::Null)
        ],"as":"reconciliation"}},
        doc! {"$set":{"reconciliation":{"$first":"$reconciliation"}}},
    ]).await.map_err(internal)?.try_collect().await.map_err(internal)?;
    Ok(Json(
        json!({"items":items.into_iter().map(json_doc).collect::<Vec<_>>(),"total":total,"page":page,"limit":limit}),
    ))
}

async fn quality(
    State(db): State<Database>,
    Path(id): Path<String>,
    Query(filters): Query<Filters>,
) -> Result<Json<Value>, Error> {
    let db = database(&db);
    run(&db, &id).await?;
    let range = filters.range()?;
    let mut pipeline = vec![doc! {"$match":{"run_id":&id}}];
    if !range.is_empty() {
        pipeline.extend([
            doc! {"$set":{"invoice_record_id":{"$ifNull":["$source_record_id",{"$arrayElemAt":[{"$split":["$record_id",":"]},2]},"$record_id"]}}},
            doc! {"$lookup":{"from":INVOICES,"localField":"invoice_record_id","foreignField":"record_id","pipeline":[{"$match":{"run_id":&id}},{"$project":{"toll_timestamp":1}}],"as":"invoice"}},
            doc! {"$set":{"quality_trip_id":{"$ifNull":["$trip_id","$invoice_record_id"]}}},
            doc! {"$lookup":{"from":TRIPS,"localField":"quality_trip_id","foreignField":"trip_id","pipeline":[{"$match":{"run_id":&id}},{"$project":{"start":1}}],"as":"trip"}},
            doc! {"$set":{"source_date":{"$convert":{"input":{"$ifNull":["$toll_timestamp",{"$first":"$invoice.toll_timestamp"},"$gps_timestamp",{"$first":"$trip.start"}]},"to":"date","onError":null}}}},
            doc! {"$match":{"source_date":range}},
            doc! {"$unset":["invoice","trip","invoice_record_id","quality_trip_id"]},
        ]);
    }
    let (page, limit, skip) = filters.pagination();
    pipeline.push(doc! {"$facet":{
        "items":[{"$sort":{"processing_timestamp":-1,"_id":1}},{"$skip":skip as i64},{"$limit":i64::from(limit)}],
        "counts":[{"$group":{"_id":"$issue_type","count":{"$sum":1}}},{"$sort":{"count":-1,"_id":1}}],
        "total":[{"$count":"count"}]
    }});
    let rows: Vec<Document> = db
        .collection::<Document>(QUALITY)
        .aggregate(pipeline)
        .await
        .map_err(internal)?
        .try_collect()
        .await
        .map_err(internal)?;
    let row = rows.into_iter().next().unwrap_or_default();
    let counts: Vec<Value> = row.get_array("counts").into_iter().flatten().filter_map(Bson::as_document)
        .map(|value| json!({"issue_type":value.get_str("_id").unwrap_or(""),"count":value.get("count").cloned().map(json_value)})).collect();
    let total = row
        .get_array("total")
        .ok()
        .and_then(|values| values.first())
        .and_then(Bson::as_document)
        .and_then(|row| row.get("count"))
        .cloned()
        .map(json_value)
        .unwrap_or(json!(0));
    Ok(Json(
        json!({"items":row.get_array("items").ok().cloned().map(Bson::Array).map(json_value).unwrap_or(json!([])),
        "total":total,"page":page,"limit":limit,"counts":counts,"source_date_filtered":!filters.range()?.is_empty()}),
    ))
}

async fn unbilled(
    State(db): State<Database>,
    Path(id): Path<String>,
    Query(filters): Query<Filters>,
) -> Result<Json<Value>, Error> {
    let db = database(&db);
    run(&db, &id).await?;
    let mut filter = doc! {"run_id":id};
    let range = filters.range()?;
    if !range.is_empty() {
        filter.insert("timestamp", range);
    }
    paged(
        &db,
        UNBILLED,
        filter,
        doc! {"timestamp":1,"_id":1},
        &filters,
    )
    .await
}

fn date(doc: &Document, field: &str) -> Option<chrono::DateTime<chrono::Utc>> {
    doc.get(field).and_then(timestamp)
}

fn coordinate(doc: &Document, field: &str) -> Option<f64> {
    doc.get_str(field)
        .ok()
        .and_then(|value| value.parse::<f64>().ok())
        .or_else(|| number(doc.get(field)))
        .filter(|value| value.is_finite())
}

async fn trip(
    State(db): State<Database>,
    Path((id, trip_id)): Path<(String, String)>,
) -> Result<Json<Value>, Error> {
    let db = database(&db);
    let run = run(&db, &id).await?;
    let filter = doc! {"run_id":&id,"trip_id":&trip_id};
    let trip = db
        .collection::<Document>(TRIPS)
        .find_one(filter.clone())
        .await
        .map_err(internal)?
        .ok_or_else(|| not_found("TollMatch trip not found"))?;
    let unit = trip.get_str("vehicle_id").map_err(internal)?;
    let mut gap_filter = filter.clone();
    if let (Some(start), Some(end)) = (date(&trip, "start"), date(&trip, "end")) {
        gap_filter = doc! {"run_id":&id,"$or":[{"trip_id":&trip_id},{"unit_id":unit,
        "previous_timestamp":{"$lte":mongodb::bson::DateTime::from_millis(end.timestamp_millis())},
        "next_timestamp":{"$gte":mongodb::bson::DateTime::from_millis(start.timestamp_millis())}}]};
    }
    let mismatch_filter = doc! {"run_id":&id,"matched_trip_id":&trip_id};
    let events = trip_documents(&db, EVENTS, filter, doc! {"timestamp":1,"_id":1});
    let gaps = trip_documents(&db, GAPS, gap_filter, doc! {"previous_timestamp":1,"_id":1});
    let invoices = trip_documents(
        &db,
        INVOICES,
        mismatch_filter,
        doc! {"source_index":1,"_id":1},
    );
    let gps = trip_trace(&db, &trip, &run, &id, unit);
    let (events, gaps, invoices, gps) = tokio::try_join!(events, gaps, invoices, gps)?;
    Ok(Json(
        json!({"trip":json_doc(trip),"events":events,"gaps":gaps,"invoices":invoices,"gps":gps}),
    ))
}

async fn trip_documents(
    db: &Database,
    name: &str,
    filter: Document,
    sort: Document,
) -> Result<Vec<Value>, Error> {
    let rows: Vec<Document> = db
        .collection::<Document>(name)
        .find(filter)
        .sort(sort)
        .await
        .map_err(internal)?
        .try_collect()
        .await
        .map_err(internal)?;
    Ok(rows.into_iter().map(json_doc).collect())
}

async fn trip_trace(
    db: &Database,
    trip: &Document,
    run: &Document,
    id: &str,
    unit: &str,
) -> Result<Vec<Value>, Error> {
    let (Some(start), Some(end)) = (date(trip, "start"), date(trip, "end")) else {
        return Ok(vec![]);
    };
    let reference = trip.get_document("gps_points_ref").ok();
    let inputs = run.get_document("inputs").ok();
    let external = reference.and_then(|value| value.get_str("database").ok());
    let queried = inputs.is_some_and(|value| value.get_str("mode") == Ok("mongodb_query"));
    let collection = if queried && external.is_none() {
        inputs.and_then(|value| value.get_str("gps_collection").ok())
    } else {
        reference.and_then(|value| value.get_str("collection").ok())
    }
    .unwrap_or("tollmatch_gps_raw");
    let source = external
        .or_else(|| {
            inputs
                .filter(|_| queried)
                .and_then(|value| value.get_str("gps_database").ok())
        })
        .unwrap_or(db.name());
    let gps = db
        .client()
        .database(source)
        .collection::<Document>(collection);
    let scoped = external.is_none() && !queried && collection == "tollmatch_gps_raw";
    let mut unit_values = vec![Bson::String(unit.to_owned())];
    if let Ok(numeric) = unit.parse::<i64>() {
        unit_values.push(Bson::Int64(numeric));
    }
    let unit_fields = ["unit", "unit_id", "vehicle_id", "vehicle"];
    let mut filter =
        doc! {"$or":unit_fields.map(|field|doc! {(field):{"$in":&unit_values}}).to_vec()};
    if scoped {
        filter.insert("run_id", id);
    }
    let embedded = trip.get_array("gps_points").ok();
    let mut points = vec![];
    let mut push_point = |row: &Document| {
        let time = [
            "gps_timestamp_utc",
            "timestamp_utc",
            "gps_timestamp",
            "timestamp",
            "time",
            "recorded_at",
        ]
        .iter()
        .find_map(|field| date(row, field));
        let lat = ["latitude", "lat"]
            .iter()
            .find_map(|field| coordinate(row, field));
        let lng = ["longitude", "lng", "lon"]
            .iter()
            .find_map(|field| coordinate(row, field));
        if let (Some(time), Some(lat), Some(lng)) = (time, lat, lng) {
            if time >= start
                && time <= end
                && (lat != 0.0 || lng != 0.0)
                && lat.abs() <= 90.0
                && lng.abs() <= 180.0
            {
                points.push((time, lat, lng));
            }
        }
    };
    if let Some(embedded) = embedded {
        for row in embedded.iter().filter_map(Bson::as_document) {
            push_point(row);
        }
    } else {
        let mut cursor = gps.find(filter).await.map_err(internal)?;
        while let Some(row) = cursor.try_next().await.map_err(internal)? {
            push_point(&row);
        }
    }
    points.sort_by_key(|point| point.0);
    points.dedup();
    Ok(points
        .into_iter()
        .map(|(time, lat, lng)| json!({"timestamp":time.to_rfc3339(),"lat":lat,"lng":lng}))
        .collect())
}
