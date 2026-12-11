#[tokio::main]
async fn main() -> Result<(), lambda_http::Error> {
    dotenvy::dotenv().ok();
    let db = tolltally::db_init::connect_and_init().await?;
    lambda_http::run(tolltally::app(db)).await
}
