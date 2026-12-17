use axum::{extract::Query, routing::post, Json, Router};
use mongodb::{
    bson::{doc, oid::ObjectId, DateTime, Document},
    Client, Database,
};
use serde_json::{json, Value};
use std::{
    collections::HashMap,
    sync::{atomic::{AtomicUsize, Ordering}, Arc},
    time::Duration,
};

const ID: &str = "00905418743926523";
const GPS: &str =
    "latitude,longitude,timestamp\n40,-74,2026-12-01T00:00:00Z\n40.1,-74.1,2026-12-01T00:30:00Z\n";
const SLOW_GPS: &str =
    "latitude,longitude,timestamp\n42,-74,2026-12-01T00:00:00Z\n42.1,-74.1,2026-12-01T00:30:00Z\n";

async fn seed(db: &Database) {
    tolltally::db_init::init_db(db).await.unwrap();
    db.collection::<Document>("vehicles").insert_many([
        doc! {"vehicle_id": ID, "vehicle_type": "3AxlesTruck", "axle_count": 3, "name": "Depot hauler", "license_plate": "HQ1", "height": 4},
        doc! {"vehicle_id": "002", "vehicle_type": "2AxlesAuto", "axle_count": 2},
    ]).await.unwrap();
    let start = DateTime::parse_rfc3339_str("2026-12-01T00:00:00Z").unwrap();
    let end = DateTime::parse_rfc3339_str("2026-12-01T00:30:00Z").unwrap();
    db.collection::<Document>("trips").insert_many([
        doc! {"trip_id": "priced", "vehicle_id": ID, "trip_number": 1, "date": "2026-12-01", "start_time": start, "end_time": end,
            "distance_km": 100.0, "status": "completed", "toll_count": 1, "toll_cost": 10.0, "currency": "USD", "tollguru_type": "3AxlesTruck", "request_hash": "previous",
            "cost_by_currency": [{"currency": "USD", "cost": 10.0}], "gps_csv": GPS},
        doc! {"trip_id": "free", "vehicle_id": ID, "trip_number": 2, "date": "2026-12-01", "start_time": end, "distance_km": 30.0,
            "status": "completed", "toll_count": 0, "toll_cost": 0.0, "tollguru_type": "3AxlesTruck"},
        doc! {"trip_id": "failed", "vehicle_id": ID, "trip_number": 1, "start": "2026-12-01T20:30:00-05:00", "end": "2026-12-01T20:55:00-05:00", "distance_km": 50.0,
            "status": "failed", "toll_count": 0, "toll_cost": 0.0, "tollguru_type": "3AxlesTruck"},
        doc! {"trip_id": "foreign", "vehicle_id": "002", "trip_number": 1, "date": "2026-12-01", "start_time": end, "distance_km": 25.0,
            "status": "completed", "toll_count": 1, "toll_cost": 3.0, "currency": "CAD", "tollguru_type": "2AxlesAuto"},
        doc! {"trip_id": "mixed", "vehicle_id": ID, "trip_number": 2, "date": "2026-12-02", "distance_km": 70.0,
            "status": "completed", "toll_count": 3, "cost_by_currency": [{"currency": "CAD", "cost": 7.0}, {"currency": "USD", "cost": 4.0}], "tollguru_type": "3AxlesTruck", "request_hash": "mixed-prices"},
        doc! {"trip_id": "retired", "vehicle_id": ID, "date": "2026-12-01", "status": "superseded", "toll_count": 9},
    ]).await.unwrap();
    db.collection::<Document>("tolls").insert_many([
        doc! {"trip_id": "priced", "toll_id": "previous-toll", "request_hash": "previous", "event_number": 1, "charge": 10.0, "currency": "USD"},
        doc! {"trip_id": "mixed", "toll_id": "mixed-cad", "request_hash": "mixed-prices", "event_number": 1, "charge": 7.0, "currency": "CAD"},
        doc! {"trip_id": "mixed", "toll_id": "mixed-usd-1", "request_hash": "mixed-prices", "event_number": 2, "charge": 1.0, "currency": "USD"},
        doc! {"trip_id": "mixed", "toll_id": "mixed-usd-2", "request_hash": "mixed-prices", "event_number": 3, "charge": 3.0, "currency": "USD"},
    ]).await.unwrap();
    db.collection::<Document>("gps_points").insert_many([
        doc! {"vehicle_id": ID, "timestamp": "2026-12-01T00:00:00Z", "timestamp_utc": start, "latitude": 40.0, "longitude": -74.0},
        doc! {"vehicle_id": ID, "timestamp": "2026-12-02T12:00:00Z", "latitude": 41.0, "longitude": -75.0},
    ]).await.unwrap();
}

