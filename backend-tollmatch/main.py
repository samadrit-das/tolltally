import argparse, csv, hashlib, json, os, sys, threading, time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from bson.decimal128 import Decimal128
from pymongo import MongoClient
from ingestion.gps_ingestion import load_gps, load_gps_records, normalize_gps_batches
from ingestion.invoice_ingestion import load_invoices, load_invoice_records, load_invoice_timezones
from ingestion.identifiers import identifier
from ingestion.verification import load_evidence
from quality.data_quality import QualityLog
from trip_processing.trip_processor import process_trips
from trip_processing.trip_adapter import ticket_bridge_pricing
from toll_processing.toll_calculator import price_trip
from reconciliation.official_rates import DEFAULT_RATE_TABLE, load_official_rates
from reconciliation.status_classifier import MISMATCH_STATUSES, reconcile, build_reconcile_index, trip_candidate_event_ids
from reconciliation.saved_gps import confirm_saved_gps
from database.mongodb import Store
from reporting.excel_report import generate, generate_csv
import config

class Spinner:
    """Simple animated CLI loader for steps without a fixed item count."""
    def __init__(self, label):
        self.label = label
        self._stop = threading.Event()
        self._started = 0.0
        self._thread = None
        self._frames = "|/-\\"

    def _render(self):
        tick = 0
        while not self._stop.is_set():
            elapsed = time.monotonic() - self._started
            frame = self._frames[tick % len(self._frames)]
            line = f"\r{self.label} {frame} {elapsed:.1f}s"
            print(line.ljust(100), end="", file=sys.stderr, flush=True)
            tick += 1
            if self._stop.wait(0.15):
                break

    def __enter__(self):
        self._started = time.monotonic()
        self._thread = threading.Thread(target=self._render, name="tollmatch-spinner", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, exc_type, _exc, _tb):
        self._stop.set()
        if self._thread:
            self._thread.join()
        elapsed = time.monotonic() - self._started
        status = "failed" if exc_type else "done"
        line = f"\r{self.label} {status} ({elapsed:.1f}s)"
        print(line.ljust(100), file=sys.stderr, flush=True)
        return False

class ProgressBar:
    """Progress bar helper for counted pipeline stages."""
    def __init__(self, label, width=24):
        self.label = label
        self.width = width
        self.started = time.monotonic()
        self._closed = False

    def update(self, completed, total):
        if total <= 0:
            bar = "#" * self.width
            line = f"\r{self.label} [{bar}] 0/0 (100%) | done"
        else:
            completed = max(0, min(completed, total))
            elapsed = time.monotonic() - self.started
            rate = completed / elapsed if elapsed and completed else 0
            remaining = total - completed
            eta = int(remaining / rate) if rate else 0
            filled = int(self.width * completed / total)
            bar = "#" * filled + "-" * (self.width - filled)
            pct = completed * 100 // total
            line = f"\r{self.label} [{bar}] {completed}/{total} ({pct}%) | left: {remaining} | ETA: {eta}s"
        print(line.ljust(105), end="", file=sys.stderr, flush=True)

    def finish(self):
        if not self._closed:
            print(file=sys.stderr, flush=True)
            self._closed = True

def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8")) if path else []

def apply_known_invoice_timezones(args,invoice_db,invoice_collection,client=None):
    """Use the reviewed local-clock correction for the known October invoice collection."""
    known_source=(invoice_db=="tollmatch" and invoice_collection=="tollmatch_ivoices_raw")
    if not known_source and client is not None and invoice_collection == "tollmatch_invoices_raw":
        source = client[invoice_db][invoice_collection]
        # A normalized snapshot can contain any feed. Identify the reviewed one
        # by its original source records before reinterpreting a UTC label.
        known_source = all(source.find_one({"raw.transaction_id": tx, "raw.entry_time": clock}, {"_id": 1})
                           for tx, clock in (("240263563640555", "2025-10-08 06:34:59+00:00"),
                                             ("248426292271335", "2025-10-09 22:15:27+00:00")))
    if known_source and args.invoice_timezones is None:
        profile=Path(__file__).resolve().parent/"ingestion"/"october_invoice_timezones.json"
        args.invoice_timezones=load_invoice_timezones(profile)
        args.invoice_timezone_map=str(profile)
        print(f"Using reviewed October invoice timezone profile: {profile.name}",file=sys.stderr,flush=True)

def configs_from_invoices(invoices,vehicle_records=None):
    """Prefer imported fleet configuration, then use invoice toll class as fallback."""
    result={}
    for record in vehicle_records or []:
        unit=identifier(record.get("vehicle_id")) or identifier(record.get("unit"))
        if unit: result[unit]={k:v for k,v in record.items() if k!="_id"}
    for row in invoices:
        unit,vehicle_class=row.get("unit"),row.get("toll_class")
        if unit and vehicle_class and unit not in result:
            result[unit]={"vehicle_type":str(vehicle_class).strip(),"vehicle_type_source":"invoice_class"}
    return result

def stable_run_id(gps,invoice,gps_timezone=None):
    h=hashlib.sha256()
    for p in (gps,invoice):
        with open(p,"rb") as f:
            for chunk in iter(lambda:f.read(1024*1024),b""): h.update(chunk)
    if gps_timezone:
        h.update(f"|gps_timezone:{gps_timezone}".encode())
    return "tm_"+h.hexdigest()[:24]

def stable_records_run_id(gps,invoice):
    digest=hashlib.sha256()
    for rows in (gps,invoice):
        digest.update(str(len(rows)).encode()); digest.update(b"\0")
        for row in rows:
            digest.update(json.dumps(row,sort_keys=True,default=str,separators=(",",":")).encode())
            digest.update(b"\n")
    return "tm_"+digest.hexdigest()[:24]

def format_quality_docs(quality):
    return [dict(q,source_record_id=q.get("record_id"),record_id=f"{i}:{q['issue_type']}:{q.get('record_id')}") for i,q in enumerate(quality.rows)]

UNIT_NAME_FIELDS=("vehicle_name","unit_name","name","label","display_name","plate","license_plate","truck_name")

def _pick_unit_name(unit_id,vehicle_config,gps_name=None):
    for key in UNIT_NAME_FIELDS:
        val=(vehicle_config or {}).get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    if gps_name and str(gps_name).strip():
        return str(gps_name).strip()
    return str(unit_id)

def detect_units(grouped,gps_rows,vehicle_configs,run_id):
    """Build unit documents (name + ID + GPS stats) to persist before trip detection."""
    gps_names={}
    for row in gps_rows:
        unit=row.get("unit")
        if not unit or unit in gps_names:
            continue
        for key in UNIT_NAME_FIELDS:
            val=row.get(key)
            if val is not None and str(val).strip():
                gps_names[unit]=str(val).strip()
                break
    detected_at=datetime.now(timezone.utc)
    unit_docs=[]
    for unit_id in sorted(grouped):
        points=grouped[unit_id]
        cfg=vehicle_configs.get(unit_id) or {}
        unit_name=_pick_unit_name(unit_id,cfg,gps_names.get(unit_id))
        unit_docs.append({
            "run_id":run_id,
            "unit_id":unit_id,
            "unit_name":unit_name,
            "vehicle_type":cfg.get("vehicle_type"),
            "gps_point_count":len(points),
            "first_gps_timestamp":points[0]["timestamp"] if points else None,
            "last_gps_timestamp":points[-1]["timestamp"] if points else None,
            "trip_status":"pending",
            "trip_count":0,
            "gap_count":0,
            "distance_km":0.0,
            "error":None,
            "detected_at":detected_at,
        })
    return unit_docs

def configs_from_vehicle_and_classes(vehicle_records=None,invoice_classes=None):
    """Prefer imported fleet configuration, then use aggregated invoice toll classes as fallback."""
    result={}
    for record in vehicle_records or []:
        unit=identifier(record.get("vehicle_id")) or identifier(record.get("unit"))
        if unit: result[unit]={k:v for k,v in record.items() if k!="_id"}
    for unit,vehicle_class in (invoice_classes or {}).items():
        if unit and vehicle_class and unit not in result:
            result[unit]={"vehicle_type":str(vehicle_class).strip(),"vehicle_type_source":"invoice_class"}
    return result

