use crate::{
    api::{self, Error},
    dashboard::csv_response,
    trip_tolls::{self, ProcessRequest},
};
use axum::{
    extract::{Path, State},
    http::StatusCode,
    response::Response,
    Json,
};
use futures::TryStreamExt;
use mongodb::{
    bson::{doc, oid::ObjectId, DateTime, Document},
    Database,
};
use serde_json::{json, Value};
use std::{
    sync::atomic::{AtomicBool, Ordering},
    time::Duration,
};

static WORKER_STARTED: AtomicBool = AtomicBool::new(false);
const BATCH_SIZE: i64 = 25;

pub fn start(db: Database) {
    if WORKER_STARTED.swap(true, Ordering::AcqRel) {
        return;
    }
    tokio::spawn(async move {
        loop {
            match run_batch(&db).await {
                Ok(true) => continue,
                Ok(false) => {}
                Err((_, error)) => api::log("toll_worker_error", json!({"reason": error})),
            }
            tokio::time::sleep(Duration::from_secs(2)).await;
        }
    });
}

pub async fn create(
    State(db): State<Database>,
    Json(request): Json<ProcessRequest>,
) -> Result<(StatusCode, Json<Value>), Error> {
    if !WORKER_STARTED.load(Ordering::Acquire) {
        return Err((
            StatusCode::SERVICE_UNAVAILABLE,
            "Background toll jobs require the running TollTally API service".into(),
        ));
    }
    let mut filter = trip_tolls::trip_filter(&request)?;
    if std::env::var("TOLLGURU_API_KEY")
        .ok()
        .is_none_or(|key| key.trim().is_empty())
    {
        return Err(api::bad("TOLLGURU_API_KEY is missing"));
    }
    trip_tolls::client()?;
    let trips = db.collection::<Document>("trips");
    let latest = trips
        .find_one(filter.clone())
        .sort(doc! {"_id": -1})
        .projection(doc! {"_id": 1})
        .await
        .map_err(api::internal)?
        .ok_or_else(|| api::bad("No saved trips match this selection"))?;
    filter.insert("_id", doc! {"$lte": latest.get("_id").cloned()});
    let total = trips
        .count_documents(filter.clone())
        .await
        .map_err(api::internal)? as i64;
    let id = ObjectId::new();
    db.collection::<Document>("processing_jobs")
        .insert_one(doc! {
            "_id": id, "filter": filter, "vehicles": request.vehicles, "status": "queued",
            "total": total, "created_at": DateTime::now(),
        })
        .await
        .map_err(api::internal)?;
    api::log(
        "toll_job_queued",
        json!({"job_id": id.to_hex(), "total": total}),
    );
    Ok((StatusCode::ACCEPTED, Json(json!({"id": id.to_hex()}))))
}

async fn run_batch(db: &Database) -> Result<bool, Error> {
    let jobs = db.collection::<Document>("processing_jobs");
    let results = db.collection::<Document>("processing_job_results");
    let Some(job) = jobs
        .find_one(doc! {"status": {"$in": ["queued", "running"]}})
        .sort(doc! {"_id": 1})
        .await
        .map_err(api::internal)?
    else {
        return Ok(false);
    };
    let _processing = api::PROCESSING.lock().await;
    let id = job.get_object_id("_id").map_err(api::internal)?;
    let job_key = doc! {"_id": id};
    if job.get_str("status").ok() == Some("queued") {
        jobs.update_one(
            job_key.clone(),
            doc! {"$set": {"status": "running", "started_at": DateTime::now()}},
        )
        .await
        .map_err(api::internal)?;
    }
    let (client, url) = trip_tolls::client()?;
    let mut filter = job.get_document("filter").map_err(api::internal)?.clone();
    if let Some(last) = results
        .find_one(doc! {"job_id": id})
        .sort(doc! {"trip_key": -1})
        .await
        .map_err(api::internal)?
    {
        filter
            .get_document_mut("_id")
            .map_err(api::internal)?
            .insert("$gt", last.get("trip_key").cloned());
    }
    let batch = db
        .collection::<Document>("trips")
        .find(filter)
        .sort(doc! {"_id": 1})
        .limit(BATCH_SIZE)
        .await
        .map_err(api::internal)?
        .try_collect::<Vec<_>>()
        .await
        .map_err(api::internal)?;
    if batch.is_empty() {
        let failed = results
            .count_documents(doc! {"job_id": id, "status": "failed"})
            .await
            .map_err(api::internal)?;
        let processed = results
            .count_documents(doc! {"job_id": id})
            .await
            .map_err(api::internal)? as i64;
        let unprocessed = (job.get_i64("total").unwrap_or_default() - processed).max(0);
        let status = if failed > 0 || unprocessed > 0 {
            "completed_with_errors"
        } else {
            "completed"
        };
        if unprocessed > 0 {
            jobs.update_one(
                job_key.clone(),
                doc! {"$set": {
                    "reason": "Some trips stopped matching the job selection during processing",
                }},
            )
            .await
            .map_err(api::internal)?;
        }
        jobs.update_one(
            job_key,
            doc! {"$set": {"status": status, "finished_at": DateTime::now()}},
        )
        .await
        .map_err(api::internal)?;
        api::log(
            "toll_job_finished",
            json!({"job_id": id.to_hex(), "status": status, "failed": failed}),
        );
        return Ok(true);
    }
    api::log(
        "toll_batch_started",
        json!({"job_id": id.to_hex(), "trips": batch.len()}),
    );
    for trip in batch {
        let key = trip
            .get("_id")
            .cloned()
            .ok_or_else(|| api::internal("Trip has no _id"))?;
        let result_key = doc! {"job_id": id, "trip_key": key};
        let mut result = trip_tolls::job_trip(db, &client, &url, &trip).await;
        let stop = matches!(
            result.get_str("code").ok(),
            Some("CONFIGURATION_ERROR" | "RATE_LIMIT" | "DATABASE_ERROR")
        );
        result.extend(result_key.clone());
        results
            .update_one(result_key, doc! {"$setOnInsert": result})
            .upsert(true)
            .await
            .map_err(api::internal)?;
        if stop {
            jobs.update_one(
                job_key,
                doc! {"$set": {"status": "failed", "finished_at": DateTime::now()}},
            )
            .await
            .map_err(api::internal)?;
            api::log(
                "toll_job_stopped",
                json!({"job_id": id.to_hex(), "reason": "See the failed trip in the result report"}),
            );
            return Ok(true);
        }
    }
    Ok(true)
}