async fn serve(router: Router) -> (String, tokio::task::JoinHandle<()>) {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let base = format!("http://{}", listener.local_addr().unwrap());
    (
        base,
        tokio::spawn(async move { axum::serve(listener, router).await.unwrap() }),
    )
}

async fn cross_midnight_detection(db: &Database, base: &str) {
    let vehicle = "cross-midnight-fixture";
    db.collection::<Document>("vehicles")
        .insert_one(doc! {"vehicle_id": vehicle, "vehicle_type": "5AxlesTruck", "axle_count": 5})
        .await.unwrap();
    let start = DateTime::parse_rfc3339_str("2026-12-01T22:00:00Z").unwrap();
    let points = (0..=180).map(|i| {
        let time = DateTime::from_millis(start.timestamp_millis() + i * 120_000);
        doc! {"vehicle_id": vehicle, "timestamp": time, "timestamp_utc": time,
            "latitude": 40.0 + i as f64 * 0.003, "longitude": -74.0}
    });
    db.collection::<Document>("gps_points").insert_many(points).await.unwrap();
    let client = reqwest::Client::new();
    let mut id = None;
    for request in [json!({"vehicles":vehicle,"date":"2026-12-01"}),
        json!({"vehicles":vehicle,"date":"2026-12-02"}),
        json!({"vehicles":vehicle,"from":"2026-12-01","to":"2026-12-02"})] {
        let result = body(client.post(format!("{base}/api/trips/detect")).json(&request)).await;
        assert_eq!(result["total_trips_saved"], 1, "{result}");
        let found = result["vehicles"][0]["trip_ids"][0].as_str().unwrap();
        assert_eq!(id.get_or_insert_with(|| found.to_owned()), found);
    }
    let id = id.unwrap();
    let cache_only = format!("{base}/api/trips/{id}/recalculate?cache_only=true");
    assert_eq!(client.post(&cache_only).send().await.unwrap().status(), 409);
    let result = body(client.post(format!("{base}/api/tolls/process"))
        .json(&json!({"vehicles":vehicle,"max_calls":1}))).await;
    assert_eq!(result["results"][0]["toll_count"], 1);
    let tolls = db.collection::<Document>("tolls");
    assert_eq!(tolls.count_documents(doc! {"trip_id":&id}).await.unwrap(), 1);
    tolls.delete_one(doc! {"trip_id":&id}).await.unwrap();
    let repair = body(client.post(cache_only)).await;
    assert_eq!(repair["api_calls"], 0);
    assert_eq!(repair["cached"], true);
    assert_eq!(tolls.count_documents(doc! {"trip_id":&id}).await.unwrap(), 1);
    let trip = body(client.get(format!("{base}/api/trips/{id}"))).await;
    assert_eq!(trip["date"], "2026-12-01");
    assert_eq!(trip["start_time"], "2026-12-01T22:00:00.000Z");
    assert_eq!(trip["end_time"], "2026-12-02T04:00:00.000Z");
    assert_eq!(trip["priced_vehicle_type"], "5AxlesTruck");
    assert_eq!(db.collection::<Document>("trips").count_documents(doc! {"vehicle_id": vehicle}).await.unwrap(), 1);
}

