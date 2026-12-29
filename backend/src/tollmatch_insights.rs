use super::{add_invoice_toll_locations, add_invoice_trip_context, database, invoice_sort, json_doc, json_value, run, sums, Filters, EVENTS, INVOICES, INVOICE_SEARCH_FIELDS, MISMATCHES};
use crate::{
    api::{bad, Error},
    dashboard::aggregate,
};
use axum::{
    extract::{Path, Query, State},
    Json,
};
use mongodb::{
    bson::{doc, Bson, Document},
    Database,
};
use serde_json::{json, Value};

const MATCH_TYPES: [(&str, &str); 19] = [
    ("duplicate", "Duplicates"),
    ("gps-rate", "GPS+Rate Match"),
    ("max-toll", "Max tolls"),
    ("misread", "Misreads"),
    ("non-optimal-tag", "Non optimal tag"),
    ("plate-overcharge", "Plate overcharge"),
    ("rate", "Rate Match"),
    ("overpaid", "Toll overpaid"),
    ("refund", "Toll refund"),
    ("unassigned", "Unassigned tolls"),
    ("unmatched", "Unmatched tolls"),
    ("violation", "Violations"),
    ("no-gps", "No GPS"),
    ("review", "Needs review"),
    ("off-policy", "Off-policy tolls"),
    ("express-overcharge", "Express lane overcharges"),
    ("misclassification", "Misclassification"),
    ("potential-misuse", "Potential misuse"),
    ("other", "Other"),
];

fn normalized(field: &str) -> Document {
    doc! {"$toLower": {"$trim": {"input": {"$convert": {
        "input": field, "to": "string", "onError": "", "onNull": ""
    }}}}}
}

fn amount(field: &str) -> Document {
    doc! {"$convert": {"input": field, "to": "decimal", "onError": null, "onNull": null}}
}

fn comparison() -> [Document; 2] {
    let mut branches = MATCH_TYPES.iter().map(|(key, label)| {
        doc! {"case":{"$in":["$_recorded_type", [*key, &label.to_ascii_lowercase()]]},"then":*key}
    }).collect::<Vec<_>>();
    branches.push(doc! {"case":{"$and":[{"$ne":["$_billed",null]},{"$lt":["$_billed",0]}]},"then":"refund"});
    for (status, key) in [
        ("Duplicate", "duplicate"),
        ("Max Toll", "max-toll"),
        ("Misread", "misread"),
        ("Unassigned", "unassigned"),
        ("Unmatched", "unmatched"),
        ("No GPS", "no-gps"),
        ("Review", "review"),
        ("Refund", "refund"),
        ("Non Optimal Tag", "non-optimal-tag"),
        ("Plate Overcharge", "plate-overcharge"),
        ("Toll Overpaid", "overpaid"),
        ("Violation", "violation"),
        ("Off-policy Toll", "off-policy"),
        ("Express Lane Overcharge", "express-overcharge"),
        ("Misclassification", "misclassification"),
        ("Potential Misuse", "potential-misuse"),
    ] {
        branches.push(doc! {"case":{"$eq":["$status",status]},"then":key});
    }
    branches.push(doc! {"case":{"$eq":["$status","Matched"]},"then":"rate"});
    [
        doc! {"$set":{
            "_billed":amount("$billed_amount"),
            "_expected":{"$ifNull":[amount("$calculated_amount"),amount("$expected_rate")]},
            "_recorded_type":normalized("$match_type"),
        }},
        doc! {"$set":{
            "_type":{"$switch":{"branches":branches,"default":"other"}},
            "_difference":{"$cond":[{"$and":[{"$ne":["$_billed",null]},{"$ne":["$_expected",null]}]},
                {"$subtract":["$_billed","$_expected"]},null]},
        }},
    ]
}

fn match_keys(filters: &Filters) -> Result<Vec<&str>, Error> {
    let keys: Vec<_> = filters
        .match_types
        .as_deref()
        .unwrap_or("")
        .split(',')
        .filter(|key| !key.is_empty())
        .collect();
    if keys.len() > MATCH_TYPES.len()
        || keys
            .iter()
            .any(|key| !MATCH_TYPES.iter().any(|(known, _)| known == key))
    {
        return Err(bad("Unknown match type"));
    }
    Ok(keys)
}