def detect_units_from_summaries(unit_summaries,vehicle_configs,run_id):
    """Build unit documents directly from MongoDB aggregation summaries without loading all GPS."""
    detected_at=datetime.now(timezone.utc)
    unit_docs=[]
    for summary in unit_summaries:
        unit_id=summary["unit_id"]
        cfg=vehicle_configs.get(unit_id) or {}
        unit_name=_pick_unit_name(unit_id,cfg,summary.get("gps_name"))
        first_ts=summary.get("first_gps_timestamp")
        last_ts=summary.get("last_gps_timestamp")
        unit_docs.append({
            "run_id":run_id,
            "unit_id":unit_id,
            "unit_name":unit_name,
            "vehicle_type":cfg.get("vehicle_type"),
            "gps_point_count":int(summary.get("gps_point_count",0)),
            "first_gps_timestamp":first_ts.isoformat() if hasattr(first_ts,"isoformat") else first_ts,
            "last_gps_timestamp":last_ts.isoformat() if hasattr(last_ts,"isoformat") else last_ts,
            "trip_status":"pending",
            "trip_count":0,
            "gap_count":0,
            "distance_km":0.0,
            "error":None,
            "detected_at":detected_at,
        })
    return unit_docs

def build_trip_docs(trips,run_id,events_by_trip=None,gps_ref_source=None):
    """Build MongoDB trip documents, keeping pricing pending until cost calculation finishes."""
    trip_docs=[]
    for trip in trips:
        doc=dict(trip)
        gps=doc.pop("gps_points",[])
        meta=doc.pop("tollguru",None)
        doc.pop("_bridge_response",None)
        doc.pop("engine_warnings",None)
        doc["run_id"]=run_id
        doc["engine_warning_count"]=len(trip.get("engine_warnings",[]))
        doc["gps_point_count"]=len(gps)
        if gps_ref_source:
            doc["gps_points_ref"]={"database":gps_ref_source["database"],"collection":gps_ref_source["collection"],
                                   "unit_id":trip["vehicle_id"],"start":trip["start"],"end":trip["end"]}
        elif not doc.get("gps_points_ref"):
            doc["gps_points_ref"]={"collection":"tollmatch_gps_raw","run_id":run_id,"unit_id":trip["vehicle_id"],"start":trip["start"],"end":trip["end"]}
        if meta is None:
            doc["pricing_status"]="pending"
            doc["pricing_reason"]=None
            doc["toll_event_count"]=0
            doc["calculated_cost"]=None
            doc["trip_total"]=None
        else:
            trip_events=(events_by_trip or {}).get(trip["trip_id"],[])
            amounts=[e["amount"] for e in trip_events if e.get("amount") is not None]
            status=meta.get("status","incomplete")
            doc["pricing_status"]=status
            doc["pricing_reason"]=meta.get("reason")
            doc["toll_event_count"]=len(trip_events)
            doc["calculated_cost"]=sum(amounts,Decimal(0)) if amounts else (Decimal(0) if status=="completed" and not trip_events else None)
            doc["trip_total"]=meta.get("trip_total")
        trip_docs.append(doc)
    return trip_docs

def price_trips_parallel(trips,run_id,workers,label="[4/6] Finding trip costs",on_result=None):
    """Price trips concurrently while keeping output order stable and showing ETA."""
    total=len(trips)
    bar=ProgressBar(label)
    if not total:
        bar.update(0,0); bar.finish()
        return [],[]
    workers=max(1,min(int(workers),total))
    results={}; completed=0
    bar.update(0,total)
    def task(index,trip):
        try: events,meta=price_trip(trip,run_id,config.TOLLGURU_API_URL,config.TOLLGURU_API_KEY)
        except Exception as exc: events,meta=[],{"status":"error","reason":str(exc)[:500],"raw_response":None}
        return index,trip,events,meta
    with ThreadPoolExecutor(max_workers=workers,thread_name_prefix="tollmatch-price") as pool:
        futures=[pool.submit(task,i,trip) for i,trip in enumerate(trips)]
        for future in as_completed(futures):
            index,trip,events,meta=future.result()
            trip["tollguru"]=meta
            results[index]=(trip,events,meta)
            if on_result:
                on_result(index,trip,events,meta)
            completed+=1
            bar.update(completed,total)
    bar.finish()
    ordered=[results[i] for i in range(total)]
    return [row[1] for row in ordered],[{"trip_id":row[0]["trip_id"],"status":row[2]["status"],
                                       "reason":row[2].get("reason")} for row in ordered]

