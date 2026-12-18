use crate::{
    api::{self, Error},
    dashboard::csv_response,
    trip_tolls::{self, ProcessRequest},
};
use axum::{
    extract::{Path, State},
    http::StatusCode,
    response::{
        sse::{Event, KeepAlive, Sse},
        IntoResponse, Response,
    },
    Json,
};
use futures::{stream, StreamExt, TryStreamExt};
use mongodb::{
    bson::{doc, oid::ObjectId, DateTime, Document},
    Database,
};
use serde_json::{json, Value};
use std::{
    convert::Infallible,
    sync::{
        atomic::{AtomicBool, Ordering},
        LazyLock,
    },
    time::Duration,
};

static WORKER_STARTED: AtomicBool = AtomicBool::new(false);
static JOB_CHANGES: LazyLock<tokio::sync::watch::Sender<()>> =
    LazyLock::new(|| tokio::sync::watch::Sender::new(()));
pub fn start(db: Database) {
    if WORKER_STARTED.swap(true, Ordering::AcqRel) {
        return;
    }
    tokio::spawn(async move {
        let mut changes = JOB_CHANGES.subscribe();
        let mut retry_delay = Duration::from_secs(2);
        loop {
            match run_job(&db).await {
                Ok(true) => retry_delay = Duration::from_secs(2),
                Ok(false) => {
                    retry_delay = Duration::from_secs(2);
                    tokio::select! {
                        _ = changes.changed() => {},
                        _ = tokio::time::sleep(Duration::from_secs(2)) => {},
                    }
                }
                Err((_, error)) => {
                    api::log("toll_worker_error", json!({"reason": error}));
                    tokio::time::sleep(retry_delay).await;
                    retry_delay = (retry_delay * 2).min(Duration::from_secs(30));
                }
            }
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
    JOB_CHANGES.send_replace(());
    api::log(
        "toll_job_queued",
        json!({"job_id": id.to_hex(), "total": total}),
    );
    Ok((StatusCode::ACCEPTED, Json(json!({"id": id.to_hex()}))))
}

async fn run_job(db: &Database) -> Result<bool, Error> {
    let Ok(_processing) = api::PROCESSING.try_lock() else {
        return Ok(false);
    };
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
    let id = job.get_object_id("_id").map_err(api::internal)?;
    let job_key = doc! {"_id": id};
    if job.get_str("status").ok() == Some("queued") {
        jobs.update_one(
            job_key.clone(),
            doc! {"$set": {"status": "running", "started_at": DateTime::now()}},
        )
        .await
        .map_err(api::internal)?;
        JOB_CHANGES.send_replace(());
    }
    let (client, url) = trip_tolls::client()?;
    let filter = job.get_document("filter").map_err(api::internal)?;
    let budget = trip_tolls::CallBudget::new(usize::MAX);
    crate::ticket_splitting::guard_boundaries(db, &client, &url, filter, &budget).await?;
    let active_total = db.collection::<Document>("trips").count_documents(filter.clone())
        .await.map_err(api::internal)? as i64;
    jobs.update_one(job_key.clone(), doc! {"$set": {"total": active_total}})
        .await.map_err(api::internal)?;
    // A later trip can finish before an earlier one. Resume from the recorded
    // trip IDs rather than the greatest ID, which may be beyond unfinished work.
    let pending = db
        .collection::<Document>("trips")
        .aggregate([
            doc! {"$match": filter},
            doc! {"$sort": {"_id": 1}},
            doc! {"$lookup": {
                "from": "processing_job_results", "localField": "_id", "foreignField": "trip_key",
                "pipeline": [{"$match": {"job_id": id}}, {"$project": {"_id": 1}}], "as": "_job_result",
            }},
            doc! {"$match": {"_job_result.0": {"$exists": false}}},
            doc! {"$unset": "_job_result"},
        ])
        .await
        .map_err(api::internal)?;
    let mut workers = pending
        .take_while(|_| futures::future::ready(!budget.is_stopped()))
        .map(|row| {
            let (client, url, budget, results) = (&client, &url, &budget, &results);
            async move {
                let trip = row.map_err(|error| {
                    budget.stop();
                    api::internal(error)
                })?;
                let key = trip.get("_id").cloned().ok_or_else(|| {
                    budget.stop();
                    api::internal("Trip has no _id")
                })?;
                let result_key = doc! {"job_id": id, "trip_key": key};
                let mut result = trip_tolls::job_trip(db, client, url, &trip, budget).await;
                result.extend(result_key.clone());
                results.update_one(result_key, doc! {"$setOnInsert": result})
                    .upsert(true)
                    .await
                    .map_err(|error| {
                        budget.stop();
                        api::internal(error)
                    })?;
                JOB_CHANGES.send_replace(());
                Ok::<_, Error>(())
            }
        })
        .buffer_unordered(trip_tolls::worker_count());

    let mut first_error = None;
    while let Some(result) = workers.next().await {
        if let Err(error) = result {
            first_error.get_or_insert(error);
        }
    }
    if let Some(error) = first_error {
        return Err(error);
    }
    if budget.is_stopped() {
        jobs.update_one(
            job_key,
            doc! {"$set": {"status": "failed", "finished_at": DateTime::now()}},
        )
        .await
        .map_err(api::internal)?;
        JOB_CHANGES.send_replace(());
        api::log(
            "toll_job_stopped",
            json!({"job_id": id.to_hex(), "reason": "See the failed trip in the result report"}),
        );
    } else {
        let failed = results
            .count_documents(doc! {"job_id": id, "status": "failed"})
            .await
            .map_err(api::internal)?;
        let processed = results
            .count_documents(doc! {"job_id": id})
            .await
            .map_err(api::internal)? as i64;
        let unprocessed = (active_total - processed).max(0);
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
        JOB_CHANGES.send_replace(());
        api::log(
            "toll_job_finished",
            json!({"job_id": id.to_hex(), "status": status, "failed": failed}),
        );
    }
    Ok(true)
}

pub async fn list(State(db): State<Database>) -> Result<Json<Vec<Value>>, Error> {
    Ok(Json(job_history(&db).await?))
}

pub async fn events(State(db): State<Database>) -> Result<Response, Error> {
    if !WORKER_STARTED.load(Ordering::Acquire) {
        return Err((
            StatusCode::SERVICE_UNAVAILABLE,
            "Live toll job updates require the standalone TollTally API".into(),
        ));
    }
    // Subscribe before reading the snapshot so a write during the query triggers another update.
    let changes = JOB_CHANGES.subscribe();
    let initial = job_history(&db).await?;
    let updates = stream::unfold((db, changes), |(db, mut changes)| async move {
        changes.changed().await.ok()?;
        // Coalesce bursts from cached trips into a single persisted snapshot.
        tokio::time::sleep(Duration::from_millis(200)).await;
        changes.borrow_and_update();
        let jobs = job_history(&db).await.ok()?;
        Some((Ok::<_, Infallible>(jobs_event(jobs)), (db, changes)))
    });
    let events = stream::once(async move { Ok(jobs_event(initial).retry(Duration::from_secs(3))) })
        .chain(updates);
    Ok((
        [("x-accel-buffering", "no")],
        Sse::new(events).keep_alive(KeepAlive::new().interval(Duration::from_secs(15))),
    )
        .into_response())
}

fn jobs_event(jobs: Vec<Value>) -> Event {
    Event::default()
        .event("jobs")
        .data(Value::Array(jobs).to_string())
}

async fn job_history(db: &Database) -> Result<Vec<Value>, Error> {
    let mut jobs = db
        .collection::<Document>("processing_jobs")
        .aggregate([
            doc! {"$sort": {"_id": -1}},
            doc! {"$limit": 30},
            doc! {"$lookup": {
                "from": "processing_job_results", "localField": "_id", "foreignField": "job_id", "as": "counts",
                "pipeline": [{"$group": {"_id": null, "processed": {"$sum": 1},
                    "tolls_saved": {"$sum": "$toll_count"},
                    "failed": {"$sum": {"$cond": [{"$eq": ["$status", "failed"]}, 1, 0]}}}}]
            }},
            doc! {"$project": {"vehicles": 1, "status": 1, "total": 1,
                "processed": {"$toLong": {"$ifNull": [{"$first": "$counts.processed"}, 0]}},
                "tolls_saved": {"$toLong": {"$ifNull": [{"$first": "$counts.tolls_saved"}, 0]}},
                "failed": {"$toLong": {"$ifNull": [{"$first": "$counts.failed"}, 0]}}
            }},
        ])
        .await
        .map_err(api::internal)?;
    let mut output = Vec::new();
    while let Some(job) = jobs.try_next().await.map_err(api::internal)? {
        let id = job.get_object_id("_id").map_err(api::internal)?;
        output.push(json!({"id": id.to_hex(), "status": job.get_str("status").ok(), "vehicles": job.get_str("vehicles").ok(),
            "total": job.get_i64("total").unwrap_or_default(), "processed": job.get_i64("processed").unwrap_or_default(),
            "tolls_saved": job.get_i64("tolls_saved").unwrap_or_default(),
            "failed": job.get_i64("failed").unwrap_or_default()}));
    }
    Ok(output)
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