pub(super) fn append_match_type_filter(stages: &mut Vec<Document>, filters: &Filters) -> Result<(), Error> {
    let keys = match_keys(filters)?;
    stages.extend(comparison());
    if !keys.is_empty() {
        stages.push(doc! {"$match":{"_type":{"$in":keys}}});
    }
    Ok(())
}

fn totals(key: Bson) -> Document {
    doc! {"$group":{
        "_id":key, "invoice_count":{"$sum":1},
        "billed":{"$sum":"$_billed"}, "expected":{"$sum":"$_expected"},
        "comparable_billed":{"$sum":{"$cond":[{"$ne":["$_expected",null]},"$_billed",0]}},
        "priced_count":{"$sum":{"$cond":[{"$ne":["$_expected",null]},1,0]}},
        "above_expected_count":{"$sum":{"$cond":[{"$gt":["$_difference",0]},1,0]}},
        "overpaid":{"$sum":{"$cond":[{"$and":[{"$gt":["$_difference",0]},{"$ne":["$_type","refund"]}]},"$_difference",0]}},
        "refunds":{"$sum":{"$cond":[{"$and":[{"$eq":["$_type","refund"]},{"$lt":["$_billed",0]}]},{"$abs":"$_billed"},0]}},
    }}
}

fn first(row: &Document, field: &str) -> Value {
    row.get_array(field)
        .ok()
        .and_then(|all| all.first())
        .cloned()
        .map(json_value)
        .unwrap_or(Value::Null)
}

fn list(row: &Document, field: &str) -> Value {
    json_value(Bson::Array(
        row.get_array(field).cloned().unwrap_or_default(),
    ))
}

pub(super) async fn overview(
    State(state): State<Database>,
    Path(id): Path<String>,
    Query(filters): Query<Filters>,
) -> Result<Json<Value>, Error> {
    let db = database(&state);
    run(&db, &id).await?;
    let mut stages = vec![
        doc! {"$match":filters.invoice_filter(&id)?},
        doc! {"$project":{
            "unit_id":1,"toll_timestamp":1,"billed_amount":1,"calculated_amount":1,"expected_rate":1,"status":1,
            "match_type":1,"matched_toll_event_id":1,"delta":1,"cost_center":1,
        }},
    ];
    stages.extend(comparison());
    stages.push(doc! {"$facet":{
        "totals":[totals(Bson::Null)],
        "vehicles":[{"$match":{"unit_id":{"$type":"string","$ne":""}}},{"$group":{"_id":"$unit_id"}},{"$count":"count"}],
        "types":[{"$group":{"_id":"$_type","count":{"$sum":1},"billed":{"$sum":"$_billed"}}},
            {"$project":{"_id":0,"type":"$_id","count":1,"billed":1}}],
        "trend":[{"$match":{"toll_timestamp":{"$type":"date"}}},
            totals(doc! {"$dateToString":{"format":"%Y-%m-%d","date":"$toll_timestamp","timezone":"UTC"}}.into()),
            {"$sort":{"_id":1}},{"$project":{"_id":0,"date":"$_id","billed":"$comparable_billed","billed_total":"$billed","expected":1,"priced_count":1}}],
        "cost_centers":[
            {"$set":{"center":{"$trim":{"input":{"$convert":{"input":"$cost_center","to":"string","onError":"","onNull":""}}}}}},
            totals(Bson::String("$center".into())),
            {"$match":{"priced_count":{"$gt":0}}},
            {"$project":{"_id":0,"name":"$_id","amount":{"$subtract":["$billed","$expected"]}}},
            {"$match":{"amount":{"$gt":0}}},
            {"$sort":{"amount":-1,"name":1}},
            {"$group":{"_id":null,"total":{"$sum":"$amount"},
                "named_count":{"$sum":{"$cond":[{"$ne":["$name",""]},1,0]}},
                "items":{"$firstN":{"input":"$$ROOT","n":8}}}},
        ],
        "top_units":[
            {"$match":{"unit_id":{"$type":"string","$ne":""}}},
            {"$set":{"billed_amount":"$_billed","delta":amount("$delta")}},
            sums(Bson::String("$unit_id".into())),
            {"$match":{"mismatch_count":{"$gt":0}}},
            {"$sort":{"mismatch_amount":-1,"billed":-1,"_id":1}},
            {"$limit":10},
            {"$project":{"_id":0,"unit_id":"$_id","billed":1,"mismatch_amount":1}},
        ],
        "matches":[{"$group":{"_id":null,
            "count":{"$sum":{"$cond":[{"$in":["$_type",["gps-rate","rate"]]},1,0]}},
            "linked":{"$sum":{"$cond":[{"$ne":[{"$ifNull":["$matched_toll_event_id",""]},""]},1,0]}}
        }}],
    }});
    let row = aggregate(&db, INVOICES, stages)
        .await?
        .pop()
        .unwrap_or_default();
    Ok(Json(json!({
        "totals":first(&row,"totals"), "vehicle_count":first(&row,"vehicles")["count"].as_u64().unwrap_or(0),
        "matched_count":first(&row,"matches")["count"].as_u64().unwrap_or(0),
        "linked_count":first(&row,"matches")["linked"].as_u64().unwrap_or(0),
        "types":list(&row,"types"), "trend":list(&row,"trend"),
        "cost_centers":first(&row,"cost_centers"), "top_units":list(&row,"top_units"),
    })))
}

