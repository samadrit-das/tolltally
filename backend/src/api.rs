use axum::{
    body::to_bytes,
    extract::Request,
    http::{header, StatusCode},
    middleware::Next,
    response::{IntoResponse, Response},
    Json,
};
use chrono::{DateTime, NaiveDate, Utc};
use mongodb::bson::{self, Bson};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};

pub type Error = (StatusCode, String);
pub static PROCESSING: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());
pub const PROCESSING_WORKERS: usize = 5;

pub fn log(event: &str, details: Value) {
    let timestamp = Utc::now().to_rfc3339();
    eprintln!(
        "[{timestamp}] {event}: {}",
        details.get("summary").unwrap_or(&details)
    );
    if let Err(error) = append_log(&json!({"time": timestamp, "event": event, "details": details}))
    {
        eprintln!("[{timestamp}] Could not write TollTally log: {error}");
    }
}

fn append_log(record: &Value) -> std::io::Result<()> {
    use std::io::Write;
    static LOG: std::sync::Mutex<()> = std::sync::Mutex::new(());
    let _guard = LOG.lock().unwrap_or_else(|error| error.into_inner());
    let path = std::env::var_os("TOLLTALLY_LOG_FILE").unwrap_or_else(|| "tolltally.log".into());
    let mut file = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(path)?;
    writeln!(file, "{record}")
}

pub fn internal(error: impl std::fmt::Display) -> Error {
    eprintln!("Backend operation failed: {error}");
    (
        StatusCode::INTERNAL_SERVER_ERROR,
        "Backend operation failed".into(),
    )
}

pub fn bad(message: impl Into<String>) -> Error {
    (StatusCode::BAD_REQUEST, message.into())
}

pub fn not_found(message: &str) -> Error {
    (StatusCode::NOT_FOUND, message.into())
}

pub fn day(value: &str) -> Result<NaiveDate, Error> {
    let date = NaiveDate::parse_from_str(value, "%Y-%m-%d")
        .map_err(|_| bad("Date must be YYYY-MM-DD (UTC)"))?;
    if date.to_string() != value {
        return Err(bad("Date must be YYYY-MM-DD (UTC)"));
    }
    Ok(date)
}

pub fn midnight(date: NaiveDate) -> bson::DateTime {
    bson::DateTime::from_millis(
        date.and_time(chrono::NaiveTime::MIN)
            .and_utc()
            .timestamp_millis(),
    )
}

pub fn timestamp(value: &Bson) -> Option<DateTime<Utc>> {
    match value {
        Bson::DateTime(value) => DateTime::from_timestamp_millis(value.timestamp_millis()),
        Bson::String(value) => DateTime::parse_from_rfc3339(value).ok().map(|t| t.to_utc()),
        _ => None,
    }
}

pub fn number(value: Option<&Bson>) -> Option<f64> {
    match value? {
        Bson::Double(value) if value.is_finite() => Some(*value),
        Bson::Int32(value) => Some(f64::from(*value)),
        Bson::Int64(value) => Some(*value as f64),
        _ => None,
    }
}

pub fn gps_point(vehicle: &str, time: DateTime<Utc>, latitude: f64, longitude: f64) -> Value {
    json!({
        "vehicle_id": vehicle,
        "timestamp": time.to_rfc3339(),
        "latitude": latitude,
        "longitude": longitude,
    })
}

pub fn fingerprint(parts: &[&str]) -> String {
    let mut hash = Sha256::new();
    for part in parts {
        hash.update((part.len() as u64).to_be_bytes());
        hash.update(part.as_bytes());
    }
    hash.finalize()
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

pub async fn json_errors(request: Request, next: Next) -> Response {
    let response = next.run(request).await;
    let status = response.status();
    if !status.is_client_error() && !status.is_server_error() {
        return response;
    }
    let code = match status {
        StatusCode::BAD_REQUEST => "INVALID_INPUT",
        StatusCode::NOT_FOUND => "NOT_FOUND",
        StatusCode::CONFLICT => "CONFLICT",
        StatusCode::UNPROCESSABLE_ENTITY => "INVALID_DATA",
        StatusCode::PAYLOAD_TOO_LARGE => "PAYLOAD_TOO_LARGE",
        StatusCode::TOO_MANY_REQUESTS => "RATE_LIMIT",
        StatusCode::BAD_GATEWAY => "UPSTREAM_FAILURE",
        StatusCode::GATEWAY_TIMEOUT => "UPSTREAM_TIMEOUT",
        StatusCode::INTERNAL_SERVER_ERROR => "INTERNAL_ERROR",
        _ => "REQUEST_FAILED",
    };
    let (mut parts, body) = response.into_parts();
    let message = to_bytes(body, 8192)
        .await
        .ok()
        .and_then(|bytes| String::from_utf8(bytes.to_vec()).ok())
        .filter(|message| !message.is_empty())
        .unwrap_or_else(|| status.canonical_reason().unwrap_or("Request failed").into());
    let body = Json(json!({"error": {"code": code, "message": message, "details": null}}))
        .into_response()
        .into_body();
    parts.headers.remove(header::CONTENT_LENGTH);
    parts.headers.insert(
        header::CONTENT_TYPE,
        header::HeaderValue::from_static("application/json"),
    );
    Response::from_parts(parts, body)
}
