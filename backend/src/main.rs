mod db_init;
mod import_routes;
mod toll_routes;
use axum::{routing::post, Router};
use std::env;
#[tokio::main]
async fn main() {
    dotenvy::dotenv().ok();

    let db = db_init::connect_and_init().await.expect("MongoDB connection failed");
    let app = Router::new()
        .route("/api/import/vehicles", post(import_routes::import_vehicles))
        .route("/api/import/gps", post(import_routes::import_gps))
        .route(
    "/api/tollguru/calculate",
    axum::routing::post(toll_routes::calculate_tolls),
)
        .with_state(db);
    let listener = tokio::net::TcpListener::bind("0.0.0.0:8080").await.unwrap();
    println!("Import API available on http://localhost:8080");
    axum::serve(listener, app).await.unwrap();
}
