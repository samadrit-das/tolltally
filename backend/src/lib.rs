mod api;
mod pricing;
mod dashboard;
mod places;
mod day2_routes;
mod day3_routes;
mod explorer;
pub mod db_init;
mod import_routes;
mod processing_jobs;

pub use processing_jobs::start as start_processing_worker;
pub use import_routes::recover_interrupted as recover_interrupted_imports;
mod toll_routes;
mod ticket_splitting;
mod trip_tolls;
mod tollmatch;
mod vehicle_settings;

use axum::{
    extract::DefaultBodyLimit,
    middleware,
    routing::{get, post},
    Router,
};
use mongodb::Database;
use tower_http::cors::{Any, CorsLayer};

pub fn app(db: Database) -> Router {
    let read = Router::new()
        .route("/summary", get(dashboard::summary))
        .route("/summary/headlines", get(dashboard::headlines))
        .route("/summary/latest-date", get(dashboard::latest_reporting_date))
        .route("/vehicles", get(dashboard::vehicles))
        .route("/vehicles/{id}", get(dashboard::vehicle).patch(vehicle_settings::patch_vehicle))
        .route("/vehicles/{id}/trips", get(dashboard::vehicle_trips))
        .route("/vehicles/{id}/overview", get(explorer::overview))
        .route("/toll-explorer/by-date", get(explorer::by_date))
        .route("/toll-explorer/by-vehicle", get(explorer::by_vehicle))
        .route("/toll-explorer/dates/{date}/vehicles", get(explorer::date_vehicles))
        .route("/trips", get(dashboard::trips))
        .route("/trips/{id}", get(dashboard::trip))
        .route("/trips/{id}/bookmark", axum::routing::patch(dashboard::bookmark_trip))
        .route("/tolls", get(dashboard::tolls))
        .route("/tolls/{id}", get(dashboard::toll))
        .route("/imports", get(dashboard::reports))
        .route("/imports/{id}/report", get(import_routes::download_report))
        .route(
            "/processing/jobs",
            get(processing_jobs::list).post(processing_jobs::create),
        )
        .route("/processing/jobs/events", get(processing_jobs::events))
        .route(
            "/processing/jobs/{id}/report",
            get(processing_jobs::download),
        )
        .route("/exports/trips", get(dashboard::export_trips))
        .route("/exports/tolls", get(dashboard::export_tolls))
        .route("/exports/daily-summary", get(dashboard::export_daily))
        .route("/processing/status", get(dashboard::status))
        .merge(tollmatch::routes());
    let vehicle_uploads = Router::new()
        .route("/imports/vehicles", post(import_routes::upload_vehicles))
        .route(
            "/api/import/upload/vehicles",
            post(import_routes::upload_vehicles),
        )
        .route(
            "/api/imports/vehicles",
            post(import_routes::upload_vehicles),
        )
        .layer(DefaultBodyLimit::max(
            import_routes::MAX_VEHICLE_UPLOAD + import_routes::MULTIPART_OVERHEAD,
        ));
    let gps_uploads = Router::new()
        .route("/imports/gps", post(import_routes::upload_gps))
        .route("/api/import/upload/gps", post(import_routes::upload_gps))
        .route("/api/imports/gps", post(import_routes::upload_gps))
        .layer(DefaultBodyLimit::max(
            import_routes::MAX_GPS_UPLOAD + import_routes::MULTIPART_OVERHEAD,
        ));
    Router::new()
        .merge(read.clone())
        .nest("/api", read)
        .merge(vehicle_uploads)
        .merge(gps_uploads)
        .route("/api/import/vehicles", post(import_routes::import_vehicles))
        .route("/api/import/gps", post(import_routes::import_gps))
        .route("/api/import/reports", get(dashboard::reports))
        .route("/api/import/events", get(import_routes::events))
        .route(
            "/api/tollguru/calculate",
            post(toll_routes::calculate_tolls),
        )
        .route("/api/tolls/process", post(trip_tolls::process))
        .route("/api/trips/{id}/recalculate", post(trip_tolls::recalculate))
        .route("/api/trips/detect", post(day2_routes::detect_trips))
        .route("/api/trips/toll-aware", post(ticket_splitting::process))
        .route("/api/day3/analyze", get(day3_routes::analyze_vehicle))
        .with_state(db)
        .layer(middleware::from_fn(api::json_errors))
        .layer(
            CorsLayer::new()
                // The frontend is deployed independently (for example on
                // Netlify), so the API must answer preflight requests from
                // any browser origin. Do not enable credentials with this
                // policy; authentication is not cookie-based.
                .allow_origin(Any)
                .allow_methods(Any)
                .allow_headers(Any),
        )
}