def price_existing_trips(store, run_id, args):
    """Price persisted trips for a run and reconcile the resulting events with invoices."""
    if not run_id:
        latest=store.db.tollmatch_pipeline_runs.find_one(
            {"statistics.trip_count":{"$gt":0}},sort=[("started_at",-1)])
        if latest:
            run_id=latest["run_id"]
        else:
            latest_trip=store.db.tollmatch_trips.find_one(
                {"run_id":{"$exists":True,"$ne":None}},
                {"_id":0,"run_id":1},sort=[("_id",-1)])
            if latest_trip:
                run_id=latest_trip["run_id"]
            else:
                count=store.db.tollmatch_trips.count_documents({})
                raise ValueError(
                    f"Found {count} documents in {config.MONGO_DB}.tollmatch_trips, but none has a run_id. "
                    "Add/pass the trip run_id so pricing can update the matching run.")
        print(f"Using latest saved trip run: {run_id}",file=sys.stderr,flush=True)
    client=MongoClient(config.MONGO_URI,serverSelectionTimeoutMS=7000)
    quality=QualityLog(run_id)
    try:
        run=store.db.tollmatch_pipeline_runs.find_one({"run_id":run_id}) or {"run_id":run_id,"started_at":datetime.now(timezone.utc)}
        inputs = run.get("inputs") or {}
        trips=list(store.db.tollmatch_trips.find({"run_id":run_id},{"_id":0}).sort("start",1))
        if not trips:
            raise ValueError(f"No saved trips found for run {run_id}. Run trip detection first.")
        fleet = saved_fleet_classes(store, args, inputs)
        for trip in trips:
            axle_class = fleet.get(identifier(trip.get("vehicle_id"))) or trip.get("fleet_axle_class")
            if axle_class:
                trip.update(fleet_axle_class=axle_class, tollguru_type=axle_class, vehicle_type_source="fleet")
        explicit_invoice_source = args.invoice_db or args.invoice_collection
        invoice_db = args.invoice_db or (inputs.get("invoice_database") if not explicit_invoice_source else None)
        invoice_collection = args.invoice_collection or (inputs.get("invoice_collection") if not explicit_invoice_source else None)
        db,collection,count,headers=Store.discover_invoice_collection(client,args.source_db,invoice_collection,invoice_db,config.MONGO_DB,args.gps_collection)
        apply_known_invoice_timezones(args, db, collection, client)
        invoice_source = client[db][collection]
        invoice_query = {}
        if collection == "tollmatch_invoices_raw":
            scope = {"run_id": run_id}
            if invoice_source.find_one(scope, {"_id": 1}):
                invoice_query = scope
                count = invoice_source.count_documents(scope)
            elif invoice_source.find_one({"run_id": {"$exists": True}}, {"_id": 1}):
                raise ValueError(f"No invoices for {run_id} in {db}.{collection}. Select its source invoice collection.")

        # Read source GPS once per unit, concurrently, and share it across that unit's trips.
        source_groups={}
        grouped_trips={}
        for trip in trips:
            ref=trip.get("gps_points_ref") or {}
            database=ref.get("database",args.trips_db)
            collection=ref.get("collection",config.MONGO_GPS_COLLECTION)
            key=(database,collection)
            if key not in source_groups:
                field_map,_,_=Store.discover_gps_schema(client,database,collection)
                source_groups[key]=field_map
            unit=trip["vehicle_id"]
            grouped_trips.setdefault((database,collection,str(unit)),[]).append(trip)

        def load_unit_gps(item):
            database,collection,unit=item
            field_map=source_groups[(database,collection)]
            unit_field=field_map["unit"]
            candidates=[unit]
            if str(unit).isdigit(): candidates.append(int(unit))
            raw=list(client[database][collection].find({unit_field:{"$in":candidates}}))
            local_quality=QualityLog(run_id)
            pts,_=normalize_gps_batches([raw],unit,local_quality,field_map=field_map,
                                        default_timezone=args.gps_timezone)
            return item,pts,local_quality.rows

        gps_cache={}
        gps_workers=min(args.gps_workers,len(grouped_trips))
        gps_bar=ProgressBar(f"[1/3] Loading GPS ({gps_workers} workers)")
        gps_bar.update(0,len(grouped_trips))
        with ThreadPoolExecutor(max_workers=max(1,gps_workers),thread_name_prefix="tollmatch-gps-load") as pool:
            futures=[pool.submit(load_unit_gps,item) for item in grouped_trips]
            for gps_done,future in enumerate(as_completed(futures),1):
                item,pts,quality_rows=future.result()
                gps_cache[item]=pts
                quality.rows.extend(quality_rows)
                gps_bar.update(gps_done,len(grouped_trips))
        gps_bar.finish()

        for trip in trips:
            ref=trip.get("gps_points_ref") or {}
            database=ref.get("database",args.trips_db)
            collection=ref.get("collection",config.MONGO_GPS_COLLECTION)
            unit=str(trip["vehicle_id"])
            pts=gps_cache[(database,collection,unit)]
            start=datetime.fromisoformat(str(trip["start"]).replace("Z","+00:00"))
            end=datetime.fromisoformat(str(trip["end"]).replace("Z","+00:00"))
            if start.tzinfo is None: start=start.replace(tzinfo=timezone.utc)
            if end.tzinfo is None: end=end.replace(tzinfo=timezone.utc)
            trip["gps_points"]=[p for p in pts if start <= datetime.fromisoformat(p["timestamp"]) <= end]
            if not trip["gps_points"]:
                raise ValueError(f"No source GPS points found for saved trip {trip['trip_id']} ({database}.{collection}, unit {unit})")

        workers=max(1,int(args.pricing_workers))
        print(f"Sending TollGuru requests in parallel (workers: {min(workers,len(trips))})",file=sys.stderr,flush=True)
        store.db.tollmatch_toll_events.delete_many({"run_id":run_id})
        store.db.tollmatch_tollguru_responses.delete_many({"run_id":run_id})
        def save_priced_trip(_index,trip,trip_events,meta):
            by_trip={trip["trip_id"]:trip_events}
            docs=build_trip_docs([trip],run_id,by_trip)
            store.replace_run_rows("tollmatch_trips",run_id,"trip_id",docs)
            if trip_events:
                store.replace_run_rows("tollmatch_toll_events",run_id,"event_id",trip_events)
            response=meta.get("raw_response")
            if response is not None:
                store.replace_run_rows("tollmatch_tollguru_responses",run_id,"trip_id",[{
                    "run_id":run_id,"trip_id":trip["trip_id"],"unit_id":trip["vehicle_id"],
                    "status":meta.get("status"),"response":response,"reason":meta.get("reason")}])
        produced,pricing=price_trips_parallel(trips,run_id,workers,label="[2/3] Pricing saved trips",on_result=save_priced_trip)
        events=[event for group in produced for event in group]
        events_by_trip={trip["trip_id"]:group for trip,group in zip(trips,produced)}
        for trip,meta in zip(trips,pricing):
            if meta["status"]!="completed":
                quality.add("tollguru_incomplete",trip["trip_id"],trip["vehicle_id"],meta.get("reason","Incomplete response"),"trip_retained_unpriced")
        total_cost=sum((e["amount"] for e in events if e.get("amount") is not None),Decimal(0))
        summary={"completed":sum(x["status"]=="completed" for x in pricing),"incomplete":sum(x["status"]!="completed" for x in pricing)}
        run.update({"stage":"trips_priced","pricing_summary":summary})
        store.clear_run_collections(run_id,("tollmatch_quality_logs",))
        store.replace_run_rows("tollmatch_quality_logs",run_id,"record_id",format_quality_docs(quality))
        store.update_run(run_id,run)

        store.prepare_reconciliation_stage(run_id,{**run,"stage":"matching_invoices"},clear_invoices=not (db==args.trips_db and collection=="tollmatch_invoices_raw"))
        gaps=list(store.db.tollmatch_gps_gaps.find({"run_id":run_id}, {"_id":0}))
        invoices=[]; invalid=0
        match_bar=ProgressBar("[3/3] Comparing invoices")
        for batch in Store.iter_invoice_batches(client,db,collection,batch_size=args.invoice_batch_size,query=invoice_query):
            inv,stats=load_invoice_records(batch,quality,headers=headers,index_offset=len(invoices),timezones=args.invoice_timezones)
            invoices.extend(inv)
            invalid+=stats.get("invalid_rows",0)
            match_bar.update(len(invoices),max(len(invoices),count))
        offset=len(invoices)
        gps_inputs=run.get("inputs") or {}
        gps_source=((gps_inputs["gps_database"],gps_inputs["gps_collection"],None)
                    if gps_inputs.get("gps_database") and gps_inputs.get("gps_collection")
                    else (store.db.name,"tollmatch_gps_raw",run_id))
        rec,unbilled=reconcile_with_gps(store,args,invoices,events,trips,gaps,run_id,gps_source)
        counts=Counter(r["status"] for r in rec)
        store.save_reconciliation_batch(run_id,[] if db==args.trips_db and collection=="tollmatch_invoices_raw" else invoices,rec)
        match_bar.update(offset,offset); match_bar.finish()
        invoice_stats={"records_received":offset,"invalid_rows":invalid,"source_headers":headers}
        run.update({"status":"completed","stage":"completed","completed_at":datetime.now(timezone.utc),
                    "rate_table_path":args.rate_table,
                    "pricing_summary":summary,"statistics":{"trip_count":len(trips),"toll_event_count":len(events),
                    "total_calculated_cost":total_cost,"invoice_count":offset,"unbilled_count":len(unbilled),
                    "reconciliation_summary":dict(counts),"invoice":invoice_stats,"quality":quality.summary()}})
        store.finalize_reconciliation_stage(run_id,unbilled,format_quality_docs(quality),run)
        persisted=store.reconciliation_for_run(run_id)
        out=Path(args.output_dir)/f"tollmatch_reconciliation_{run_id}.xlsx"
        csv_report=generate_csv(out.with_suffix(".csv"),persisted)
        priced_trip_docs = build_trip_docs(trips, run_id, events_by_trip)
        report=generate(out,persisted,unbilled,quality.summary(),priced_trip_docs,{**run,"quality_rows":store.quality_for_run(run_id)})
        print(json.dumps({"run_id":run_id,"trips":len(trips),"toll_events":len(events),"total_calculated_cost":total_cost,
                          "invoice_rows":offset,"reconciliation_summary":dict(counts),"unbilled":len(unbilled),
                          "csv_report":str(Path(csv_report).resolve()),"report":str(Path(report).resolve())},indent=2,default=str))
    finally:
        client.close()

def saved_fleet_classes(store, args, inputs):
    collection = args.vehicle_collection or inputs.get("vehicle_collection")
    database = inputs.get("gps_database") or args.source_db
    if not collection:
        return {}
    from trip_processing.trip_adapter import engine_module

    engine = engine_module()
    return {identifier(record.get("vehicle_id") or record.get("unit_id") or record.get("unit")):
            engine.fleet_axle_class(record) for record in store.client[database][collection].find({})}


def reconcile_with_gps(store, args, invoices, events, trips, gaps, run_id, source=None, points=None,
                       artifacts=None, fleet=None):
    index = build_reconcile_index(events, trips, gaps)
    ids = trip_candidate_event_ids(invoices, index, config.MATCH_WINDOW_MINUTES, args.evidence[0])
    raw_points = confirm_saved_gps(store, trips, events, ids, invoices, source,
                                   default_timezone=args.gps_timezone)
    from reconciliation.repricing import reprice_linked_trips

    if fleet:
        trips = [dict(trip, fleet_axle_class=fleet.get(identifier(trip.get("vehicle_id"))) or trip.get("fleet_axle_class"))
                 for trip in trips]
    def alternate_rates(linked, passages):
        result, stats = reprice_linked_trips(
            store, run_id, linked, passages, url=config.TOLLGURU_API_URL, key=config.TOLLGURU_API_KEY,
            workers=args.pricing_workers, request_rates=args.reprice_classes, gps_timezone=args.gps_timezone,
            progress=lambda done, total, counts: print(f"Class repricing {done}/{total}: {dict(counts)}",
                                                       file=sys.stderr, flush=True),
        )
        artifacts["repricing"] = stats
        return result

    return reconcile(invoices, events, trips, gaps, run_id, config.MATCH_WINDOW_MINUTES,
                     evidence=args.evidence, gps_points=points if points is not None else raw_points,
                     alternative_pricer=alternate_rates if artifacts is not None else None, artifacts=artifacts,
                     official_rates=getattr(args, "official_rates", None))


