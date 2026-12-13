mod api;
mod dashboard;
mod day2_routes;
mod day3_routes;
pub mod db_init;
mod import_routes;
mod processing_jobs;

pub use processing_jobs::start as start_processing_worker;
mod toll_routes;
mod trip_tolls;

use axum::{
    extract::DefaultBodyLimit,
    http::{header, HeaderValue, Method},
    middleware,
    routing::{get, post},
    Router,
};
use mongodb::Database;
use tower_http::cors::CorsLayer;

pub fn app(db: Database) -> Router {
    let read = Router::new()
        .route("/summary", get(dashboard::summary))
        .route("/vehicles", get(dashboard::vehicles))
        .route("/vehicles/{id}", get(dashboard::vehicle))
        .route("/vehicles/{id}/trips", get(dashboard::vehicle_trips))
        .route("/trips", get(dashboard::trips))
        .route("/trips/{id}", get(dashboard::trip))
        .route("/tolls", get(dashboard::tolls))
        .route("/tolls/{id}", get(dashboard::toll))
        .route("/imports", get(dashboard::reports))
        .route("/imports/{id}/report", get(import_routes::download_report))
        .route(
            "/processing/jobs",
            get(processing_jobs::list).post(processing_jobs::create),
        )
        .route(
            "/processing/jobs/{id}/report",
            get(processing_jobs::download),
        )
        .route("/exports/trips", get(dashboard::export_trips))
        .route("/exports/tolls", get(dashboard::export_tolls))
        .route("/exports/daily-summary", get(dashboard::export_daily))
        .route("/processing/status", get(dashboard::status));
    let uploads = Router::new()
        .route("/imports/vehicles", post(import_routes::upload_vehicles))
        .route("/imports/gps", post(import_routes::upload_gps))
        .route(
            "/api/import/upload/vehicles",
            post(import_routes::upload_vehicles),
        )
        .route("/api/import/upload/gps", post(import_routes::upload_gps))
        .route(
            "/api/imports/vehicles",
            post(import_routes::upload_vehicles),
        )
        .route("/api/imports/gps", post(import_routes::upload_gps))
        .layer(DefaultBodyLimit::max(import_routes::MAX_UPLOAD + 64 * 1024));
    let origins: Vec<HeaderValue> = std::env::var("CORS_ORIGINS")
        .unwrap_or_else(|_| "http://localhost:3000,http://127.0.0.1:3000".into())
        .split(',')
        .filter_map(|origin| origin.trim().parse().ok())
        .collect();
    Router::new()
        .merge(read.clone())
        .nest("/api", read)
        .merge(uploads)
        .route("/api/import/vehicles", post(import_routes::import_vehicles))
        .route("/api/import/gps", post(import_routes::import_gps))
        .route("/api/import/reports", get(dashboard::reports))
        .route(
            "/api/tollguru/calculate",
            post(toll_routes::calculate_tolls),
        )
        .route("/api/tolls/process", post(trip_tolls::process))
        .route("/api/trips/detect", post(day2_routes::detect_trips))
        .route("/api/day3/analyze", get(day3_routes::analyze_vehicle))
        .with_state(db)
        .layer(middleware::from_fn(api::json_errors))
        .layer(
            CorsLayer::new()
                .allow_origin(origins)
                .allow_methods([Method::GET, Method::POST])
                .allow_headers([header::CONTENT_TYPE, header::ACCEPT]),
        )
}
