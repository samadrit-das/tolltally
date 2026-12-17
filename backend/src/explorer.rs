use axum::{
    extract::{Path, Query, State},
    Json,
};
use mongodb::{
    bson::{doc, Bson, Document},
    Database,
};
use serde_json::{json, Value};
use std::collections::BTreeMap;

use crate::{
    api::{self, Error},
    dashboard::{self, aggregate, plain, trip_scope, Filters},
};

// Each trip contributes its counts only on the first row after unwinding prices.
// Cost rows remain partitioned by currency through both groups.
fn rollup(key: Bson, include_vehicles: bool) -> Vec<Document> {
    let amount = |field: &str| doc! {"$and": [{"$isNumber": field}, {"$gte": [field, 0]}]};
    let currency =
        |field: &str| doc! {"$and": [{"$eq": [{"$type": field}, "string"]}, {"$ne": [field, ""]}]};
    let first = doc! {"$eq": ["$_index", 0]};
    let mut per_currency = doc! {
        "_id": {"bucket": key, "currency": "$_prices.currency"},
        "trips": {"$sum": {"$cond": [first.clone(), 1, 0]}},
        "distance_km": {"$sum": {"$cond": [first.clone(), "$distance_km", 0]}},
        "toll_count": {"$sum": {"$cond": [{"$and": [first.clone(), "$_count_known"]}, "$toll_count", 0]}},
        "unpriced_trips": {"$sum": {"$cond": [{"$and": [first, {"$eq": ["$_price_count", 0]}]}, 1, 0]}},
        "cost": {"$sum": "$_prices.cost"},
        "comparable_cost": {"$sum": {"$cond": [{"$eq": ["$_price_count", 1]}, "$_prices.cost", 0]}},
        "comparable_trips": {"$sum": {"$cond": [{"$eq": ["$_price_count", 1]}, 1, 0]}},
    };
    let mut per_bucket = doc! {
        "_id": "$_id.bucket", "trips": {"$sum": "$trips"}, "distance_km": {"$sum": "$distance_km"},
        "toll_count": {"$sum": "$toll_count"}, "unpriced_trips": {"$sum": "$unpriced_trips"},
        "_amounts": {"$push": {"currency": "$_id.currency", "cost": "$cost",
            "comparable_cost": "$comparable_cost", "comparable_trips": "$comparable_trips"}},
    };
    if include_vehicles {
        per_currency.insert("vehicles", doc! {"$addToSet": "$vehicle_id"});
        per_bucket.insert("vehicle_sets", doc! {"$push": "$vehicles"});
    }
    let mut stages = vec![
        doc! {"$project": {"date": 1, "vehicle_id": 1, "distance_km": 1, "status": 1,
        "toll_count": 1, "toll_cost": 1, "currency": 1, "cost_by_currency": 1}},
        doc! {"$set": {"_prices": {"$cond": [{"$isArray": "$cost_by_currency"}, "$cost_by_currency", []]},
        "_count_known": {"$and": [{"$eq": ["$status", "completed"]}, amount("$toll_count")]}}},
        doc! {"$set": {"_prices": {"$switch": {"branches": [
            {"case": {"$eq": ["$_count_known", false]}, "then": []},
            {"case": {"$eq": ["$toll_count", 0]}, "then": [{"currency": {"$cond": [currency("$currency"), "$currency", null]}, "cost": 0}]},
            {"case": {"$gt": [{"$size": "$_prices"}, 0]}, "then": {"$cond": [
                {"$allElementsTrue": [{"$map": {"input": "$_prices", "as": "line", "in": {"$and": [amount("$$line.cost"), currency("$$line.currency")]}}}]},
                {"$map": {"input": "$_prices", "as": "line", "in": {"currency": {"$toUpper": "$$line.currency"}, "cost": "$$line.cost"}}}, []
            ]}},
            {"case": {"$and": [amount("$toll_cost"), currency("$currency")]}, "then": [{"currency": "$currency", "cost": "$toll_cost"}]}
        ], "default": []}}}},
        doc! {"$set": {"_price_count": {"$size": "$_prices"}}},
        doc! {"$unwind": {"path": "$_prices", "preserveNullAndEmptyArrays": true, "includeArrayIndex": "_index"}},
        doc! {"$set": {"_index": {"$ifNull": ["$_index", 0]}, "_prices.currency": {"$cond": [
        currency("$_prices.currency"), {"$toUpper": "$_prices.currency"}, null]}}},
        doc! {"$group": per_currency},
        doc! {"$group": per_bucket},
    ];
    if include_vehicles {
        stages.push(doc! {"$set": {"vehicle_count": {"$size": {"$reduce": {
            "input": "$vehicle_sets", "initialValue": [], "in": {"$setUnion": ["$$value", "$$this"]}
        }}}}});
        stages.push(doc! {"$unset": "vehicle_sets"});
    }
    stages
}

