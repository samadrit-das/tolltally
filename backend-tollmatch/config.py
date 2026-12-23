import os
from dotenv import load_dotenv

# Load the backend-tollmatch/.env file for direct `python main.py` runs.
load_dotenv()

MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")
MONGO_DB = os.getenv("MONGO_DB", "tollmatch")
MONGO_SOURCE_DB = os.getenv("MONGO_SOURCE_DB", "tollmatch")
MONGO_GPS_COLLECTION = os.getenv("MONGO_GPS_COLLECTION", "tollmatch_gps_raw")
MONGO_INVOICE_COLLECTION = os.getenv("MONGO_INVOICE_COLLECTION", "")
TRIP_ENGINE_PATH = os.getenv("TOLLMATCH_TRIP_ENGINE", "")
GAP_FLAG_MINUTES = float(os.getenv("TOLLMATCH_GAP_FLAG_MINUTES", "15"))
MATCH_WINDOW_MINUTES = float(os.getenv("TOLLMATCH_MATCH_WINDOW_MINUTES", "30"))
VEHICLE_BATCH_SIZE = int(os.getenv("TOLLMATCH_VEHICLE_BATCH_SIZE", "10"))
TRIP_WORKERS = int(os.getenv("TOLLMATCH_TRIP_WORKERS", "4"))
QUERY_BATCH_SIZE = int(os.getenv("TOLLMATCH_QUERY_BATCH_SIZE", "5000"))
INVOICE_BATCH_SIZE = int(os.getenv("TOLLMATCH_INVOICE_BATCH_SIZE", "2000"))
TOLLGURU_API_URL = os.getenv("TOLLGURU_API_URL", "")
TOLLGURU_API_KEY = os.getenv("TOLLGURU_API_KEY", "")
COLLECTIONS = {
    "gps": "tollmatch_gps_raw", "units": "tollmatch_units", "invoices": "tollmatch_invoices_raw",
    "trips": "tollmatch_trips", "events": "tollmatch_toll_events",
    "reconciliation": "tollmatch_reconciliation", "unbilled": "tollmatch_unbilled_tolls",
    "quality": "tollmatch_quality_logs", "runs": "tollmatch_pipeline_runs",
    "responses": "tollmatch_tollguru_responses",
    "gaps": "tollmatch_gps_gaps",
}
