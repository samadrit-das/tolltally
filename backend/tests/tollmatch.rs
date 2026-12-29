use chrono::Duration;
use mongodb::bson::{doc, Document};
use serde_json::Value;

const MISMATCHES: [&str; 13] = [
    "Duplicate",
    "Misread",
    "Max Toll",
    "Unmatched",
    "Unassigned",
    "Non Optimal Tag",
    "Plate Overcharge",
    "Toll Overpaid",
    "Violation",
    "Off-policy Toll",
    "Express Lane Overcharge",
    "Misclassification",
    "Potential Misuse",
];

fn cents(value: &str) -> i64 {
    if value.is_empty() {
        return 0;
    }
    let negative = value.starts_with('-');
    let (whole, fractional) = value
        .trim_start_matches('-')
        .split_once('.')
        .unwrap_or((value.trim_start_matches('-'), ""));
    let padded = format!("{fractional:0<2}");
    let minor = padded[..2].parse::<i64>().unwrap();
    let major = whole.parse::<i64>().unwrap() * 100;
    if negative {
        -(major + minor)
    } else {
        major + minor
    }
}

#[tokio::test]
#[ignore = "requires a populated local TollMatch MongoDB and TOLLMATCH_TEST_RUN"]
async fn live_dashboard_matches_filtered_reconciliation_csv() {
    let run = std::env::var("TOLLMATCH_TEST_RUN")
        .expect("set TOLLMATCH_TEST_RUN to a saved run with invoices and trips");
    let db = tolltally::db_init::connect_db().await.unwrap();
    let tollmatch_db = db
        .client()
        .database(&std::env::var("TOLLMATCH_DB").unwrap_or_else(|_| "tollmatch".into()));
    let invoices = tollmatch_db.collection::<Document>("tollmatch_reconciliation");
    let first = invoices
        .find_one(doc! {"run_id":&run,"toll_timestamp":{"$type":"date"}})
        .sort(doc! {"toll_timestamp":1})
        .await
        .unwrap()
        .unwrap();
    let time = chrono::DateTime::from_timestamp_millis(
        first
            .get_datetime("toll_timestamp")
            .unwrap()
            .timestamp_millis(),
    )
    .unwrap();
    let from = time.date_naive();
    let to = from + Duration::days(2);
    let filter = format!("?from={from}&to={to}");
    let expected = invoices.count_documents(doc! {"run_id":&run,"toll_timestamp":{
        "$gte":first.get_datetime("toll_timestamp").unwrap(),
        "$lt":mongodb::bson::DateTime::from_millis((to+Duration::days(1)).and_hms_opt(0,0,0).unwrap().and_utc().timestamp_millis())
    }}).await.unwrap();

    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let base = format!("http://{}/api", listener.local_addr().unwrap());
    let server =
        tokio::spawn(async move { axum::serve(listener, tolltally::app(db)).await.unwrap() });
    let client = reqwest::Client::new();
    let get =
        |resource: &str, query: &str| client.get(format!("{base}/fleet/{run}/{resource}{query}"));
    let get_json = |resource: &str, query: &str| {
        let request = get(resource, query);
        async move {
            let response = request.send().await.unwrap();
            let status = response.status();
            let body = response.text().await.unwrap();
            assert!(status.is_success(), "{status} {body}");
            serde_json::from_str::<Value>(&body).unwrap()
        }
    };

    let summary = get_json("summary", &filter).await;
    let totals = &summary["totals"];
    assert_eq!(totals["invoice_count"], expected);
    let body = get("reconciliation.csv", &filter)
        .send()
        .await
        .unwrap()
        .error_for_status()
        .unwrap()
        .bytes()
        .await
        .unwrap();
    let mut csv = csv::Reader::from_reader(body.as_ref());
    let headers = csv.headers().unwrap().clone();
    let status = headers.iter().position(|name| name == "status").unwrap();
    let billed = headers
        .iter()
        .position(|name| name == "billed_amount")
        .unwrap();
    let delta = headers.iter().position(|name| name == "delta").unwrap();
    let csv_rows: Vec<_> = csv.records().map(Result::unwrap).collect();
    let mismatches: Vec<_> = csv_rows
        .iter()
        .filter(|row| MISMATCHES.contains(&&row[status]))
        .collect();
    assert_eq!(csv_rows.len() as u64, expected);
    assert_eq!(
        totals["billed"].as_str().map(cents).unwrap(),
        csv_rows.iter().map(|row| cents(&row[billed])).sum::<i64>()
    );
    assert_eq!(totals["mismatch_count"], mismatches.len());
    let mismatch_amount = totals["mismatch_amount"]
        .as_str()
        .map(cents)
        .unwrap_or_else(|| totals["mismatch_amount"].as_i64().unwrap() * 100);
    assert_eq!(
        mismatch_amount,
        mismatches.iter().map(|row| cents(&row[delta])).sum::<i64>()
    );
    assert_eq!(
        get_json("mismatches", &filter).await["total"],
        mismatches.len()
    );
    assert_eq!(get_json("reconciliation", &filter).await["total"], expected);

    let insights = get_json("insights", &filter).await;
    assert_eq!(insights["totals"]["invoice_count"], expected);
    let categories = insights["types"].as_array().unwrap();
    let billed_by_type: i64 = categories.iter().map(|row| {
        row["billed"].as_str().map(cents).unwrap_or_else(|| row["billed"].as_i64().unwrap() * 100)
    }).sum();
    assert_eq!(billed_by_type, csv_rows.iter().map(|row| cents(&row[billed])).sum::<i64>());

    let first_transaction = get_json("reconciliation", &format!("{filter}&limit=1")).await["items"][0]["transaction_id"]
        .as_str().unwrap().to_owned();
    let searched = get("reconciliation", &filter).query(&[("search", &first_transaction)])
        .send().await.unwrap().error_for_status().unwrap().json::<Value>().await.unwrap();
    assert!(searched["items"].as_array().unwrap().iter().any(|row| row["transaction_id"] == first_transaction));
    let literal_search = get("reconciliation", &filter).query(&[("search", ".*")])
        .send().await.unwrap().error_for_status().unwrap().json::<Value>().await.unwrap();
    assert_eq!(literal_search["total"], 0);
    let calculated = headers.iter().position(|name| name == "calculated_amount").unwrap();
    let reference = headers.iter().position(|name| name == "expected_rate").unwrap();
    let prices: Vec<_> = csv_rows.iter().filter_map(|row| {
        [&row[calculated], &row[reference]].into_iter().find(|value| !value.is_empty())
            .map(cents)
    }).collect();
    assert_eq!(insights["totals"]["priced_count"], prices.len());
    let expected_amount = &insights["totals"]["expected"];
    assert_eq!(expected_amount.as_str().map(cents).or(expected_amount.as_i64().map(|n| n * 100)),
        Some(prices.iter().sum()));
    let top_units = insights["top_units"].as_array().unwrap();
    assert!(top_units.len() <= 10);
    let mismatch = |row: &Value| row["mismatch_amount"].as_str().map(cents)
        .unwrap_or_else(|| row["mismatch_amount"].as_i64().unwrap() * 100);
    assert!(top_units.windows(2).all(|pair| mismatch(&pair[0]) >= mismatch(&pair[1])));
    for category in categories {
        let kind = category["type"].as_str().unwrap();
        let grouped_query = format!("{filter}&match_types={kind}&limit=200");
        let invoice_page = get_json("reconciliation", &grouped_query).await;
        assert_eq!(invoice_page["total"], category["count"], "{kind}");
        let filtered_export = get("reconciliation.csv", &grouped_query)
            .send().await.unwrap().error_for_status().unwrap().text().await.unwrap();
        let mut filtered_csv = csv::Reader::from_reader(filtered_export.as_bytes());
        let match_type = filtered_csv.headers().unwrap().iter().position(|column| column == "match_type").unwrap();
        let filtered_rows: Vec<_> = filtered_csv.records().map(Result::unwrap).collect();
        assert_eq!(filtered_rows.len(), category["count"].as_u64().unwrap() as usize);
        assert!(filtered_rows.iter().all(|row| &row[match_type] == kind));
        let groups = get_json("match-types", &grouped_query).await;
        assert!(groups["items"].as_array().unwrap().iter().all(|row| row["type"] == kind));
        if groups["total"].as_u64().unwrap() <= 200 {
            let counted: u64 = groups["items"].as_array().unwrap().iter()
                .map(|row| row["invoice_count"].as_u64().unwrap()).sum();
            assert_eq!(counted, category["count"].as_u64().unwrap(), "{kind}");
        }
    }
    assert!(get_json("plazas", &filter).await["items"].is_array());
    assert_eq!(get("match-types", "?match_types=unknown").send().await.unwrap().status(), 400);

    let units = get_json("units", &filter).await;
    let unit = units["items"]
        .as_array()
        .unwrap()
        .iter()
        .find_map(|entry| entry["unit_id"].as_str())
        .unwrap();
    let trips = get_json(&format!("units/{unit}/trips"), "").await;
    let trip = trips["items"].as_array().unwrap().first().unwrap();
    let trip_id = trip["trip_id"].as_str().unwrap();
    let detail = get_json(&format!("trips/{trip_id}"), "").await;
    assert_eq!(detail["trip"]["trip_id"], trip_id);
    assert!(!detail["gps"].as_array().unwrap().is_empty());
    assert!(get_json("unbilled", &filter).await["items"].is_array());
    assert!(get_json("quality", &filter).await["counts"].is_array());
    assert_eq!(
        get_json("summary", "?from=1900-01-01&to=1900-01-01").await["totals"],
        Value::Null
    );
    server.abort();
}