pub async fn list(State(db): State<Database>) -> Result<Json<Vec<Value>>, Error> {
    let mut jobs = db
        .collection::<Document>("processing_jobs")
        .find(doc! {})
        .sort(doc! {"_id": -1})
        .limit(30)
        .await
        .map_err(api::internal)?;
    let results = db.collection::<Document>("processing_job_results");
    let mut output = Vec::new();
    while let Some(job) = jobs.try_next().await.map_err(api::internal)? {
        let id = job.get_object_id("_id").map_err(api::internal)?;
        let processed = results
            .count_documents(doc! {"job_id": id})
            .await
            .map_err(api::internal)?;
        let failed = results
            .count_documents(doc! {"job_id": id, "status": "failed"})
            .await
            .map_err(api::internal)?;
        output.push(json!({"id": id.to_hex(), "status": job.get_str("status").ok(), "vehicles": job.get_str("vehicles").ok(),
            "total": job.get_i64("total").unwrap_or_default(), "processed": processed, "failed": failed}));
    }
    Ok(Json(output))
}

pub async fn download(
    State(db): State<Database>,
    Path(id): Path<String>,
) -> Result<Response, Error> {
    let id = ObjectId::parse_str(id).map_err(|_| api::bad("Invalid job ID"))?;
    let job = db
        .collection::<Document>("processing_jobs")
        .find_one(doc! {"_id": id})
        .await
        .map_err(api::internal)?
        .ok_or_else(|| api::not_found("Toll job not found"))?;
    let status = job.get_str("status").map_err(api::internal)?;
    if matches!(status, "queued" | "running") {
        return Err((StatusCode::CONFLICT, "The toll job is still running".into()));
    }
    let results = db
        .collection::<Document>("processing_job_results")
        .find(doc! {"job_id": id})
        .sort(doc! {"trip_key": 1})
        .await
        .map_err(api::internal)?
        .try_collect::<Vec<_>>()
        .await
        .map_err(api::internal)?;
    let calls = results
        .iter()
        .map(|row| row.get_i64("api_calls").unwrap_or_default())
        .sum::<i64>();
    let elapsed = job
        .get_datetime("started_at")
        .ok()
        .zip(job.get_datetime("finished_at").ok())
        .map(|(start, end)| (end.timestamp_millis() - start.timestamp_millis()) / 1000);
    let mut rows = vec![
        doc! {"status": status, "reason": job.get_str("reason").unwrap_or("Job summary"), "api_calls": calls,
        "total": job.get("total").cloned(), "processed": results.len() as i64, "elapsed_seconds": elapsed},
    ];
    rows.extend(results);
    csv_response(
        "toll-processing-result.csv",
        &[
            ("vehicle_id", "vehicle_id"),
            ("trip_id", "trip_id"),
            ("status", "status"),
            ("code", "code"),
            ("reason", "reason"),
            ("cached", "cached"),
            ("toll_count", "toll_count"),
            ("toll_cost", "toll_cost"),
            ("currency", "currency"),
            ("cost_by_currency", "cost_by_currency"),
            ("api_calls", "api_calls"),
            ("total", "total"),
            ("processed", "processed"),
            ("elapsed_seconds", "elapsed_seconds"),
        ],
        rows,
    )
}