async fn separate_price_scenarios(db: &Database, base: &str) {
    let vehicle = "price-bases-fixture";
    db.collection::<Document>("vehicles").insert_one(doc! {"vehicle_id": vehicle, "vehicle_type":"5AxlesTruck"}).await.unwrap();
    let mut charges = Vec::new();
    for (id, status, count) in [("authoritative", "completed", 1), ("historical", "completed", 1),
        ("free", "completed", 0), ("failed", "failed", 1), ("retired", "superseded", 1)] {
        let mut trip = doc! {"trip_id":format!("bases-{id}"),"vehicle_id":vehicle,"date":"2026-12-01",
            "status":status,"toll_count":count,"currency":"USD"};
        match id {
            "authoritative" => trip.extend(doc! {"minimum_toll_cost":7.0,"maximum_toll_cost":15.0,"express_lane_toll":2.0,
                "minimum_with_express":9.0,"maximum_with_express":17.0,"pricing_source":"provider_route"}),
            "historical" => trip.extend(doc! {"comparable_minimum_toll":3.0,"toll_price_range":{"min":2.0,"max":900.0,"currency":"USD"}}),
            "failed" | "retired" => trip.extend(doc! {"minimum_toll_cost":100.0,"maximum_toll_cost":200.0}),
            _ => {}
        }
        charges.push(trip);
    }
    db.collection::<Document>("trips").insert_many(charges).await.unwrap();
    let client = reqwest::Client::new();
    let get = |path: &str| client.get(format!("{base}{path}"));
    let summary = body(get(&format!("/api/summary?vehicle={vehicle}"))).await;
    let expected = &summary["pricing_scenarios"];
    assert_eq!(expected["minimum_toll_cost"]["totals_by_currency"][0]["cost"], 10.0);
    assert_eq!(expected["maximum_toll_cost"]["totals_by_currency"][0]["cost"], 15.0);
    assert_eq!(expected["maximum_toll_cost"]["unknown_trips"], 1);
    assert_eq!(expected["maximum_with_express"]["totals_by_currency"][0]["cost"], 17.0);
    let details = body(get(&format!("/api/vehicles/{vehicle}/overview"))).await;
    assert_eq!(details["metrics"]["pricing_scenarios"], *expected);
    let historic = body(get("/api/trips/bases-historical")).await;
    assert_eq!(historic["minimum_toll_cost"], 3.0);
    assert!(historic["maximum_toll_cost"].is_null());
    assert!(historic["toll_price_range"].is_null());
    let csv = get(&format!("/api/exports/trips?vehicle={vehicle}")).send().await.unwrap().error_for_status().unwrap().text().await.unwrap();
    assert!(csv.starts_with("trip_id,") && csv.lines().next().unwrap().contains("minimum_toll_cost,maximum_toll_cost"));
}

#[derive(Default)]
struct MockConcurrency {
    active: AtomicUsize,
    peak: AtomicUsize,
    calls: AtomicUsize,
    release_slow: tokio::sync::Notify,
}