def classification_audit(run_id, before, comparisons, unbilled, artifacts):
    def counts(rows, field):
        return dict(Counter(row.get(field) or "none" for row in rows))
    samples = {}
    sample_fields = ("transaction_id", "unit_id", "agency", "entry_plaza", "exit_plaza", "toll_timestamp",
                     "match_type", "subtype", "reason_code", "confidence", "disputable", "matched_toll_event_id",
                     "match_time_difference_seconds", "gps_distance_meters", "class_used", "class_source",
                     "billing_method_assumed", "billed_amount", "expected_rate", "delta",
                     "official_rate_status", "official_rate", "official_rate_sources")
    for row in sorted(comparisons, key=lambda row: (row["source_index"], row["record_id"])):
        group = samples.setdefault(row["match_type"], [])
        if len(group) < 10:
            group.append({key: row.get(key) for key in sample_fields})
    verified = [row for row in artifacts["plaza_maps"] if row["verified"]]
    from ingestion.verification import FINDING_STATUSES
    kinds = ("refund", "unassigned", "duplicate", "no-gps", "misread", "unmatched", "gps-rate", "rate",
             "review", *FINDING_STATUSES)
    after_types = {**dict.fromkeys(kinds, 0), **counts(comparisons, "match_type")}
    map_limits = Counter()
    for row in artifacts["plaza_maps"]:
        if row["verified"]:
            continue
        if row["agreeing_rows"] < 3:
            map_limits["fewer_than_three_agreeing_passages"] += 1
        if row["agreeing_rows"] * 10 < row["single_candidate_rows"] * 9:
            map_limits["agreement_below_ninety_percent"] += 1
        if any(check["observed"] != check["expected"] for check in row["direction_checks"]):
            map_limits["direction_missing_or_conflicting"] += 1
    focus_ids = {"248426292271335", "240263563640555", "339188221122471",
                 "421808839653666", "198909306714010", "304321201922010"}
    return {
        "run_id": run_id, "invoice_rows": len(comparisons),
        "before_statuses": counts(before, "status"), "before_match_types": counts(before, "match_type"),
        "after_statuses": {"Review": 0, **counts(comparisons, "status")}, "after_match_types": after_types,
        "reason_codes": counts(comparisons, "reason_code"), "subtypes": counts(comparisons, "subtype"),
        "class_sources": counts(comparisons, "class_source"), "class_vote_scopes": counts(comparisons, "class_vote_scope"),
        "repricing": artifacts.get("repricing", {}), "unique_passages": artifacts["unique_passages"],
        "official_rate_statuses": counts(comparisons, "official_rate_status"),
        "linked_passages": artifacts["linked_passages"], "unbilled_passages": len(unbilled),
        "unbilled_reasons": counts(unbilled, "unbilled_reason"),
        "plaza_maps": {"verified": len(verified), "unverified": len(artifacts["plaza_maps"])-len(verified),
                       "threshold_checks": dict(map_limits)},
        "bluebonnet_northbound": [row for row in artifacts["plaza_maps"]
                                 if "13C-BLUNB" in (row["entry_plaza"], row["exit_plaza"])],
        "thresholds": {"mapping_window_seconds": 120, "mapping_minimum_rows": 3, "mapping_agreement": 0.9,
                       "matching_window_minutes": config.MATCH_WINDOW_MINUTES, "gps_window_minutes": 15,
                       "misread_minimum_distance_meters": 2000, "duplicate_window_seconds": 60,
                       "gps_rate_window_minutes": 5, "gps_rate_radius_meters": 300,
                       "trip_minimum_votes": 2, "unit_minimum_votes": 5, "minimum_vote_share": 0.8},
        "verification_limits": {
            "unverified_invoice_rows": sum(row["subtype"] == "unverified" for row in comparisons),
            "rows_with_assumed_billing_method": sum(row["billing_method_assumed"] for row in comparisons),
            "unverified_plaza_map_rows": sum(row["plaza_map_unverified"] for row in comparisons),
            "distinctive_rate_inference_available": bool(artifacts.get("repricing", {}).get("passages_with_all_classes")),
        },
        "samples_by_match_type": samples,
        "focused_invoices": [{field: row.get(field) for field in sample_fields} for row in comparisons
                             if row["transaction_id"] in focus_ids],
    }


def write_status_changes(path, saved, comparisons):
    previous = {row["record_id"]: row for row in saved}
    by_transaction = {}
    for row in saved:
        transaction = row["transaction_id"]
        by_transaction[transaction] = None if transaction in by_transaction else row
    fields = ("transaction_id", "unit_id", "toll_timestamp", "billed_amount", "previous_status",
              "status", "previous_reason", "match_reason_code", "match_reason",
              "previous_event_id", "matched_toll_event_id", "gps_distance_meters", "expected_rate")
    changed = 0
    with Path(path).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in comparisons:
            old = previous.get(row["record_id"]) or by_transaction.get(row["transaction_id"])
            if old and old["status"] == row["status"]:
                continue
            writer.writerow({**row, "previous_status": old["status"] if old else None,
                             "previous_reason": old.get("match_reason") if old else None,
                             "previous_event_id": old.get("matched_toll_event_id") if old else None})
            changed += 1
    return changed