pub(super) async fn units_by_type(
    State(state): State<Database>,
    Path(id): Path<String>,
    Query(filters): Query<Filters>,
) -> Result<Json<Value>, Error> {
    let db = database(&state);
    run(&db, &id).await?;
    let (page, limit, skip) = filters.pagination();
    let mut filter = filters.invoice_filter(&id)?;
    filters.add_search(&mut filter, &["unit_id"])?;
    let mut stages = vec![doc! {"$match":filter}];
    append_match_type_filter(&mut stages, &filters)?;
    stages.extend([
        totals(doc! {"type":"$_type","unit":{"$ifNull":["$unit_id",null]}}.into()),
        doc! {"$sort":{"_id.type":1,"invoice_count":-1,"_id.unit":1}},
        doc! {"$facet":{
            "items":[{"$skip":skip as i64},{"$limit":i64::from(limit)},
                {"$lookup":{"from":"tollmatch_units","let":{"unit":"$_id.unit"},"pipeline":[
                    {"$match":{"run_id":&id,"$expr":{"$eq":["$unit_id","$$unit"]}}},
                    {"$limit":1},{"$project":{"_id":0,"unit_name":1}}
                ],"as":"unit"}},
                {"$project":{"_id":0,"type":"$_id.type","unit_id":"$_id.unit","unit_name":{"$first":"$unit.unit_name"},
                    "invoice_count":1,"billed":1,"expected":1,"priced_count":1,"overpaid":1,"refunds":1}}],
            "count":[{"$count":"total"}],
        }},
    ]);
    let row = aggregate(&db, INVOICES, stages)
        .await?
        .pop()
        .unwrap_or_default();
    Ok(Json(
        json!({"items":list(&row,"items"),"total":first(&row,"count")["total"].as_u64().unwrap_or(0),
        "page":page,"limit":limit}),
    ))
}

