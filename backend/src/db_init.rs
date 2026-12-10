
use mongodb::{
    bson::{doc, Document},
    options::IndexOptions,
    Client, Database, IndexModel,
};
use std::env;

pub async fn connect_db() -> mongodb::error::Result<Database> {
        dotenvy::dotenv().ok();

    let uri = std::env::var("MONGO_URI")
        .unwrap_or_else(|_| "mongodb://localhost:27017".to_string());

    let db_name = std::env::var("MONGO_DB")
        .unwrap_or_else(|_| "tolltally".to_string());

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
    ];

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
                .options(
                    IndexOptions::builder()
                        .unique(true)
                        .build(),
                )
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
                .options(
                    IndexOptions::builder()
                        .unique(true)
                        .build(),
                )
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

    println!("Database initialization completed.");

    Ok(())
}
pub async fn connect_and_init() -> mongodb::error::Result<mongodb::Database> {
    let db = connect_db().await?;
    init_db(&db).await?;
    Ok(db)
}