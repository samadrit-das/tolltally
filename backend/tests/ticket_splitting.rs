use axum::{routing::post, Json, Router};
use mongodb::{
    bson::{doc, oid::ObjectId, DateTime, Document},
    Client, Database,
};
use serde_json::{json, Value};
use std::sync::{
    atomic::{AtomicUsize, Ordering},
    Arc,
};

const HOURS: [&str; 6] = [
    "2026-12-01T23:30:00Z",
    "2026-12-01T23:40:00Z",
    "2026-12-01T23:50:00Z",
    "2026-12-02T04:00:00Z",
    "2026-12-02T04:10:00Z",
    "2026-12-02T04:20:00Z",
];
const LATS: [f64; 6] = [40.0, 40.002, 40.004, 40.005, 40.011, 40.017];

async fn part(db: &Database, vehicle: &str, batch: usize, north: f64) {
    let start = batch * 3;
    let mut csv = String::from("latitude,longitude,timestamp\n");
    for index in start..start + 3 {
        csv.push_str(&format!(
            "{:.7},-74.0000000,{}\n",
            LATS[index] + north,
            HOURS[index]
        ));
    }
    db.collection::<Document>("trips").insert_one(doc! {
        "trip_id": format!("{vehicle}-{batch}"), "vehicle_id": vehicle, "status": "detected", "gps_csv": csv,
        "start_time": DateTime::parse_rfc3339_str(HOURS[start]).unwrap(),
        "end_time": DateTime::parse_rfc3339_str(HOURS[start + 2]).unwrap(), "tollguru_type": "2AxlesAuto",
    }).await.unwrap();
}

async fn serve(router: Router) -> (String, tokio::task::JoinHandle<()>) {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = format!("http://{}", listener.local_addr().unwrap());
    (
        address,
        tokio::spawn(async move { axum::serve(listener, router).await.unwrap() }),
    )
}

