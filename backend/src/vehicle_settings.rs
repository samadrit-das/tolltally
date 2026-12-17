use axum::{
    extract::{Path, State},
    http::StatusCode,
    Json,
};
use mongodb::{
    bson::{self, doc, oid::ObjectId, Bson, Document},
    options::ReturnDocument,
    Database,
};
use serde::Deserialize;
use serde_json::Value;

use crate::{
    api::{self, Error},
    dashboard,
};

// Explicit provider classes used by the existing engines or the fleet CSV.
pub const CLASSES: [(&str, i32); 4] = [
    ("2AxlesAuto", 2),
    ("2AxlesTruck", 2),
    ("3AxlesTruck", 3),
    ("5AxlesTruck", 5),
];

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct VehiclePatch {
    #[serde(default, deserialize_with = "present")]
    vehicle_type: Option<String>,
    #[serde(default, alias = "axles", deserialize_with = "present")]
    axle_count: Option<i32>,
    #[serde(default, deserialize_with = "present")]
    name: Option<String>,
    #[serde(default, deserialize_with = "present")]
    license_plate: Option<String>,
    #[serde(default, deserialize_with = "present")]
    description: Option<String>,
}

fn present<'de, D: serde::Deserializer<'de>, T: Deserialize<'de>>(
    value: D,
) -> Result<Option<T>, D::Error> {
    T::deserialize(value).map(Some)
}

pub fn configured_class(config: &Document) -> Option<&'static str> {
    let kind = ["vehicle_type", "type", "vehicle_class", "class"]
        .into_iter()
        .find_map(|key| config.get_str(key).ok())?
        .trim();
    CLASSES
        .iter()
        .find(|(class, _)| class.eq_ignore_ascii_case(kind))
        .map(|(class, _)| *class)
}

pub fn pricing_class<'a>(config: &Document, fallback: Option<&'a str>) -> Option<&'a str> {
    if let Some(class) = configured_class(config) {
        return Some(class);
    }
    let kind = ["vehicle_type", "type", "vehicle_class", "class"].into_iter()
        .find_map(|key| config.get_str(key).ok()).unwrap_or_default().to_ascii_lowercase();
    let axle_count = ["axle_count", "axles", "number_of_axles"].into_iter()
        .find_map(|key| api::number(config.get(key)).or_else(|| config.get_str(key).ok()?.trim().parse().ok()));
    if kind.contains("truck") || kind.contains("lorry") || fallback.is_some_and(|kind| kind.ends_with("Truck")) {
        const TRUCKS: [&str; 8] = ["2AxlesTruck", "3AxlesTruck", "4AxlesTruck", "5AxlesTruck",
            "6AxlesTruck", "7AxlesTruck", "8AxlesTruck", "9AxlesTruck"];
        if let Some(axles) = axle_count.filter(|count| (2.0..=9.0).contains(count) && count.fract() == 0.0) {
            return Some(TRUCKS[axles as usize - 2]);
        }
    }
    fallback.filter(|kind| !kind.trim().is_empty())
}

fn changes(current: &Document, patch: VehiclePatch) -> Result<Document, Error> {
    let mut update = Document::new();
    if patch.vehicle_type.is_some() || patch.axle_count.is_some() {
        let class = match patch.vehicle_type {
            Some(ref kind) => CLASSES
                .iter()
                .find(|(class, _)| class.eq_ignore_ascii_case(kind.trim())),
            None => configured_class(current)
                .and_then(|kind| CLASSES.iter().find(|(class, _)| *class == kind)),
        }
        .ok_or_else(|| api::bad("Select a supported TollGuru vehicle type"))?;
        if patch.axle_count.is_some_and(|axles| axles != class.1) {
            return Err(api::bad(format!("{} requires {} axles", class.0, class.1)));
        }
        update.insert("vehicle_type", class.0);
        update.insert("axle_count", class.1);
        // Day 2's existing reader prefers this alias when both fields are present.
        if current.contains_key("axles") {
            update.insert("axles", class.1);
        }
        if current.contains_key("number_of_axles") {
            update.insert("number_of_axles", class.1);
        }
        if configured_class(current) != Some(class.0) {
            update.insert("toll_config_revision", ObjectId::new().to_hex());
        }
    }
    let name_field = if current.contains_key("vehicle_name") && !current.contains_key("name") {
        "vehicle_name"
    } else {
        "name"
    };
    for (key, value, max) in [
        (name_field, patch.name, 120),
        ("license_plate", patch.license_plate, 32),
        ("description", patch.description, 1000),
    ] {
        if let Some(value) = value {
            if matches!(key, "license_plate" | "description") && !current.contains_key(key) {
                return Err(api::bad(format!("{key} is unavailable for this vehicle")));
            }
            let value = value.trim();
            if (matches!(key, "name" | "vehicle_name") && value.is_empty())
                || value.chars().count() > max
            {
                return Err(api::bad(format!(
                    "Invalid {key}; use at most {max} characters and supply a nonempty name"
                )));
            }
            update.insert(key, value);
        }
    }
    if update.is_empty() {
        return Err(api::bad("Supply at least one editable field"));
    }
    update.insert("updated_at", bson::DateTime::now());
    Ok(update)
}