fn metrics(row: &Document) -> Value {
    let mut amounts: Vec<_> = row
        .get_array("_amounts")
        .into_iter()
        .flatten()
        .filter_map(Bson::as_document)
        .collect();
    amounts.sort_by_key(|row| row.get_str("currency").unwrap_or_default());
    let neutral = amounts
        .iter()
        .find(|row| row.get_str("currency").is_err())
        .and_then(|row| {
            row.get_i32("comparable_trips")
                .map(i64::from)
                .or_else(|_| row.get_i64("comparable_trips"))
                .ok()
        })
        .unwrap_or(0);
    let currency_count = amounts
        .iter()
        .filter(|row| row.get_str("currency").is_ok())
        .count();
    let mut totals = Vec::new();
    let mut averages = Vec::new();
    for amount in amounts {
        let Ok(currency) = amount.get_str("currency") else {
            continue;
        };
        totals.push(json!({"currency": currency, "cost": api::number(amount.get("cost")).unwrap_or_default()}));
        let trips = api::number(amount.get("comparable_trips")).unwrap_or_default() as i64
            + if currency_count == 1 { neutral } else { 0 };
        if trips > 0 {
            averages.push(json!({"currency": currency, "cost": api::number(amount.get("comparable_cost")).unwrap_or_default() / trips as f64, "trip_count": trips}));
        }
    }
    json!({
        "trip_count": api::number(row.get("trips")).unwrap_or_default() as u64,
        "distance_km": api::number(row.get("distance_km")).unwrap_or_default(),
        "toll_count": api::number(row.get("toll_count")).unwrap_or_default() as u64,
        "unpriced_trips": api::number(row.get("unpriced_trips")).unwrap_or_default() as u64,
        "vehicle_count": api::number(row.get("vehicle_count")).unwrap_or_default() as u64,
        "totals_by_currency": totals, "average_costs": averages, "currency_neutral_zero_trips": neutral,
    })
}

fn scope(filters: &Filters) -> Result<Vec<Document>, Error> {
    let mut filter = filters.matches()?;
    filter.insert("status", doc! {"$ne": "superseded"});
    let mut stages = trip_scope(filter);
    stages.push(doc! {"$match": {"date": {"$type": "string"}}});
    Ok(stages)
}