def compare_saved_tolls(store, args, start, end):
    """Compare invoices against persisted pricing, save the results and export the report."""
    run_id = args.run_id
    scope = {"run_id": run_id}
    run = store.db.tollmatch_pipeline_runs.find_one(scope, {"_id": 0}) or {}
    inputs = run.get("inputs") or {}
    reviewed_october_run = run_id == "tm_208a9d833c04d2f16aafba6a"
    trips = list(store.db.tollmatch_trips.find(scope, {"_id": 0}).sort("start", 1))
    if not trips:
        raise ValueError(f"No saved trips found for run {run_id} in {store.db.name}")
    events = list(store.db.tollmatch_toll_events.find(scope, {"_id": 0}))
    if not events and not any(trip.get("pricing_status") == "completed" for trip in trips):
        raise ValueError(f"No saved pricing found for run {run_id}. Price the trips before comparing invoices.")
    gaps = list(store.db.tollmatch_gps_gaps.find(scope, {"_id": 0}))
    for rows, fields in ((events, ("timestamp",)), (gaps, ("previous_timestamp", "next_timestamp"))):
        for row in rows:
            for field in fields:
                value = row.get(field)
                if isinstance(value, datetime) and value.tzinfo is None:
                    row[field] = value.replace(tzinfo=timezone.utc)
    for event in events:
        if isinstance(event.get("amount"), Decimal128):
            event["amount"] = event["amount"].to_decimal()

    quality = QualityLog(run_id)
    explicit_source = args.invoice_db or args.invoice_collection
    saved = []
    if args.invoice:
        invoices, _ = load_invoices(args.invoice, quality, args.invoice_timezones)
    elif (not explicit_source and not args.invoice_timezones and not reviewed_october_run
          and not inputs.get("invoice_collection") and (saved := store.reconciliation_for_run(run_id))):
        invoices = [dict(row, unit=row["unit_id"], amount=row["billed_amount"]) for row in saved]
        for invoice in invoices:
            stamp = invoice.get("toll_timestamp")
            if isinstance(stamp, datetime) and stamp.tzinfo is None:
                invoice["toll_timestamp"] = stamp.replace(tzinfo=timezone.utc)
    else:
        database = args.invoice_db or (inputs.get("invoice_database") if not explicit_source else None)
        collection = args.invoice_collection or (inputs.get("invoice_collection") if not explicit_source else None)
        if reviewed_october_run and not explicit_source and not collection:
            database = store.db.name
            collection = "tollmatch_invoices_raw"
        database, collection, _, headers = Store.discover_invoice_collection(
            store.client, args.source_db, collection, database, config.MONGO_DB, args.gps_collection)
        apply_known_invoice_timezones(args,database,collection, store.client)
        if reviewed_october_run and collection == "tollmatch_invoices_raw" and database == store.db.name:
            apply_known_invoice_timezones(args, "tollmatch", "tollmatch_ivoices_raw")
        source = store.client[database][collection]
        query = scope if collection == "tollmatch_invoices_raw" and source.find_one(scope, {"_id": 1}) else {}
        if not explicit_source and collection == "tollmatch_invoices_raw" and not query:
            source_runs = source.distinct("run_id")
            recorded_source = (database, collection) == (inputs.get("invoice_database"), inputs.get("invoice_collection"))
            if source_runs and (not recorded_source or len(source_runs) > 1):
                raise ValueError(f"No unambiguous invoices for {run_id} in {database}.{collection}. Pass --invoice or select the source invoice collection.")
        rows = list(source.find(query).sort("_id", 1))
        invoices, _ = load_invoice_records(rows, quality, headers=headers, timezones=args.invoice_timezones)
    if start or end:
        invoices = [invoice for invoice in invoices if invoice["toll_timestamp"] and
                    (start is None or invoice["toll_timestamp"] >= start) and
                    (end is None or invoice["toll_timestamp"] < end)]
    if not invoices:
        raise ValueError("No invoices found for this comparison.")
    if args.expected_invoices is not None and len(invoices) != args.expected_invoices:
        raise ValueError(f"Expected {args.expected_invoices} invoices for {run_id}; found {len(invoices)}")

    source = ((inputs["gps_database"], inputs["gps_collection"], None)
              if inputs.get("gps_database") and inputs.get("gps_collection")
              else (store.db.name, "tollmatch_gps_raw", run_id))
    fleet = saved_fleet_classes(store, args, inputs)
    artifacts = {}
    previous = store.reconciliation_for_run(run_id)
    comparisons, unbilled = reconcile_with_gps(store, args, invoices, events, trips, gaps, run_id, source,
                                              artifacts=artifacts, fleet=fleet)
    counts = dict(Counter(row["status"] for row in comparisons))
    audit = classification_audit(run_id, previous, comparisons, unbilled, artifacts)
    changes = None
    if args.changes_csv:
        selected = {row["transaction_id"] for row in comparisons}
        changes = write_status_changes(args.changes_csv,
                                       [row for row in previous if row["transaction_id"] in selected], comparisons)
    if args.preview:
        print(json.dumps({
            "run_id": run_id, "trips": len(trips), "toll_events": len(events), "invoice_rows": len(comparisons),
            "linked_invoice_rows": sum(row["matched_toll_event_id"] is not None for row in comparisons),
            "gps_supported_invoice_rows": sum(row["gps_confirmed"] for row in comparisons),
            "gps_confirmed_toll_events": sum(bool(event.get("gps_confirmed")) for event in events),
            "match_types": dict(Counter(row["match_type"] for row in comparisons)),
            "reason_codes": dict(Counter(row["match_reason_code"] for row in comparisons)),
            "official_rate_statuses": audit["official_rate_statuses"],
            "status_changes": changes, "unbilled_passages": len(unbilled), "class_sources": audit["class_sources"],
            "plaza_maps": audit["plaza_maps"], "repricing": audit["repricing"],
            "mismatch_amount": sum(row["delta"] or Decimal(0) for row in comparisons
                                   if row["status"] in MISMATCH_STATUSES),
            "review_reasons": dict(Counter(row["match_reason"] for row in comparisons if row["status"] == "Review")),
        }, indent=2, default=str))
        return
    for row in comparisons:
        if row["status"] == "Unassigned":
            quality.add("missing_tag_mapping", row["record_id"], row["unit_id"],
                        "Invoice has no usable unit/tag relationship", "retained_unassigned")

    invoice_issues = {"missing_toll_timestamp", "invalid_invoice_amount", "missing_tag_mapping"}
    previous_quality = store.quality_for_run(run_id)
    quality_rows = [row for row in previous_quality if row["issue_type"] not in invoice_issues]
    if saved:
        current_ids = {row["record_id"] for row in comparisons}
        quality_rows.extend(row for row in previous_quality
                            if row["issue_type"] in invoice_issues - {"missing_tag_mapping"} and
                            (row.get("source_record_id") or row["record_id"].split(":", 2)[-1]) in current_ids)
    quality_rows.extend(format_quality_docs(quality))
    quality_summary = dict(Counter(row["issue_type"] for row in quality_rows))

    previous_stats = run.get("statistics") or {}
    invoice_stats = {**(previous_stats.get("invoice") or {}), "records_received": len(comparisons),
                     "invalid_rows": sum(row["toll_timestamp"] is None or row["billed_amount"] is None for row in comparisons)}
    statistics = {
        **previous_stats, "trip_count": len(trips), "toll_event_count": len(events),
        "invoice_count": len(comparisons), "unbilled_count": len(unbilled),
        "reconciliation_summary": counts, "invoice": invoice_stats, "quality": quality_summary,
        "official_rate_statuses": audit["official_rate_statuses"],
    }
    run.update({"run_id": run_id, "stage": "completed", "status": "completed",
                "completed_at": datetime.now(timezone.utc), "matching_window_minutes": config.MATCH_WINDOW_MINUTES,
                "rate_table_path": args.rate_table,
                "statistics": statistics})
    for field in ("failed_stage", "failed_at", "error"):
        run.pop(field, None)
    store.save_comparison_results(run_id, comparisons, unbilled, quality_rows, run)
    store.db.toll_plaza_map.create_index([("run_id", 1), ("map_id", 1)], unique=True)
    store.replace_run_rows("toll_plaza_map", run_id, "map_id", artifacts["plaza_maps"])
    store.db.toll_plaza_map.delete_many({"run_id": run_id,
                                       "map_id": {"$nin": [row["map_id"] for row in artifacts["plaza_maps"]]}})
    store.replace_run_rows("tollmatch_toll_events", run_id, "event_id", artifacts["selected_rates"])

    path = Path(args.output_dir) / f"tollmatch_comparison_{run_id}.xlsx"
    path.parent.mkdir(parents=True, exist_ok=True)
    audit_path = path.with_name(f"tollmatch_audit_{run_id}.json")
    audit_path.write_text(json.dumps(audit, indent=2, default=str) + "\n", encoding="utf-8")
    persisted = store.reconciliation_for_run(run_id)
    csv_path = generate_csv(path.with_suffix(".csv"), persisted)
    report = generate(path, persisted, unbilled, quality_summary, trips, {"quality_rows": quality_rows})
    print(json.dumps({"run_id": run_id, "invoice_rows": len(comparisons),
                      "reconciliation_summary": counts,
                      "saved_collection": f"{store.db.name}.tollmatch_reconciliation",
                      "csv_report": str(Path(csv_path).resolve()), "report": str(Path(report).resolve()),
                      "audit": str(audit_path.resolve())}, indent=2))


