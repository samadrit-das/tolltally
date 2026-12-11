use tolltally::db_init;

#[tokio::main]
async fn main() {
    let result = async {
        let db = db_init::connect_and_init().await?;
        if std::env::args().any(|arg| arg == "--backfill-gps") {
            let (migrated, skipped) = db_init::backfill_gps_dates(&db).await?;
            println!("GPS dates backfilled: {migrated}. Invalid timestamps retained: {skipped}.");
        }
        Ok::<_, mongodb::error::Error>(())
    }
    .await;
    match result {
        Ok(()) => println!("MongoDB collections and indexes are ready."),
        Err(err) => {
            eprintln!("Database initialization failed: {err}");
            std::process::exit(1);
        }
    }
}