async fn run(db: Database) {
    tolltally::db_init::init_db(&db).await.unwrap();
    for vehicle in ["hidden", "open"] {
        db.collection::<Document>("vehicles")
            .insert_one(doc! {"vehicle_id": vehicle, "vehicle_type": "2AxlesAuto"})
            .await
            .unwrap();
    }
    part(&db, "hidden", 0, 0.0).await;
    part(&db, "hidden", 1, 0.0).await;
    part(&db, "open", 0, 1.0).await;

    let calls = Arc::new(AtomicUsize::new(0));
    let requests = calls.clone();
    let (provider, upstream) = serve(Router::new().route("/", post(move |csv: String| {
        let requests = requests.clone();
        async move {
            requests.fetch_add(1, Ordering::Relaxed);
            let north = if csv.lines().nth(1).unwrap().starts_with("41.") { 1.0 } else { 0.0 };
            let joined = csv.lines().count() == 7;
            let mut tickets = vec![];
            if joined || north > 0.0 {
                let mut visit = json!({"id":"same-road", "type":"ticketSystem2", "road":"Test Road",
                    "start":{"lat":LATS[1] + north,"lng":-74.0,"arrival":{"time":HOURS[1]}}});
                if joined {
                    visit["end"] = json!({"lat":LATS[4] + north,"lng":-74.0,"arrival":{"time":HOURS[4]}});
                    visit["cashCost"] = json!(7.0);
                }
                tickets.push(visit);
            }
            Json(json!({"route":{"currency":"USD", "hasTolls":!tickets.is_empty(), "tolls":tickets}}))
        }
    }))).await;
    std::env::set_var("TOLLGURU_API_URL", provider);
    std::env::set_var("TOLLGURU_API_KEY", "test-only");
    let (base, server) = serve(tolltally::app(db.clone())).await;
    let client = reqwest::Client::new();
    let calculate = |vehicle: &str, max_calls| {
        client
            .post(format!("{base}/api/trips/toll-aware"))
            .json(&json!({"vehicle_id":vehicle,"max_calls":max_calls}))
            .send()
    };

    let paused: Value = calculate("hidden", 1)
        .await
        .unwrap()
        .error_for_status()
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(paused["status"], "paused", "{paused}");
    assert_eq!(paused["api_calls"], 1);
    let completed: Value = calculate("hidden", 1)
        .await
        .unwrap()
        .error_for_status()
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(completed["status"], "completed", "{completed}");
    assert_eq!(completed["committed"], 1);
    assert_eq!(completed["api_calls"], 1);
    assert_eq!(calls.load(Ordering::Relaxed), 2);
    let trips = db.collection::<Document>("trips");
    let merged = trips
        .find_one(doc! {"vehicle_id":"hidden","status":"completed"})
        .await
        .unwrap()
        .unwrap();
    assert_eq!(merged.get_i64("toll_count"), Ok(1));
    assert_eq!(merged.get_f64("toll_cost"), Ok(7.0));
    assert_eq!(
        trips
            .count_documents(doc! {"vehicle_id":"hidden","status":"superseded"})
            .await
            .unwrap(),
        2
    );
    let tolls = db.collection::<Document>("tolls");
    let event = tolls
        .find_one(doc! {"vehicle_id":"hidden"})
        .await
        .unwrap()
        .unwrap();
    assert_eq!(event.get_str("date"), Ok("2026-12-02"));
    let repeat: Value = calculate("hidden", 1)
        .await
        .unwrap()
        .error_for_status()
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(repeat["api_calls"], 0);
    assert_eq!(
        tolls
            .count_documents(doc! {"vehicle_id":"hidden"})
            .await
            .unwrap(),
        1
    );

    let pending: Value = calculate("open", 1)
        .await
        .unwrap()
        .error_for_status()
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(pending["pending"], true, "{pending}");
    assert_eq!(
        trips
            .count_documents(
                doc! {"vehicle_id":"open","ticket_split_status":"pending","status":"detected"}
            )
            .await
            .unwrap(),
        1
    );
    assert_eq!(
        tolls
            .count_documents(doc! {"vehicle_id":"open"})
            .await
            .unwrap(),
        0
    );
    part(&db, "open", 1, 1.0).await;
    db.run_command(
        doc! {"collMod": "tolls", "validator": {"transaction_test_field": {"$exists": true}}},
    )
    .await
    .unwrap();
    assert_eq!(calculate("open", 1).await.unwrap().status(), 500);
    assert_eq!(
        trips
            .count_documents(doc! {"vehicle_id":"open","status":"detected"})
            .await
            .unwrap(),
        2
    );
    assert_eq!(
        tolls
            .count_documents(doc! {"vehicle_id":"open"})
            .await
            .unwrap(),
        0
    );
    db.run_command(doc! {"collMod": "tolls", "validator": {}})
        .await
        .unwrap();
    let resumed: Value = calculate("open", 1)
        .await
        .unwrap()
        .error_for_status()
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(resumed["committed"], 1, "{resumed}");
    assert_eq!(resumed["pending"], false);
    assert_eq!(resumed["api_calls"], 0);
    assert_eq!(
        tolls
            .count_documents(doc! {"vehicle_id":"open"})
            .await
            .unwrap(),
        1
    );
    server.abort();
    upstream.abort();
}

#[tokio::test]
#[ignore = "requires a MongoDB replica set"]
async fn repairs_hidden_and_open_tickets_transactionally() {
    let uri = std::env::var("TOLLTALLY_TEST_TRANSACTION_URI").expect("set a local replica-set URI");
    let client = Client::with_uri_str(&uri).await.unwrap();
    let db = client.database(&format!(
        "tolltally_ticket_test_{}",
        ObjectId::new().to_hex()
    ));
    let checked = tokio::spawn(run(db.clone())).await;
    db.drop().await.unwrap();
    checked.unwrap();
}