pub(super) async fn invoice_page(
    db: &Database,
    id: &str,
    filters: &Filters,
    mismatches_only: bool,
) -> Result<Json<Value>, Error> {
    let (page, limit, skip) = filters.pagination();
    let mut filter = filters.invoice_filter(id)?;
    filters.add_search(&mut filter, INVOICE_SEARCH_FIELDS)?;
    let mut stages = vec![doc! {"$match":filter}];
    if mismatches_only {
        stages.push(doc! {"$match":{"status":{"$in":MISMATCHES.to_vec()}}});
    }
    append_match_type_filter(&mut stages, filters)?;
    stages.push(doc! {"$facet":{
        "items":[{"$sort":invoice_sort(filters)?},{"$skip":skip as i64},{"$limit":i64::from(limit)},
            {"$set":{"match_type":"$_type"}},
            {"$unset":["_type","_billed","_expected","_difference","_recorded_type"]}],
        "count":[{"$count":"total"}],
    }});
    let row = aggregate(db, INVOICES, stages)
        .await?
        .pop()
        .unwrap_or_default();
    let mut items: Vec<_> = row.get_array("items").into_iter().flatten()
        .filter_map(Bson::as_document).cloned().collect();
    let event_ids: Vec<_> = items.iter().filter_map(|invoice| invoice.get_str("matched_toll_event_id").ok())
        .filter(|id| !id.is_empty()).collect();
    if !event_ids.is_empty() {
        let events = aggregate(db, EVENTS, vec![
            doc! {"$match":{"run_id":id,"event_id":{"$in":event_ids}}},
            doc! {"$project":{"_id":0,"event_id":1,"distance_based":1,"raw":1}},
        ]).await?;
        add_invoice_toll_locations(&mut items, &events);
    }
    add_invoice_trip_context(db, id, &mut items).await?;
    Ok(Json(
        json!({"items":items.into_iter().map(json_doc).collect::<Vec<_>>(),"total":first(&row,"count")["total"].as_u64().unwrap_or(0),
        "page":page,"limit":limit}),
    ))
}

pub(super) async fn plazas(
    State(state): State<Database>,
    Path(id): Path<String>,
    Query(filters): Query<Filters>,
) -> Result<Json<Value>, Error> {
    let db = database(&state);
    run(&db, &id).await?;
    let mut filter = filters.invoice_filter(&id)?;
    filter.insert("matched_toll_event_id", doc! {"$type":"string","$ne":""});
    let rows = aggregate(&db, INVOICES, vec![
        doc! {"$match":filter},
        doc! {"$group":{"_id":"$matched_toll_event_id","count":{"$sum":1}}},
        doc! {"$lookup":{"from":EVENTS,"let":{"event":"$_id"},"pipeline":[
            {"$match":{"run_id":&id,"$expr":{"$eq":["$event_id","$$event"]}}},
            {"$limit":1},{"$project":{"_id":0,"raw":1,"agency":1,"plaza_name":1}}
        ],"as":"event"}},
        doc! {"$unwind":"$event"},
        doc! {"$project":{"count":1,"name":{"$ifNull":["$event.plaza_name","Toll plaza"]},
            "agency":{"$ifNull":["$event.agency",""]},
            "point":{"$first":{"$filter":{"input":[
                ["$event.raw.lat","$event.raw.lng"],["$event.raw.end.lat","$event.raw.end.lng"],
                ["$event.raw.exit.lat","$event.raw.exit.lng"],["$event.raw.start.lat","$event.raw.start.lng"],
                ["$event.raw.entry.lat","$event.raw.entry.lng"]
            ],"as":"p","cond":{"$and":[
                {"$isNumber":{"$first":"$$p"}},{"$isNumber":{"$last":"$$p"}},
                {"$gte":[{"$first":"$$p"},-90]},{"$lte":[{"$first":"$$p"},90]},
                {"$gte":[{"$last":"$$p"},-180]},{"$lte":[{"$last":"$$p"},180]}
            ]}}}}}},
        doc! {"$match":{"point":{"$type":"array","$ne":[0,0]}}},
        doc! {"$group":{"_id":{"name":"$name","agency":"$agency","point":"$point"},"count":{"$sum":"$count"}}},
        doc! {"$sort":{"count":-1,"_id":1}},
        doc! {"$limit":120},
        doc! {"$project":{"_id":0,"name":"$_id.name","agency":"$_id.agency",
            "lat":{"$first":"$_id.point"},"lng":{"$last":"$_id.point"},"count":1}},
    ]).await?;
    Ok(Json(
        json!({"items":rows.into_iter().map(json_doc).collect::<Vec<_>>()}),
    ))
}