pub async fn patch_vehicle(
    State(db): State<Database>,
    Path(id): Path<String>,
    Json(patch): Json<VehiclePatch>,
) -> Result<Json<Value>, Error> {
    if id.is_empty() || id.len() > 128 {
        return Err(api::bad("Invalid vehicle ID"));
    }
    let _processing = api::PROCESSING.try_lock().map_err(|_| {
        (
            StatusCode::CONFLICT,
            "Wait for active imports or trip processing to finish before editing a vehicle".into(),
        )
    })?;
    let vehicles = db.collection::<Document>("vehicles");
    let key = doc! {"vehicle_id": &id};
    let current = vehicles
        .find_one(key.clone())
        .await
        .map_err(api::internal)?
        .ok_or_else(|| api::not_found("Vehicle does not exist"))?;
    let update = changes(&current, patch)?;
    let result = vehicles
        .find_one_and_update(key, doc! {"$set": update})
        .return_document(ReturnDocument::After)
        .projection(doc! {"_id": 0, "toll_config_revision": 0})
        .await
        .map_err(api::internal)?
        .ok_or_else(|| api::not_found("Vehicle does not exist"))?;
    Ok(Json(dashboard::config_value(result)))
}

pub fn toll_staleness() -> [Document; 3] {
    [
        doc! {"$lookup": {"from": "vehicles", "localField": "vehicle_id", "foreignField": "vehicle_id", "as": "_config",
        "pipeline": [{"$project": {"_id": 0, "vehicle_type": 1, "toll_config_revision": 1}}]}},
        doc! {"$set": {"toll_pricing_stale": {"$and": [
            {"$eq": ["$status", "completed"]},
            {"$or": [
                {"$ne": [{"$ifNull": [{"$first": "$_config.toll_config_revision"}, Bson::Null]}, {"$ifNull": ["$toll_config_revision", Bson::Null]}]},
                {"$and": [
                    {"$in": [{"$ifNull": [{"$first": "$_config.vehicle_type"}, Bson::Null]}, CLASSES.map(|(kind, _)| kind).to_vec()]},
                    {"$ne": [{"$first": "$_config.vehicle_type"}, {"$ifNull": ["$priced_vehicle_type", "$tollguru_type"]}]}
                ]}
            ]}
        ]}}},
        doc! {"$unset": "_config"},
    ]
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_legacy_trip_hint_cannot_downgrade_a_five_axle_truck() {
        for config in [doc! {"vehicle_type": "5AxlesTruck"}, doc! {"type": "truck", "axles": 5}, doc! {"type": "truck", "axles": "5"}] {
            assert_eq!(pricing_class(&config, Some("3AxlesTruck")), Some("5AxlesTruck"));
        }
        assert_eq!(pricing_class(&doc! {"vehicle_type": "3AxlesTruck"}, Some("5AxlesTruck")), Some("3AxlesTruck"));
    }
    use serde_json::json;

    #[test]
    fn patch_validates_and_versions_only_class_changes() {
        let current =
            doc! {"vehicle_id": "007", "vehicle_type": "3AxlesTruck", "axles": "3", "weight": 17};
        let patch = |value| serde_json::from_value::<VehiclePatch>(value).unwrap();
        let update = changes(
            &current,
            patch(json!({"vehicle_type": "5AxlesTruck", "axles": 5})),
        )
        .unwrap();
        assert_eq!(update.get_i32("axle_count"), Ok(5));
        assert_eq!(update.get_i32("axles"), Ok(5));
        assert!(!update.contains_key("weight") && !update.contains_key("vehicle_id"));
        assert!(update.contains_key("updated_at") && update.contains_key("toll_config_revision"));
        assert!(!changes(&current, patch(json!({"axle_count": 3})))
            .unwrap()
            .contains_key("toll_config_revision"));
        assert!(changes(&current, patch(json!({"axles": 5}))).is_err());
        assert!(changes(&current, patch(json!({"vehicle_type": "unrecognized"}))).is_err());
        assert!(serde_json::from_value::<VehiclePatch>(json!({"vehicle_id": "008"})).is_err());
        assert!(serde_json::from_value::<VehiclePatch>(json!({"axle_count": null})).is_err());
    }
}