async fn parallel_pricing(db: &Database, base: &str, upstream: &MockConcurrency) {
    let vehicle = "parallel-fixture";
    db.collection::<Document>("vehicles")
        .insert_one(doc! {"vehicle_id": vehicle, "vehicle_type": "5AxlesTruck"})
        .await.unwrap();
    let trips = db.collection::<Document>("trips");
    trips.insert_many((0..9).map(|index| doc! {"trip_id": format!("parallel-{index}"), "vehicle_id": vehicle,
        "status": "detected", "tollguru_type": "5AxlesTruck", "date": "2026-12-01",
        "gps_csv": if index == 0 { SLOW_GPS } else { GPS }}))
        .await.unwrap();
    upstream.calls.store(0, Ordering::SeqCst);
    upstream.peak.store(0, Ordering::SeqCst);
    let client = reqwest::Client::new();
    let price = |max_calls| client.post(format!("{base}/api/tolls/process"))
        .json(&json!({"vehicles": vehicle, "max_calls": max_calls}));
    let running = tokio::spawn(body(price(7)));
    let advanced = tokio::time::timeout(Duration::from_secs(5), async {
        while upstream.calls.load(Ordering::SeqCst) < 6 {
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
    }).await;
    upstream.release_slow.notify_one();
    let first = running.await.unwrap();
    assert!(advanced.is_ok(), "the sixth request waited for the slow first request");
    assert_eq!(first["api_calls"], 7);
    let results = first["results"].as_array().unwrap();
    assert_eq!(results.iter().filter(|row| row["status"] == "completed").count(), 7);
    assert_eq!(results.iter().filter(|row| row["status"] == "deferred").count(), 2);
    assert_eq!(upstream.calls.load(Ordering::SeqCst), 7);
    let peak = upstream.peak.load(Ordering::SeqCst);
    assert!((2..=5).contains(&peak), "upstream peak concurrency was {peak}");
    let cached = body(price(0)).await;
    assert_eq!(cached["api_calls"], 0);
    assert_eq!(upstream.calls.load(Ordering::SeqCst), 7);
    assert_eq!(db.collection::<Document>("tolls").count_documents(doc! {"vehicle_id": vehicle}).await.unwrap(), 7);
}

async fn background_pricing_resumes_with_out_of_order_results(db: &Database, upstream: &MockConcurrency) {
    let vehicle = "rolling-background-fixture";
    db.collection::<Document>("vehicles")
        .insert_one(doc! {"vehicle_id": vehicle, "vehicle_type": "5AxlesTruck"})
        .await.unwrap();
    let trips = db.collection::<Document>("trips");
    let ids: Vec<_> = (0..9).map(|_| ObjectId::new()).collect();
    trips.insert_many(ids.iter().enumerate().map(|(index, id)| doc! {
        "_id": id, "trip_id": format!("rolling-{index}"), "vehicle_id": vehicle,
        "status": "detected", "tollguru_type": "5AxlesTruck", "date": "2026-12-01",
        "gps_csv": if index == 0 { SLOW_GPS } else { GPS },
    })).await.unwrap();
    let job_id = ObjectId::new();
    let results = db.collection::<Document>("processing_job_results");
    results.insert_one(doc! {"job_id": job_id, "trip_key": ids[8], "trip_id": "rolling-8", "status": "completed"}).await.unwrap();
    let jobs = db.collection::<Document>("processing_jobs");
    jobs.insert_one(doc! {"_id": job_id, "status": "running", "total": 9_i64, "vehicles": vehicle,
        "filter": {"vehicle_id": vehicle, "_id": {"$lte": ids[8]}}}).await.unwrap();

    upstream.calls.store(0, Ordering::SeqCst);
    tolltally::start_processing_worker(db.clone());
    let advanced = tokio::time::timeout(Duration::from_secs(5), async {
        while upstream.calls.load(Ordering::SeqCst) < 6 || results.count_documents(doc! {"job_id": job_id}).await.unwrap() < 5 {
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
    }).await;
    let slow_completed = results.count_documents(doc! {"job_id": job_id, "trip_key": ids[0]}).await.unwrap();
    upstream.release_slow.notify_one();
    assert!(advanced.is_ok(), "the worker did not advance and checkpoint past the slow first trip");
    assert_eq!(slow_completed, 0);
    tokio::time::timeout(Duration::from_secs(5), async {
        loop {
            let job = jobs.find_one(doc! {"_id": job_id}).await.unwrap().unwrap();
            if job.get_str("status").unwrap() != "running" {
                assert_eq!(job.get_str("status").unwrap(), "completed");
                break;
            }
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
    }).await.unwrap();
    assert_eq!(results.count_documents(doc! {"job_id": job_id}).await.unwrap(), 9);
    assert_eq!(upstream.calls.load(Ordering::SeqCst), 8);
}

async fn check(db: Database, base: String) {
    let client = reqwest::Client::new();
    let get = |path: &str| client.get(format!("{base}{path}"));
    let patch = |body| {
        client
            .patch(format!("{base}/api/vehicles/{ID}"))
            .json(&body)
    };
    let bookmark = |id: &str, bookmarked| {
        client.patch(format!("{base}/api/trips/{id}/bookmark")).json(&json!({"bookmarked": bookmarked}))
    };
    let first_charged = body(get("/api/trips?charged=true&limit=1")).await;
    assert_eq!(first_charged["total"], 3);
    assert_eq!(first_charged["items"].as_array().unwrap().len(), 1);
    let charge_ids = body(get("/api/trips?charged=true")).await;
    let charged: Vec<_> = charge_ids["items"].as_array().unwrap().iter().map(|trip| trip["trip_id"].as_str().unwrap()).collect();
    assert!(charged.contains(&"priced") && charged.contains(&"foreign") && charged.contains(&"mixed"));
    let mixed = charge_ids["items"].as_array().unwrap().iter().find(|trip| trip["trip_id"] == "mixed").unwrap();
    assert_eq!(mixed["toll_charge_ranges"], json!([
        {"currency": "CAD", "min": 7.0, "max": 7.0}, {"currency": "USD", "min": 1.0, "max": 3.0},
    ]));
    assert_eq!(body(get("/api/trips/free")).await["bookmarked"], false);
    assert_eq!(body(bookmark("free", true)).await["bookmarked"], true);
    assert_eq!(body(bookmark("free", true)).await["bookmarked"], true);
    assert_eq!(body(bookmark("failed", true)).await["bookmarked"], true);
    assert_eq!(body(get("/api/trips/free")).await["bookmarked"], true);
    assert_eq!(body(get("/api/trips?bookmarked=true")).await["total"], 2);
    assert_eq!(body(get("/api/trips?bookmarked=true&charged=true")).await["total"], 0);
    assert_eq!(body(bookmark("free", false)).await["bookmarked"], false);
    assert_eq!(body(get("/api/trips?bookmarked=true")).await["total"], 1);
    assert_eq!(bookmark("retired", true).send().await.unwrap().status(), 404);
    let single = body(get(
        "/api/toll-explorer/by-date?from=2026-12-01&to=2026-12-01",
    ))
    .await;
    let day = &single["items"][0]["metrics"];
    assert_eq!(day["trip_count"], 3);
    assert_eq!(day["vehicle_count"], 2);
    assert_eq!(day["toll_count"], 2);
    assert_eq!(day["distance_km"], 155.0);
    assert_eq!(
        day["totals_by_currency"],
        json!([{"currency": "CAD", "cost": 3.0}, {"currency": "USD", "cost": 10.0}])
    );
    let range = body(get(
        "/api/toll-explorer/by-date?from=2026-12-01&to=2026-12-02&limit=1",
    ))
    .await;
    assert_eq!(range["total"], 2);
    assert_eq!(range["items"][0]["date"], "2026-12-02");
    assert_eq!(range["items"][0]["metrics"]["unpriced_trips"], 1);
    assert_eq!(range["items"][0]["metrics"]["toll_count"], 3);
    let children = body(get("/api/toll-explorer/dates/2026-12-01/vehicles")).await;
    assert_eq!(children["items"][0]["vehicle_id"], "002");
    assert_eq!(children["items"][1]["vehicle"]["name"], "Depot hauler");
    let vehicle_days = body(get(&format!(
        "/api/toll-explorer/by-vehicle?vehicle_id={ID}"
    )))
    .await;
    assert_eq!(vehicle_days["total"], 2);
    assert_eq!(
        body(get(&format!(
            "/api/vehicles/{ID}/trips?from=2026-12-02&to=2026-12-02"
        )))
        .await["total"],
        2
    );

    let overview = body(get(&format!("/api/vehicles/{ID}/overview"))).await;
    assert_eq!(
        overview["vehicle"]["latest_gps_timestamp"],
        "2026-12-02T12:00:00.000Z"
    );
    assert_eq!(overview["metrics"]["distance_km"], 250.0);
    assert_eq!(
        overview["metrics"]["average_costs"],
        json!([{"currency":"USD", "cost":10.0, "trip_count":1}])
    );
    assert_eq!(overview["active_dates"], 2);
    let one_currency = body(get(&format!(
        "/api/vehicles/{ID}/overview?from=2026-12-01&to=2026-12-01"
    )))
    .await;
    assert_eq!(
        one_currency["metrics"]["average_costs"],
        json!([{"currency":"USD", "cost":5.0, "trip_count":2}])
    );
    assert_eq!(body(get("/api/trips/free")).await["toll_cost"], 0.0);
    let missing = body(get("/api/trips/failed")).await;
    assert!(missing["route_geometry"].is_null());
    assert_eq!(missing["status"], "failed");
    assert!(missing["toll_cost"].is_null());
    assert_eq!(
        body(get("/api/trips/priced")).await["route_geometry"]["coordinates"],
        json!([[-74.0, 40.0], [-74.1, 40.1]])
    );
    assert_eq!(
        get("/api/toll-explorer/by-date?from=2026-12-02&to=2026-12-01")
            .send()
            .await
            .unwrap()
            .status(),
        400
    );
    assert_eq!(
        body(get(
            "/api/toll-explorer/by-date?from=2026-12-03&to=2026-12-03"
        ))
        .await["items"],
        json!([])
    );

    assert_eq!(
        patch(json!({"axles":5})).send().await.unwrap().status(),
        400
    );
    assert_eq!(
        patch(json!({"vehicle_type":"unknown"}))
            .send()
            .await
            .unwrap()
            .status(),
        400
    );
    assert_eq!(
        patch(json!({"vehicle_id":"123"}))
            .send()
            .await
            .unwrap()
            .status(),
        422
    );
    let vehicle = body(patch(
        json!({"vehicle_type":"5AxlesTruck", "axles":5, "name":"Hauler East"}),
    ))
    .await;
    assert_eq!(vehicle["vehicle_id"], ID);
    assert_eq!(vehicle["axle_count"], 5);
    assert_eq!(vehicle["height"], 4);
    assert_eq!(vehicle["license_plate"], "HQ1");
    assert!(vehicle["updated_at"].is_string());
    let stale = body(get("/api/trips/priced")).await;
    assert_eq!(stale["toll_pricing_stale"], true);
    assert_eq!(stale["toll_cost"], 10.0);
    assert_eq!(stale["tolls"][0]["toll_id"], "previous-toll");
    assert_eq!(
        db.collection::<Document>("api_responses")
            .count_documents(doc! {})
            .await
            .unwrap(),
        0
    );
    let recalculate = || client.post(format!("{base}/api/trips/priced/recalculate"));
    assert_eq!(body(recalculate()).await["api_calls"], 1);
    let priced = body(get("/api/trips/priced")).await;
    assert_eq!(priced["toll_pricing_stale"], false);
    assert_eq!(priced["priced_vehicle_type"], "5AxlesTruck");
    assert_eq!(
        priced["toll_price_range"],
        json!({"min":15.0,"max":18.0,"currency":"USD"})
    );
    assert_eq!(priced["tolls"][0]["payment_rates"]["cashCost"], 18.0);
    let trips = body(get("/api/trips")).await;
    let items = trips["items"].as_array().unwrap();
    let range_for = |id: &str| &items.iter().find(|trip| trip["trip_id"] == id).unwrap()["toll_charge_ranges"];
    assert_eq!(*range_for("priced"), json!([{"currency": "USD", "min": 15.0, "max": 15.0}]));
    assert_eq!(*range_for("free"), json!([]));
    assert_eq!(body(recalculate()).await["api_calls"], 0);
    assert_eq!(
        db.collection::<Document>("tolls")
            .count_documents(doc! {"trip_id":"priced"})
            .await
            .unwrap(),
        2
    );
    assert_eq!(
        db.collection::<Document>("trip_toll_history")
            .count_documents(doc! {"request_hash":"previous"})
            .await
            .unwrap(),
        1
    );
    db.collection::<Document>("trips")
        .insert_one(doc! {"trip_id": "gps-only", "vehicle_id": ID, "status": "detected",
            "start": "2026-12-01T00:00:00Z", "end": "2026-12-02T12:00:00Z"})
        .await
        .unwrap();
    let gps_only = body(get("/api/trips/gps-only")).await;
    assert_eq!(gps_only["route_geometry"]["coordinates"], json!([[-74.0, 40.0], [-75.0, 41.0]]));
}

async fn body(request: reqwest::RequestBuilder) -> Value {
    let result = request.send().await.unwrap();
    let status = result.status();
    let data: Value = result.json().await.unwrap();
    assert!(status.is_success(), "{status}: {data}");
    data
}

#[tokio::test]
#[ignore = "requires a local MongoDB server"]
async fn explorer_uses_mongodb_and_versions_pricing() {
    let uri = std::env::var("TOLLTALLY_TEST_MONGO_URI")
        .unwrap_or_else(|_| "mongodb://127.0.0.1:27017/?serverSelectionTimeoutMS=3000".into());
    let client = Client::with_uri_str(&uri).await.unwrap();
    let db = client.database(&format!(
        "tolltally_explorer_test_{}",
        ObjectId::new().to_hex()
    ));
    let metrics = Arc::new(MockConcurrency::default());
    let mock_metrics = metrics.clone();
    let (stub, upstream) = serve(Router::new().route("/", post(move |Query(query): Query<HashMap<String, String>>, csv: String| {
        let metrics = mock_metrics.clone();
        async move {
            assert_eq!(serde_json::from_str::<Value>(&query["vehicle"]).unwrap()["type"], "5AxlesTruck");
            metrics.calls.fetch_add(1, Ordering::SeqCst);
            let active = metrics.active.fetch_add(1, Ordering::SeqCst) + 1;
            metrics.peak.fetch_max(active, Ordering::SeqCst);
            if csv == SLOW_GPS {
                metrics.release_slow.notified().await;
            }
            tokio::time::sleep(Duration::from_millis(150)).await;
            metrics.active.fetch_sub(1, Ordering::SeqCst);
            Json(json!({"route":{"currency":"USD", "costs":{"minimumTollCost":15,"maximumTollCost":18},
                "tolls":[{"tagCost":15,"cashCost":18,"name":"Fixture plaza"}]}}))
        }
    }))).await;
    std::env::set_var("TOLLGURU_API_URL", stub);
    std::env::set_var("TOLLGURU_API_KEY", "local-fixture-key");
    std::env::set_var("TOLLTALLY_TOLL_WORKERS", "5");
    seed(&db).await;
    let (base, server) = serve(tolltally::app(db.clone())).await;
    let test_db = db.clone();
    let checked = tokio::spawn(async move {
        check(test_db.clone(), base.clone()).await;
        cross_midnight_detection(&test_db, &base).await;
        parallel_pricing(&test_db, &base, &metrics).await;
        separate_price_scenarios(&test_db, &base).await;
        background_pricing_resumes_with_out_of_order_results(&test_db, &metrics).await;
    }).await;
    server.abort();
    upstream.abort();
    db.drop().await.unwrap();
    checked.unwrap();
}
