#[path = "../db_init.rs"]
mod db_init;

#[tokio::main]
async fn main() {
    match db_init::connect_and_init().await {
        Ok(_) => println!("MongoDB collections and indexes are ready."),
        Err(err) => { eprintln!("Database initialization failed: {err}"); std::process::exit(1); }
    }
}