async fn groups(db: &Database, filters: &Filters, by_vehicle: bool) -> Result<Value, Error> {
    let (page, limit, direction) = filters.pagination()?;
    let mut stages = scope(filters)?;
    let key = if by_vehicle { "$vehicle_id" } else { "$date" };
    let mut pricing = stages.clone();
    pricing.extend(crate::pricing::rollup(key.into()));
    stages.extend(rollup(key.into(), !by_vehicle));
    let mut items = vec![
        doc! {"$sort": {"_id": if by_vehicle { 1 } else { direction }}},
        doc! {"$skip": (page - 1) * limit},
        doc! {"$limit": limit},
    ];
    if by_vehicle {
        items.push(doc! {"$lookup": {"from": "vehicles", "localField": "_id", "foreignField": "vehicle_id", "as": "vehicle", "pipeline": [
            {"$project": {"_id": 0, "vehicle_id": 1, "name": 1, "vehicle_name": 1, "vehicle_type": {"$ifNull": ["$vehicle_type", "$type", "$vehicle_class", "$class"]}}}
        ]}});
    }
    stages.push(doc! {"$facet": {"items": items, "count": [{"$count": "total"}]}});
    let (mut pages, prices) = tokio::try_join!(aggregate(db, "trips", stages), aggregate(db, "trips", pricing))?;
    let page_data = pages.pop().unwrap_or_default();
    let mut prices_by_bucket = BTreeMap::<&str, Vec<&Document>>::new();
    for row in &prices {
        if let Ok(bucket) = row.get_document("_id").and_then(|key| key.get_str("bucket")) {
            prices_by_bucket.entry(bucket).or_default().push(row);
        }
    }
    let items: Vec<_> = page_data
        .get_array("items")
        .into_iter()
        .flatten()
        .filter_map(Bson::as_document)
        .map(|row| {
            let mut summary = metrics(row);
            let id = row.get_str("_id").ok();
            let prices = id.and_then(|id| prices_by_bucket.get(id)).into_iter().flatten().copied();
            summary["pricing_scenarios"] = crate::pricing::totals(prices);
            if by_vehicle {
                let vehicle = row
                    .get_array("vehicle")
                    .ok()
                    .and_then(|rows| rows.first())
                    .cloned()
                    .map(plain);
                json!({"vehicle_id": id, "vehicle": vehicle, "metrics": summary})
            } else {
                json!({"date": id, "metrics": summary})
            }
        })
        .collect();
    let total = page_data
        .get_array("count")
        .ok()
        .and_then(|rows| rows.first()?.as_document())
        .and_then(|row| api::number(row.get("total")))
        .unwrap_or_default() as u64;
    Ok(json!({"items": items, "page": page, "limit": limit, "total": total}))
}

pub async fn by_date(
    State(db): State<Database>,
    Query(filters): Query<Filters>,
) -> Result<Json<Value>, Error> {
    if filters.from.is_none() || filters.to.is_none() {
        return Err(api::bad("Supply from and to UTC dates"));
    }
    Ok(Json(groups(&db, &filters, false).await?))
}

pub async fn date_vehicles(
    State(db): State<Database>,
    Path(date): Path<String>,
    Query(mut filters): Query<Filters>,
) -> Result<Json<Value>, Error> {
    filters.from = Some(date.clone());
    filters.to = Some(date);
    Ok(Json(groups(&db, &filters, true).await?))
}

pub async fn by_vehicle(
    State(db): State<Database>,
    Query(filters): Query<Filters>,
) -> Result<Json<Value>, Error> {
    if filters.vehicle.is_none() {
        return Err(api::bad("Supply vehicle_id"));
    }
    Ok(Json(groups(&db, &filters, false).await?))
}

pub async fn overview(
    State(db): State<Database>,
    Path(id): Path<String>,
    Query(mut filters): Query<Filters>,
) -> Result<Json<Value>, Error> {
    filters.vehicle = Some(id.clone());
    let vehicle = dashboard::vehicle_config(&db, &id).await?;
    let stages = scope(&filters)?;
    let mut daily = stages.clone();
    daily.extend([doc! {"$group": {"_id": "$date"}}, doc! {"$count": "days"}]);
    let mut pricing = stages.clone();
    pricing.extend(crate::pricing::rollup(Bson::Null));
    let mut all = stages;
    all.extend(rollup(Bson::Null, false));
    let (all, daily, prices) = tokio::try_join!(aggregate(&db, "trips", all),
        aggregate(&db, "trips", daily), aggregate(&db, "trips", pricing))?;
    let days = daily
        .first()
        .and_then(|row| api::number(row.get("days")))
        .unwrap_or_default() as u64;
    let mut summary = metrics(&all.into_iter().next().unwrap_or_default());
    summary["pricing_scenarios"] = crate::pricing::totals(&prices);
    Ok(Json(json!({"vehicle": vehicle, "metrics": summary, "active_dates": days})))
}