def main(argv=None):
    ap=argparse.ArgumentParser(description="Run independent TollMatch reconciliation pipeline")
    ap.add_argument("--gps",help="Local GPS Parquet file; omit with --invoice to read from MongoDB")
    ap.add_argument("--invoice",help="Local invoice CSV file. Use with --gps or --compare-only")
    ap.add_argument("--source-db",default=config.MONGO_SOURCE_DB,help="MongoDB database containing GPS inputs (default: tollmatch)")
    ap.add_argument("--trips-db",help="Database containing saved trips for --price-existing-trips or --compare-only (defaults to --source-db)")
    ap.add_argument("--gps-collection",default=config.MONGO_GPS_COLLECTION,help="MongoDB GPS collection (default: tollmatch_gps_raw)")
    ap.add_argument("--gps-timezone", help="IANA timezone for naive GPS times; per-record time_zone/timezone takes precedence")
    ap.add_argument("--invoice-db",help="MongoDB database containing invoices; auto-discovered when omitted")
    ap.add_argument("--invoice-collection",default=config.MONGO_INVOICE_COLLECTION or None,help="MongoDB invoice collection; auto-detected when omitted")
    ap.add_argument("--invoice-timezone-map",help="JSON timezone rules for the invoice source")
    ap.add_argument("--vehicle-collection", help="Fleet master collection for saved-trip pricing and reconciliation")
    ap.add_argument("--from",dest="from_date"); ap.add_argument("--to",dest="to_date"); ap.add_argument("--toll-zones")
    ap.add_argument("--rate-table", default=str(DEFAULT_RATE_TABLE), help="Dated official agency rate catalog JSON")
    ap.add_argument("--trip-geofences", help="GeoJSON facility polygons for identifying trip-ending stays")
    ap.add_argument("--vehicle-batch-size",type=int,default=config.VEHICLE_BATCH_SIZE,help="Number of vehicles per trip-calculation batch (default: 10)")
    ap.add_argument("--trip-workers",type=int,default=config.TRIP_WORKERS,help="Number of vehicles to process in parallel for trip detection (default: 4)")
    ap.add_argument("--query-batch-size",type=int,default=config.QUERY_BATCH_SIZE,help="MongoDB cursor batch size when streaming GPS per vehicle (default: 5000)")
    ap.add_argument("--invoice-batch-size",type=int,default=config.INVOICE_BATCH_SIZE,help="MongoDB cursor batch size when streaming invoices for matching (default: 2000)")
    ap.add_argument("--run-id"); ap.add_argument("--output-dir",default="results")
    mode=ap.add_mutually_exclusive_group()
    mode.add_argument("--price-existing-trips",action="store_true",
                    help="Price the latest saved trips (or --run-id), then compare them with discovered invoices")
    mode.add_argument("--compare-only",action="store_true",
                      help="Compare invoices against saved toll events for --run-id, save results and export CSV and Excel")
    ap.add_argument("--preview", action="store_true", help="Summarize --compare-only results without writing")
    ap.add_argument("--changes-csv", help="Write a row-level diff against the run's saved results in compare-only mode")
    ap.add_argument("--evidence", help="Reviewed JSON crosswalk, transaction billing and transponder evidence")
    ap.add_argument("--reprice-classes", action="store_true", help="Request missing axle class prices from TollGuru in compare-only mode")
    ap.add_argument("--expected-invoices", type=int, help="Require this many invoice rows in compare-only mode")
    ap.add_argument("--pricing-workers",type=int,default=int(os.getenv("TOLLMATCH_WORKERS","5")),
                    help="Parallel TollGuru request workers for saved trips (default: TOLLMATCH_WORKERS or 5)")
    ap.add_argument("--gps-workers",type=int,default=5,
                    help="Parallel vehicle GPS loads for saved trips (default: 5)")
    args=ap.parse_args(argv)
    if args.gps_timezone:
        try:
            ZoneInfo(args.gps_timezone)
        except (ValueError, ZoneInfoNotFoundError):
            ap.error(f"Unknown IANA timezone for --gps-timezone: {args.gps_timezone}")
    if (args.preview or args.changes_csv) and not args.compare_only:
        ap.error("--preview and --changes-csv require --compare-only")
    if args.reprice_classes and (not args.compare_only or args.preview or args.from_date or args.to_date):
        ap.error("--reprice-classes requires a full saved-run comparison with --compare-only")
    if args.expected_invoices is not None and (not args.compare_only or args.expected_invoices < 1):
        ap.error("--expected-invoices requires --compare-only and a positive count")
    args.evidence = load_evidence(args.evidence)
    args.official_rates = load_official_rates(args.rate_table)
    args.invoice_timezones=load_invoice_timezones(args.invoice_timezone_map) if args.invoice_timezone_map else None
    args.trips_db=args.trips_db or args.source_db
    if config.GAP_FLAG_MINUTES <= 0 or config.MATCH_WINDOW_MINUTES <= 0: raise ValueError("Gap and matching thresholds must be positive")
    if args.vehicle_batch_size <= 0: raise ValueError("Vehicle batch size must be positive")
    if args.trip_workers <= 0: raise ValueError("Trip workers must be positive")
    if args.pricing_workers <= 0: raise ValueError("Pricing workers must be positive")
    if args.gps_workers <= 0: raise ValueError("GPS loading workers must be positive")
    if args.query_batch_size <= 0 or args.invoice_batch_size <= 0: raise ValueError("Query and invoice batch sizes must be positive")
    if args.compare_only:
        if not args.run_id or args.gps:
            ap.error("--compare-only requires --run-id and does not take --gps")
    elif bool(args.gps)!=bool(args.invoice):
        ap.error("Pass both --gps and --invoice for local files, or omit both to read the uploaded MongoDB collections")
    start=datetime.fromisoformat(args.from_date).replace(tzinfo=timezone.utc) if args.from_date else None
    end=datetime.fromisoformat(args.to_date).replace(tzinfo=timezone.utc) if args.to_date else None
    started_at=datetime.now(timezone.utc)
    invoice_error=None
    invoices=[]; invoice_stats={"source_headers":[],"records_received":0,"invalid_rows":0}
    gps_rows=[]; grouped={}; gps_stats={"records_received":0,"valid_records":0,"units":0}
    query_mode=not bool(args.gps)
    source_client=None
    gps_field_map=None; unit_summaries=[]; raw_ids_by_unit={}
    estimated_gps_count=0; estimated_invoice_count=0
    invoice_database=None; invoice_collection=None; invoice_headers=[]
    gps_ref_source=None
    run_id=None; run=None

    store=Store(config.MONGO_URI,config.MONGO_DB)
    if args.compare_only:
        try:
            store.db=store.client[args.trips_db]
            compare_saved_tolls(store,args,start,end)
        finally:
            store.close()
        return
    if args.price_existing_trips:
        store.db=store.client[args.trips_db]
        try:
            price_existing_trips(store,args.run_id,args)
        finally:
            store.close()
        return
    current_stage="loading_metadata"
    try:
        # Stage 1/6: Load local files OR query only lightweight metadata/unit aggregates from MongoDB.
        if query_mode:
            source_client=MongoClient(config.MONGO_URI,serverSelectionTimeoutMS=7000)
            with Spinner("[1/6] Querying GPS schema, vehicles & unit list"):
                unit_summaries,gps_field_map,vehicle_source,estimated_gps_count=Store.detect_units_from_mongo(
                    source_client,args.source_db,args.gps_collection
                )
                invoice_classes={}
                try:
                    invoice_database,invoice_collection,estimated_invoice_count,invoice_headers=Store.discover_invoice_collection(
                        source_client,args.source_db,args.invoice_collection,args.invoice_db,config.MONGO_DB,args.gps_collection
                    )
                    apply_known_invoice_timezones(args,invoice_database,invoice_collection,source_client)
                    invoice_classes=Store.invoice_vehicle_classes(source_client,invoice_database,invoice_collection,invoice_headers)
                except ValueError as exc:
                    # Allow GPS unit detection, trip calculation, saving trips, and pricing to run first.
                    invoice_database=None; invoice_collection=None; invoice_error=exc
                run_id=args.run_id or Store.compute_mongo_run_id(
                    source_client,args.source_db,args.gps_collection,invoice_database,invoice_collection,start,end,
                    args.gps_timezone
                )
                quality=QualityLog(run_id)
                vehicle_configs=configs_from_vehicle_and_classes(vehicle_source,invoice_classes)
                raw_ids_by_unit={s["unit_id"]:s["raw_ids"] for s in unit_summaries}
                input_description={"mode":"mongodb_query","gps_database":args.source_db,"gps_collection":args.gps_collection,
                                   "vehicle_collection":"vehicles" if vehicle_source else None,
                                   "invoice_database":invoice_database,"invoice_collection":invoice_collection,
                                   "query_batch_size":args.query_batch_size,"invoice_batch_size":args.invoice_batch_size}
                gps_ref_source={"database":args.source_db,"collection":args.gps_collection}
                gps_stats={"source_schema":f"{args.source_db}.{args.gps_collection}","records_estimated":estimated_gps_count,
                           "records_received":0,"valid_records":0,"units":len(unit_summaries)}
                invoice_stats={"source_headers":invoice_headers,"records_estimated":estimated_invoice_count,
                               "records_received":0,"invalid_rows":0}
            print(f"Query mode: ~{estimated_gps_count:,} GPS docs across {len(unit_summaries)} units from {args.source_db}.{args.gps_collection} | ~{estimated_invoice_count:,} invoice docs from {invoice_database}.{invoice_collection} (run_id={run_id}) | batch: {args.query_batch_size} GPS, {args.invoice_batch_size} invoices",file=sys.stderr,flush=True)
            if estimated_gps_count>50000 and gps_field_map.get("unit") and not Store.has_unit_index(source_client,args.source_db,args.gps_collection,gps_field_map["unit"]):
                uf=gps_field_map["unit"]
                tf=gps_field_map.get("gps_timestamp") or "gps_timestamp"
                print(f"Warning: {args.source_db}.{args.gps_collection} has no index on '{uf}' (~{estimated_gps_count:,} docs). Per-vehicle queries will scan the collection until indexed: db.{args.gps_collection}.createIndex({{{uf}: 1, {tf}: 1}})",file=sys.stderr,flush=True)
        else:
            with Spinner("[1/6] Loading GPS and input data"):
                run_id=args.run_id or stable_run_id(args.gps,args.invoice,args.gps_timezone)
                quality=QualityLog(run_id)
                gps_rows,grouped,gps_stats=load_gps(args.gps,quality,start=start,end=end,
                                                    default_timezone=args.gps_timezone)
                invoices,invoice_stats=load_invoices(args.invoice,quality,args.invoice_timezones)
                estimated_gps_count=len(gps_rows)
                estimated_invoice_count=len(invoices)
                input_description={"mode":"files","gps":str(Path(args.gps).resolve()),"invoice":str(Path(args.invoice).resolve())}
                vehicle_configs=configs_from_invoices(invoices)
            print(f"Loaded {len(gps_rows)} GPS records across {len(grouped)} units | {len(invoices)} invoice rows (run_id={run_id})",file=sys.stderr,flush=True)
        if invoice_error is not None:
            print(f"Notice: Invoice discovery deferred (will fail at matching step): {invoice_error}",file=sys.stderr,flush=True)

        if args.invoice_timezone_map:
            input_description["invoice_timezone_map"] = str(Path(args.invoice_timezone_map).resolve())
        if args.gps_timezone:
            input_description["gps_timezone"] = args.gps_timezone
        run={"run_id":run_id,"status":"running","stage":"detecting_units","started_at":started_at,"completed_at":None,
             "inputs":input_description,"statistics":{"gps":gps_stats,"invoice":invoice_stats},
             "gap_flag_minutes":config.GAP_FLAG_MINUTES,"matching_window_minutes":config.MATCH_WINDOW_MINUTES,
             "pricing_summary":{"completed":0,"incomplete":0},
             "rate_table_path":args.rate_table,"toll_zone_path":args.toll_zones,
             "trip_geofence_path":args.trip_geofences}

        # Stage 2/6: Save all detected units (name + ID) to MongoDB before trip detection.
        current_stage="saving_units"
        if query_mode:
            unit_docs=detect_units_from_summaries(unit_summaries,vehicle_configs,run_id)
            gps_to_persist=[]
        else:
            unit_docs=detect_units(grouped,gps_rows,vehicle_configs,run_id)
            gps_to_persist=gps_rows
        units_by_id={doc["unit_id"]:doc for doc in unit_docs}
        unit_names={doc["unit_id"]:doc["unit_name"] for doc in unit_docs}
        units_list=[doc["unit_id"] for doc in unit_docs]
        unit_point_counts={doc["unit_id"]:doc["gps_point_count"] for doc in unit_docs}
        run.update({"stage":"saving_units","unit_count":len(unit_docs),"trip_workers":args.trip_workers})
        save_units_bar=ProgressBar("[2/6] Saving detected units to MongoDB" if query_mode else "[2/6] Saving detected units & GPS")
        store.save_units_stage(run_id,unit_docs,gps_to_persist,{**run,"stage":"units_saved","units_saved_at":datetime.now(timezone.utc)},
                               progress=save_units_bar.update,clear_gps=not query_mode)
        save_units_bar.finish()
        run["stage"]="units_saved"
        preview=", ".join(f"{d['unit_name']} ({d['unit_id']})" if d["unit_name"]!=d["unit_id"] else d["unit_id"] for d in unit_docs[:10])
        if len(unit_docs)>10: preview+=f", ... +{len(unit_docs)-10} more"
        gps_saved_note=f" | {len(gps_to_persist)} GPS records to tollmatch_gps_raw" if gps_to_persist else " | GPS streamed per vehicle from source"
        print(f"[2/6] Saved {len(unit_docs)} units to tollmatch_units{gps_saved_note}" + (f" | {preview}" if preview else ""),file=sys.stderr,flush=True)

        # Stage 3/6: Run trip detection in parallel (4 vehicles by default), streaming only each vehicle's GPS.
        current_stage="calculating_trips"
        total_units=len(units_list)
        gps_totals_lock=threading.Lock()
        gps_totals={"received":0,"valid":0,"invalid":0,"duplicates":0}
        now_utc=datetime.now(timezone.utc)
        print(f"[3/6] Starting parallel trip detection ({args.trip_workers} vehicles at a time, {total_units} total, left: {total_units})...",file=sys.stderr,flush=True)

        def load_one_unit_gps(unit_id,local_q):
            batches=Store.iter_unit_gps_batches(
                source_client,args.source_db,args.gps_collection,
                raw_ids_by_unit[unit_id],gps_field_map,batch_size=args.query_batch_size
            )
            pts,unit_stats=normalize_gps_batches(
                batches, unit_id, local_q, field_map=gps_field_map, now=now_utc, start=start, end=end,
                default_timezone=args.gps_timezone)
            with gps_totals_lock:
                for k in gps_totals:
                    gps_totals[k]+=unit_stats[k]
            return pts,unit_stats

        def save_unit(unit_id,unit_trips,unit_gaps,status,error_reason,snapshot):
            unit_trip_docs=build_trip_docs(unit_trips,run_id,gps_ref_source=gps_ref_source)
            unit_gap_docs=[dict(g,gap_id=f"{g['unit_id']}:{g['previous_timestamp'].isoformat()}") for g in unit_gaps]
            unit_doc=dict(units_by_id[unit_id])
            unit_doc.update({
                "trip_status":status,
                "trip_count":len(unit_trips),
                "gap_count":len(unit_gaps),
                "distance_km":snapshot["unit_distance_km"],
                "error":error_reason,
                "trips_saved_at":datetime.now(timezone.utc),
            })
            units_by_id[unit_id]=unit_doc
            run["stage"]="calculating_trips"
            run["trip_progress"]=snapshot
            run["statistics"].update({
                "unit_count":len(unit_docs),
                "trip_count":snapshot["trips"],
                "gap_count":snapshot["gaps"],
                "total_distance_km":snapshot["distance_km"],
                "skipped_units":snapshot["skipped_units"],
                "failed_units":snapshot["failed_units"],
                "quality":quality.summary(),
            })
            store.save_unit_trips(run_id,unit_doc,unit_trip_docs,unit_gap_docs,format_quality_docs(quality),run)

        with TemporaryDirectory(prefix="tollmatch-ticket-") as bridge_cache:
            trips,gaps=process_trips(grouped,vehicle_configs,run_id,quality,config.GAP_FLAG_MINUTES,
                                     load_json(args.toll_zones),workers=args.trip_workers,
                                     trip_geofences=load_json(args.trip_geofences) if args.trip_geofences else None,
                                     unit_names=unit_names,on_unit_complete=save_unit,
                                     units_list=units_list,
                                     gps_loader=load_one_unit_gps if query_mode else None,
                                     unit_point_counts=unit_point_counts,
                                     bridge_pricing=ticket_bridge_pricing(config.TOLLGURU_API_URL, config.TOLLGURU_API_KEY, bridge_cache))
        if query_mode:
            gps_stats["records_received"]=gps_totals["received"]
            gps_stats["valid_records"]=gps_totals["valid"]
            gps_stats["invalid_records"]=gps_totals["invalid"]
            gps_stats["duplicates"]=gps_totals["duplicates"]
            gps_records_count=gps_totals["received"]
        else:
            gps_records_count=len(gps_rows)
        total_distance_km=round(sum(float(t.get("distance_km") or 0.0) for t in trips),2)
        skipped_count=run.get("trip_progress",{}).get("skipped_units",0)
        run["stage"]="trips_saved"
        run["trips_saved_at"]=datetime.now(timezone.utc)
        run["statistics"].update({"gps":gps_stats,"unit_count":len(unit_docs),"trip_count":len(trips),"gap_count":len(gaps),
                                  "total_distance_km":total_distance_km,"skipped_units":skipped_count,
                                  "quality":quality.summary()})
        store.update_run(run_id,run)
        print(f"[3/6] Trip detection complete & saved: {len(trips)} trips | {total_distance_km:.1f} km | {len(gaps)} gaps | {total_units} vehicles ({skipped_count} skipped, left: 0)",file=sys.stderr,flush=True)

        # Stage 4/6: Find costs for the saved trips and persist costs to MongoDB.
        current_stage="pricing_trips"
        workers=int(os.getenv("TOLLMATCH_WORKERS","5"))
        print(f"[4/6] Finding costs for {len(trips)} saved trips (workers: {workers})...",file=sys.stderr,flush=True)
        produced_by_trip,pricing=price_trips_parallel(trips,run_id,workers)
        events=[event for group in produced_by_trip for event in group]
        events_by_trip={trip["trip_id"]:group for trip,group in zip(trips,produced_by_trip)}
        for trip,meta in zip(trips,pricing):
            if meta["status"]!="completed":
                quality.add("tollguru_incomplete",trip["trip_id"],trip["vehicle_id"],meta.get("reason","Incomplete response"),"trip_retained_unpriced")
        response_docs=[]
        for trip in trips:
            meta=trip.get("tollguru") or {}
            if meta.get("raw_response") is not None:
                response_docs.append({"run_id":run_id,"trip_id":trip["trip_id"],"unit_id":trip["vehicle_id"],
                                      "status":meta.get("status"),"response":meta["raw_response"],"reason":meta.get("reason")})
        priced_trip_docs=build_trip_docs(trips,run_id,events_by_trip,gps_ref_source=gps_ref_source)
        pricing_summary={"completed":sum(x["status"]=="completed" for x in pricing),
                         "incomplete":sum(x["status"]!="completed" for x in pricing)}
        total_calculated_cost=sum((e["amount"] for e in events if e.get("amount") is not None),Decimal(0))
        run["pricing_summary"]=pricing_summary
        run["statistics"].update({"toll_event_count":len(events),"total_calculated_cost":total_calculated_cost,"quality":quality.summary()})
        save_pricing_bar=ProgressBar("[4/6] Saving trip costs to MongoDB")
        store.save_pricing_stage(run_id,priced_trip_docs,events,response_docs,format_quality_docs(quality),
                                 {**run,"stage":"trips_priced","trips_priced_at":datetime.now(timezone.utc)},
                                 progress=save_pricing_bar.update)
        save_pricing_bar.finish()
        run["stage"]="trips_priced"
        print(f"[4/6] Trip costs saved: {len(events)} toll events | completed: {pricing_summary['completed']} | incomplete: {pricing_summary['incomplete']} | total calculated: {total_calculated_cost}",file=sys.stderr,flush=True)

        # Stage 5/6: Match calculated trip costs with invoices (streaming in batches in MongoDB mode).
        current_stage="invoice_matching"
        if invoice_error is not None:
            raise invoice_error
        if query_mode:
            invoice_offset=0
            invalid_invoices=0
            reading_invoices_raw=(invoice_database==config.MONGO_DB and invoice_collection=="tollmatch_invoices_raw")
            store.prepare_reconciliation_stage(run_id,{**run,"stage":"matching_invoices"},clear_invoices=not reading_invoices_raw)
            match_bar=ProgressBar("[5/6] Loading invoices")
            match_bar.update(0,estimated_invoice_count)
            for raw_batch in Store.iter_invoice_batches(source_client,invoice_database,invoice_collection,batch_size=args.invoice_batch_size):
                inv_batch,batch_stats=load_invoice_records(raw_batch,quality,headers=invoice_headers,index_offset=invoice_offset,
                                                           timezones=args.invoice_timezones)
                invoices.extend(inv_batch)
                invoice_offset+=len(inv_batch)
                invalid_invoices+=batch_stats.get("invalid_rows",0)
                match_bar.update(invoice_offset,max(invoice_offset,estimated_invoice_count))
            match_bar.update(invoice_offset,invoice_offset)
            match_bar.finish()
            rec,unbilled=reconcile_with_gps(store,args,invoices,events,trips,gaps,run_id,(args.source_db,args.gps_collection,None))
            for row in rec:
                if row["status"]=="Unassigned":
                    quality.add("missing_tag_mapping",row["record_id"],row.get("unit_id"),"Invoice has no usable unit/tag relationship","retained_unassigned")
            if invoices:
                store.save_reconciliation_batch(run_id,[] if reading_invoices_raw else invoices,rec)
            invoice_stats.update({"records_received":invoice_offset,"invalid_rows":invalid_invoices})
            reconciliation_summary=dict(Counter(row["status"] for row in rec))
            invoice_rows_count=invoice_offset
            completed_at=datetime.now(timezone.utc)
            stats={"gps":gps_stats,"invoice":invoice_stats,"unit_count":len(unit_docs),"trip_count":len(trips),"gap_count":len(gaps),
                   "total_distance_km":total_distance_km,"skipped_units":skipped_count,
                   "toll_event_count":len(events),"total_calculated_cost":total_calculated_cost,
                   "invoice_count":invoice_rows_count,"unbilled_count":len(unbilled),
                   "reconciliation_summary":reconciliation_summary,"quality":quality.summary()}
            run.update({"status":"completed","stage":"completed","completed_at":completed_at,"statistics":stats})
            with Spinner("[5/6] Finalizing reconciliation in MongoDB"):
                store.finalize_reconciliation_stage(run_id,unbilled,format_quality_docs(quality),run)
        else:
            match_bar=ProgressBar("[5/6] Matching with invoices")
            rec,unbilled=reconcile(invoices,events,trips,gaps,run_id,config.MATCH_WINDOW_MINUTES,progress=match_bar.update,evidence=args.evidence,gps_points=grouped,official_rates=args.official_rates)
            match_bar.finish()
            for row in rec:
                if row["status"]=="Unassigned":
                    quality.add("missing_tag_mapping",row["record_id"],row.get("unit_id"),"Invoice has no usable unit/tag relationship","retained_unassigned")
            reconciliation_summary=dict(Counter(row["status"] for row in rec))
            invoice_rows_count=len(rec)
            completed_at=datetime.now(timezone.utc)
            stats={"gps":gps_stats,"invoice":invoice_stats,"unit_count":len(unit_docs),"trip_count":len(trips),"gap_count":len(gaps),
                   "total_distance_km":total_distance_km,"skipped_units":skipped_count,
                   "toll_event_count":len(events),"total_calculated_cost":total_calculated_cost,
                   "invoice_count":invoice_rows_count,"unbilled_count":len(unbilled),
                   "reconciliation_summary":reconciliation_summary,"quality":quality.summary()}
            run.update({"status":"completed","stage":"completed","completed_at":completed_at,"statistics":stats})
            save_rec_bar=ProgressBar("[5/6] Saving reconciliation to MongoDB")
            store.save_reconciliation_stage(run_id,invoices,rec,unbilled,format_quality_docs(quality),run,progress=save_rec_bar.update)
            save_rec_bar.finish()

        # Stage 6/6: Report reads canonical persisted reconciliation data so summary figures are database-derived.
        with Spinner("[6/6] Generating Excel report"):
            persisted=store.reconciliation_for_run(run_id)
            persisted_quality=store.quality_for_run(run_id)
            out=Path(args.output_dir)/f"tollmatch_reconciliation_{run_id}.xlsx"
            csv_report=generate_csv(out.with_suffix(".csv"),persisted)
            report=generate(out,persisted,unbilled,quality.summary(),priced_trip_docs,{**run,"quality_rows":persisted_quality})
    except Exception as exc:
        if run is not None and run_id is not None:
            try:
                run.update({"status":"failed","failed_stage":current_stage,"error":str(exc)[:1000],"failed_at":datetime.now(timezone.utc)})
                store.update_run(run_id,run)
            except Exception:
                pass
        raise
    finally:
        store.close()
        if source_client is not None:
            source_client.close()
    print(json.dumps({"run_id":run_id,"units":len(unit_docs),"gps_records":gps_records_count,"trips":len(trips),
                      "total_distance_km":total_distance_km,"skipped_units":skipped_count,
                      "trip_workers":args.trip_workers,"invoice_rows":invoice_rows_count,
                      "reconciliation_rows":len(persisted),"toll_events":len(events),
                      "total_calculated_cost":total_calculated_cost,"pricing_summary":pricing_summary,
                      "reconciliation_summary":reconciliation_summary,"unbilled":len(unbilled),
                      "quality":quality.summary(),"csv_report":str(Path(csv_report).resolve()),"report":str(Path(report).resolve())},indent=2,default=str))

if __name__=="__main__":
    try: main()
    except Exception as exc:
        print(f"TollMatch failed: {exc}",file=sys.stderr); raise
