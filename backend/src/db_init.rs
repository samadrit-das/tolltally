use futures::TryStreamExt;
use mongodb::{
    bson::{doc, Document},
    options::IndexOptions,
    Client, Database, IndexModel,
};

pub async fn connect_db() -> mongodb::error::Result<Database> {
    dotenvy::dotenv().ok();

    let uri =
        std::env::var("MONGO_URI").unwrap_or_else(|_| "mongodb://localhost:27017".to_string());

    let db_name = std::env::var("MONGO_DB").unwrap_or_else(|_| "tolltally".to_string());

    let client = Client::with_uri_str(&uri).await?;

    Ok(client.database(&db_name))
}

pub async fn init_db(db: &Database) -> mongodb::error::Result<()> {
    let collections = [
        "vehicles",
        "gps_points",
        "trips",
        "tolls",
        "api_responses",
        "import_reports",
        "day3_analyses",
    ];

    db.collection::<Document>("processing_job_results")
        .create_index(
            IndexModel::builder()
                .keys(doc! {"job_id": 1, "trip_key": 1})
                .options(IndexOptions::builder().unique(true).build())
                .build(),
        )
        .await?;
    db.collection::<Document>("import_result_rows")
        .create_index(
            IndexModel::builder()
                .keys(doc! {"report_id": 1, "_id": 1})
                .build(),
        )
        .await?;
    let existing = db.list_collection_names().await?;

    // Create missing collections.
    for name in collections {
        if !existing.iter().any(|item| item == name) {
            db.create_collection(name).await?;
            println!("Created collection: {}", name);
        } else {
            println!("Collection already exists: {}", name);
        }
    }

    // Prevent duplicate vehicles.
    db.collection::<Document>("vehicles")
        .create_index(
            IndexModel::builder()
                .keys(doc! { "vehicle_id": 1 })
                .options(IndexOptions::builder().unique(true).build())
                .build(),
        )
        .await?;

    // Prevent duplicate GPS records.
    db.collection::<Document>("gps_points")
        .create_index(
            IndexModel::builder()
                .keys(doc! {
                    "vehicle_id": 1,
                    "timestamp": 1,
                    "latitude": 1,
                    "longitude": 1
                })
                .options(IndexOptions::builder().unique(true).build())
                .build(),
        )
        .await?;

    // Faster vehicle-wise GPS retrieval.
    db.collection::<Document>("gps_points")
        .create_index(
            IndexModel::builder()
                .keys(doc! {
                    "vehicle_id": 1,
                    "timestamp": 1
                })
                .build(),
        )
        .await?;

    // Faster import history retrieval.
    db.collection::<Document>("import_reports")
        .create_index(
            IndexModel::builder()
                .keys(doc! {
                    "import_type": 1,
                    "created_at": -1
                })
                .build(),
        )
        .await?;

    for (name, keys, unique, sparse) in [
        (
            "gps_points",
            doc! {"vehicle_id": 1, "date": 1, "timestamp": 1},
            false,
            false,
        ),
        (
            "gps_points",
            doc! {"vehicle_id": 1, "timestamp_utc": -1},
            false,
            false,
        ),
        (
            "gps_points",
            doc! {"vehicle_id": 1, "timestamp_exact": 1, "latitude": 1, "longitude": 1},
            false,
            false,
        ),
        ("trips", doc! {"trip_id": 1}, true, true),
        (
            "trips",
            doc! {"vehicle_id": 1, "date": 1, "start_time": -1},
            false,
            false,
        ),
        ("trips", doc! {"start_time": -1, "trip_id": 1}, false, false),
        ("trips", doc! {"date": 1, "vehicle_id": 1, "start_time": -1}, false, false),
        ("tolls", doc! {"toll_id": 1}, true, true),
        (
            "tolls",
            doc! {"trip_id": 1, "request_hash": 1, "event_number": 1},
            false,
            false,
        ),
        (
            "tolls",
            doc! {"vehicle_id": 1, "date": 1, "timestamp": -1},
            false,
            false,
        ),
        (
            "api_responses",
            doc! {"trip_id": 1, "request_hash": 1},
            true,
            true,
        ),
        ("api_responses", doc! {"request_hash": 1}, false, false),
        (
            "day3_analyses",
            doc! {"vehicle_id": 1, "date": 1, "gps_hash": 1},
            true,
            false,
        ),
        ("import_reports", doc! {"created_at": -1}, false, false),
    ] {
        let collection = db.collection::<Document>(name);
        let indexes: Vec<IndexModel> = collection.list_indexes().await?.try_collect().await?;
        // A previous installation may already enforce this key with a non-sparse index.
        if indexes.iter().any(|index| {
            let options = index.options.as_ref();
            index.keys == keys
                && (!unique || options.and_then(|option| option.unique).unwrap_or_default())
                && (sparse || !options.and_then(|option| option.sparse).unwrap_or_default())
                && options.is_none_or(|option| {
                    option.partial_filter_expression.is_none()
                        && option.collation.is_none()
                        && option.expire_after.is_none()
                })
        }) {
            continue;
        }
        let key_name = keys
            .iter()
            .map(|(key, order)| format!("{key}_{}", order.as_i32().expect("index direction")))
            .collect::<Vec<_>>()
            .join("_");
        collection
            .create_index(
                IndexModel::builder()
                    .keys(keys)
                    .options(
                        IndexOptions::builder()
                            .name(format!("tolltally_{key_name}"))
                            .unique(unique)
                            .sparse(sparse)
                            .build(),
                    )
                    .build(),
            )
            .await?;
    }

    println!("Database initialization completed.");

    Ok(())
}
pub async fn connect_and_init() -> mongodb::error::Result<mongodb::Database> {
    let db = connect_db().await?;
    init_db(&db).await?;
    Ok(db)
}

pub async fn backfill_gps_dates(db: &Database) -> mongodb::error::Result<(u64, u64)> {
    let gps = db.collection::<Document>("gps_points");
    let mut cursor = gps
        .find(doc! {"$or": [
            {"timestamp_utc": {"$exists": false}},
            {"timestamp_exact": {"$exists": false}},
            {"date": {"$exists": false}}
        ]})
        .projection(doc! {"timestamp": 1})
        .await?;
    let mut migrated = 0;
    let mut skipped = 0;
    while let Some(row) = cursor.try_next().await? {
        let Some(id) = row.get("_id") else { continue };
        let Some(value) = row.get("timestamp") else {
            skipped += 1;
            continue;
        };
        let Some(time) = crate::api::timestamp(value) else {
            skipped += 1;
            continue;
        };
        let result = gps
            .update_one(
                doc! {"_id": id, "timestamp": value},
                doc! {"$set": {
                    "timestamp_utc": mongodb::bson::DateTime::from_millis(time.timestamp_millis()),
                    "timestamp_exact": time.to_rfc3339_opts(chrono::SecondsFormat::Nanos, true),
                    "date": time.date_naive().to_string(),
                }},
            )
            .await?;
        migrated += result.modified_count;
    }
    Ok((migrated, skipped))
}
