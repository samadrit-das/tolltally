use mongodb::bson::{doc, Bson, Document};
use serde_json::{json, Value};

use crate::api;

pub(crate) const FIELDS: [&str; 5] = [
    "minimum_toll_cost", "maximum_toll_cost", "express_lane_toll",
    "minimum_with_express", "maximum_with_express",
];

// Read supported historical fields without changing stored trips. The legacy
// price range can contain estimates, so only the archived route rate is used.
pub(crate) fn projection() -> Document {
    let provider = |field: &str| {
        let rate = format!("$route_payment_rates.{field}");
        doc! {"$cond": [{"$and": [
            {"$eq": [format!("{rate}.currency"), "$currency"]},
            {"$eq": [{"$type": "$currency"}, "string"]},
        ]}, format!("{rate}.amount"), Bson::Null]}
    };
    let completed = doc! {"$eq": ["$status", "completed"]};
    let toll_free = doc! {"$eq": ["$toll_count", 0]};
    let express_bound = |field: &str| doc! {"$ifNull": [format!("$express_lane_rates.{field}"),
        provider("expressLaneToll"), provider("expressTollCost"),
        {"$cond": [{"$eq": ["$express_lane_toll", 0]}, 0, Bson::Null]}
    ]};
    let old_min_express = doc! {"$add": ["$comparable_minimum_toll", express_bound("tagCostMin")]};
    let old_max_express = doc! {"$add": [provider("maximumTollCost"), express_bound("tagCostMax")]};
    let fallbacks = [Bson::String("$comparable_minimum_toll".into()), provider("maximumTollCost").into(),
        Bson::Null, old_min_express.into(), old_max_express.into()];
    let mut fields = Document::new();
    for (field, fallback) in FIELDS.into_iter().zip(fallbacks) {
        // Fall back only for records without the new provenance fields. An
        // explicit null on a normalized trip remains unknown.
        let historical = doc! {"$ifNull": [format!("${field}"), fallback, Bson::Null]};
        fields.insert(field, doc! {"$cond": [completed.clone(),
            {"$cond": [toll_free.clone(), 0, {"$cond": [
                {"$eq": [{"$type": "$pricing_source"}, "missing"]}, historical,
                {"$ifNull": [format!("${field}"), Bson::Null]}
            ]}]}, Bson::Null]});
    }
    fields.insert("pricing_source", doc! {"$cond": [completed.clone(),
        {"$cond": [toll_free, "confirmed_toll_free", {"$ifNull": ["$pricing_source", "historical_route"]}]}, "unavailable"]});
    doc! {"$set": fields}
}

pub(crate) fn rollup(bucket: Bson) -> Vec<Document> {
    let mut group = doc! {"_id": {"bucket": bucket, "currency": "$currency"}, "trips": {"$sum": 1}};
    for field in FIELDS {
        let path = format!("${field}");
        group.insert(field, doc! {"$sum": &path});
        group.insert(format!("{field}_known"), doc! {"$sum": {"$cond": [{"$and": [
            {"$isNumber": &path}, {"$or": [{"$eq": [{"$type": "$currency"}, "string"]}, {"$eq": [&path, 0]}]}
        ]}, 1, 0]}});
    }
    vec![doc! {"$match": {"status": "completed"}}, projection(), doc! {"$group": group},
        doc! {"$sort": {"_id.currency": 1}}]
}

pub(crate) fn status() -> Document {
    let known = FIELDS.into_iter().map(|field| doc! {"$isNumber": format!("${field}")}).collect::<Vec<_>>();
    let all = doc! {"$and": &known};
    let any = doc! {"$or": &known};
    doc! {"$set": {
        "pricing_complete": all.clone(),
        "pricing_status": {"$cond": [all, "complete", {"$cond": [any.clone(), "partial", "unavailable"]}]},
        "pricing_source": {"$cond": [any, "$pricing_source", "unavailable"]},
        "toll_price_range": {"$cond": [{"$and": [
            {"$isNumber": "$minimum_toll_cost"}, {"$isNumber": "$maximum_toll_cost"},
            {"$lte": ["$minimum_toll_cost", "$maximum_toll_cost"]},
            {"$eq": [{"$type": "$currency"}, "string"]}
        ]}, {"min": "$minimum_toll_cost", "max": "$maximum_toll_cost", "currency": "$currency"}, Bson::Null]},
    }}
}

pub(crate) fn totals<'a>(rows: impl IntoIterator<Item = &'a Document>) -> Value {
    let rows: Vec<_> = rows.into_iter().collect();
    let mut result = serde_json::Map::new();
    for field in FIELDS {
        let mut amounts = Vec::new();
        let mut total = 0;
        let mut known = 0;
        for row in &rows {
            total += api::number(row.get("trips")).unwrap_or_default() as u64;
            let priced = api::number(row.get(format!("{field}_known"))).unwrap_or_default() as u64;
            known += priced;
            if priced > 0 {
                if let Ok(currency) = row.get_document("_id").and_then(|key| key.get_str("currency")) {
                    amounts.push(json!({"currency": currency, "cost": api::number(row.get(field))}));
                }
            }
        }
        result.insert(field.into(), json!({"totals_by_currency": amounts,
            "known_trips": known, "unknown_trips": total - known}));
    }
    Value::Object(result)
}
