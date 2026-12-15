#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    dotenvy::dotenv().ok();
    let db = tolltally::db_init::connect_and_init().await?;
    tolltally::recover_interrupted_imports(&db).await?;
    let host = std::env::var("HOST").unwrap_or_else(|_| "127.0.0.1".into());
    let port = std::env::var("PORT").unwrap_or_else(|_| "8080".into());
    let listener = tokio::net::TcpListener::bind(format!("{host}:{port}")).await?;
    println!("TollTally API listening on {}", listener.local_addr()?);
    tolltally::start_processing_worker(db.clone());
    axum::serve(listener, tolltally::app(db)).await?;
    Ok(())
}
