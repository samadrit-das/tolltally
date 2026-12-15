use axum::{extract::Query, routing::post, Json, Router};
use mongodb::{
    bson::{doc, oid::ObjectId, DateTime, Document},
    Client, Database,
};
use serde_json::{json, Value};
use std::collections::HashMap;

const ID: &str = "00905418743926523";
const GPS: &str =
    "latitude,longitude,timestamp\n40,-74,2026-12-01T00:00:00Z\n40.1,-74.1,2026-12-01T00:30:00Z\n";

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
    let (stub, upstream) = serve(Router::new().route("/", post(|Query(query): Query<HashMap<String, String>>| async move {
        assert_eq!(serde_json::from_str::<Value>(&query["vehicle"]).unwrap()["type"], "5AxlesTruck");
        Json(json!({"route":{"currency":"USD", "tolls":[{"tagCost":15,"cashCost":18,"name":"Fixture plaza"}]}}))
    }))).await;
    std::env::set_var("TOLLGURU_API_URL", stub);
    std::env::set_var("TOLLGURU_API_KEY", "local-fixture-key");
    seed(&db).await;
    let (base, server) = serve(tolltally::app(db.clone())).await;
    let checked = tokio::spawn(check(db.clone(), base)).await;
    server.abort();
    upstream.abort();
    db.drop().await.unwrap();
    checked.unwrap();
}
