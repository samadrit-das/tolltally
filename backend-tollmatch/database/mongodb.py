from decimal import Decimal
import hashlib
import json
from bson.decimal128 import Decimal128
from pymongo import MongoClient, ASCENDING, UpdateOne
from pymongo.errors import BulkWriteError
from datetime import datetime, timezone
from ingestion.identifiers import identifier
from ingestion.gps_ingestion import MOTION_FIELDS

_GPS_FIELD_ALIASES = {
    "unit": ("unit", "unit_id", "vehicle_id", "vehicle", "transponder_id"),
    "latitude": ("latitude", "lat"),
    "longitude": ("longitude", "lon", "lng"),
    "gps_timestamp": ("gps_timestamp", "timestamp", "time", "recorded_at"),
}
_UNIT_NAME_ALIASES = ("vehicle_name", "unit_name", "name", "label", "display_name", "plate", "license_plate", "truck_name")
_INVOICE_UNIT_ALIASES = ("unit", "unit_id", "vehicle_id", "vehicleid")
_INVOICE_CLASS_ALIASES = ("toll_class", "tollclass")

def clean(value):
    if isinstance(value,Decimal): return Decimal128(value)
    if hasattr(value,"item"):
        try: return clean(value.item())
        except (ValueError,TypeError): pass
    if hasattr(value,"to_pydatetime"):
        try: return value.to_pydatetime()
        except (ValueError,TypeError): pass
    if isinstance(value,float) and (value!=value or value in (float("inf"),float("-inf"))): return None
    if isinstance(value,dict): return {k:clean(v) for k,v in value.items()}
    if isinstance(value,list): return [clean(v) for v in value]
    return value

class Store:
    def __init__(self,uri,db_name):
        self.client=MongoClient(uri,serverSelectionTimeoutMS=7000); self.db=self.client[db_name]
    def setup(self):
        self.db.tollmatch_gps_raw.create_index([("run_id",ASCENDING),("_record_id",ASCENDING)],unique=True)
        for name,key in (("tollmatch_units","unit_id"),("tollmatch_invoices_raw","record_id"),("tollmatch_trips","trip_id"),("tollmatch_toll_events","event_id"),("tollmatch_reconciliation","record_id"),("tollmatch_unbilled_tolls","event_id"),("tollmatch_tollguru_responses","trip_id"),("tollmatch_gps_gaps","gap_id")):
            self.db[name].create_index([("run_id",ASCENDING),(key,ASCENDING)],unique=True)
        self.db.tollmatch_quality_logs.create_index([("run_id",ASCENDING),("record_id",ASCENDING),("issue_type",ASCENDING)])
    def clear_run_collections(self,run_id,collections):
        for collection in collections:
            self.db[collection].delete_many({"run_id":run_id})
    def replace_run_rows(self,name,run_id,key,rows,progress=None,batch_size=500):
        collection=self.db[name]
        total=len(rows)
        if not total:
            if progress: progress(0,0)
            return
        done=0
        for start in range(0,total,batch_size):
            chunk=rows[start:start+batch_size]
            ops=[]
            for row in chunk:
                doc=clean(dict(row)); doc["run_id"]=run_id
                ops.append(UpdateOne({"run_id":run_id,key:doc.get(key)},{"$set":doc},upsert=True))
            collection.bulk_write(ops,ordered=False)
            done+=len(chunk)
            if progress: progress(done,total)
    def update_run(self,run_id,run_doc):
        self.db.tollmatch_pipeline_runs.replace_one({"run_id":run_id},clean(run_doc),upsert=True)
    def save_stage_collections(self,run_id,items,clear_collections,run_doc,progress=None):
        self.clear_run_collections(run_id,clear_collections)
        total=sum(len(rows) for _,_,rows in items)
        done=0
        if progress: progress(0,total)
        for name,key,rows in items:
            offset=done
            def step(chunk_done,_chunk_total,base=offset):
                if progress and _chunk_total: progress(base+chunk_done,total)
            self.replace_run_rows(name,run_id,key,rows,progress=step if progress else None)
            done+=len(rows)
        if run_doc is not None:
            self.update_run(run_id,run_doc)
    def save_units_stage(self,run_id,unit_docs,gps_rows,run_doc,progress=None,clear_gps=True):
        self.setup()
        clear=["tollmatch_units","tollmatch_trips","tollmatch_gps_gaps","tollmatch_quality_logs",
               "tollmatch_toll_events","tollmatch_tollguru_responses",
               "tollmatch_reconciliation","tollmatch_unbilled_tolls"]
        if clear_gps:
            clear.insert(1,"tollmatch_gps_raw")
        items=[("tollmatch_units","unit_id",unit_docs)]
        if gps_rows:
            items.append(("tollmatch_gps_raw","_record_id",gps_rows))
        self.save_stage_collections(run_id,items,tuple(clear),run_doc,progress=progress)
    def save_unit_trips(self,run_id,unit_doc,trip_docs,gap_docs,quality_rows=None,run_doc=None):
        if trip_docs:
            self.replace_run_rows("tollmatch_trips",run_id,"trip_id",trip_docs)
        if gap_docs:
            self.replace_run_rows("tollmatch_gps_gaps",run_id,"gap_id",gap_docs)
        if unit_doc is not None:
            self.replace_run_rows("tollmatch_units",run_id,"unit_id",[unit_doc])
        if quality_rows is not None:
            self.clear_run_collections(run_id,("tollmatch_quality_logs",))
            self.replace_run_rows("tollmatch_quality_logs",run_id,"record_id",quality_rows)
        if run_doc is not None:
            self.update_run(run_id,run_doc)
    def prepare_trips_stage(self,run_id,gps_rows,run_doc,progress=None):
        self.setup()
        clear=("tollmatch_gps_raw","tollmatch_trips","tollmatch_gps_gaps","tollmatch_quality_logs",
               "tollmatch_toll_events","tollmatch_tollguru_responses","tollmatch_invoices_raw",
               "tollmatch_reconciliation","tollmatch_unbilled_tolls")
        items=[("tollmatch_gps_raw","_record_id",gps_rows)]
        self.save_stage_collections(run_id,items,clear,run_doc,progress=progress)
    def save_trip_batch(self,run_id,trip_docs,gap_docs,quality_rows=None,run_doc=None):
        if trip_docs:
            self.replace_run_rows("tollmatch_trips",run_id,"trip_id",trip_docs)
        if gap_docs:
            self.replace_run_rows("tollmatch_gps_gaps",run_id,"gap_id",gap_docs)
        if quality_rows is not None:
            self.clear_run_collections(run_id,("tollmatch_quality_logs",))
            self.replace_run_rows("tollmatch_quality_logs",run_id,"record_id",quality_rows)
        if run_doc is not None:
            self.update_run(run_id,run_doc)
    def save_trips_stage(self,run_id,gps_rows,trip_docs,gap_docs,quality_rows,run_doc,progress=None):
        self.setup()
        clear=("tollmatch_gps_raw","tollmatch_trips","tollmatch_gps_gaps","tollmatch_quality_logs",
               "tollmatch_toll_events","tollmatch_tollguru_responses","tollmatch_invoices_raw",
               "tollmatch_reconciliation","tollmatch_unbilled_tolls")
        items=[("tollmatch_gps_raw","_record_id",gps_rows),
               ("tollmatch_trips","trip_id",trip_docs),
               ("tollmatch_gps_gaps","gap_id",gap_docs),
               ("tollmatch_quality_logs","record_id",quality_rows)]
        self.save_stage_collections(run_id,items,clear,run_doc,progress=progress)
    def save_pricing_stage(self,run_id,trip_docs,events,response_docs,quality_rows,run_doc,progress=None):
        clear=("tollmatch_toll_events","tollmatch_tollguru_responses","tollmatch_quality_logs")
        items=[("tollmatch_toll_events","event_id",events),
               ("tollmatch_tollguru_responses","trip_id",response_docs),
               ("tollmatch_trips","trip_id",trip_docs),
               ("tollmatch_quality_logs","record_id",quality_rows)]
        self.save_stage_collections(run_id,items,clear,run_doc,progress=progress)
    def prepare_reconciliation_stage(self,run_id,run_doc=None,clear_invoices=True):
        clear=["tollmatch_reconciliation","tollmatch_unbilled_tolls"]
        if clear_invoices:
            clear.insert(0,"tollmatch_invoices_raw")
        self.clear_run_collections(run_id,tuple(clear))
        if run_doc is not None:
            self.update_run(run_id,run_doc)
    def save_reconciliation_batch(self,run_id,invoices,rec):
        if invoices:
            self.replace_run_rows("tollmatch_invoices_raw",run_id,"record_id",invoices)
        if rec:
            self.replace_run_rows("tollmatch_reconciliation",run_id,"record_id",rec)
    def save_comparison_results(self, run_id, comparisons, unbilled, quality_rows, run_doc):
        outputs = (
            ("tollmatch_reconciliation", "record_id", comparisons),
            ("tollmatch_unbilled_tolls", "event_id", unbilled),
            ("tollmatch_quality_logs", "record_id", quality_rows),
        )
        scope = {"run_id": run_id}
        for name, key, rows in outputs:
            collection = self.db[name]
            current_keys = {row[key] for row in rows}
            obsolete = [row["_id"] for row in collection.find(scope, {key: 1})
                        if row.get(key) not in current_keys]
            self.replace_run_rows(name, run_id, key, rows)
            for start in range(0, len(obsolete), 500):
                collection.delete_many({**scope, "_id": {"$in": obsolete[start:start + 500]}})
        self.update_run(run_id, run_doc)
    def finalize_reconciliation_stage(self,run_id,unbilled,quality_rows,run_doc):
        self.clear_run_collections(run_id,("tollmatch_unbilled_tolls","tollmatch_quality_logs"))
        if unbilled:
            self.replace_run_rows("tollmatch_unbilled_tolls",run_id,"event_id",unbilled)
        if quality_rows:
            self.replace_run_rows("tollmatch_quality_logs",run_id,"record_id",quality_rows)
        if run_doc is not None:
            self.update_run(run_id,run_doc)
    def save_reconciliation_stage(self,run_id,invoices,rec,unbilled,quality_rows,run_doc,progress=None):
        clear=("tollmatch_invoices_raw","tollmatch_reconciliation","tollmatch_unbilled_tolls","tollmatch_quality_logs")
        items=[("tollmatch_invoices_raw","record_id",invoices),
               ("tollmatch_reconciliation","record_id",rec),
               ("tollmatch_unbilled_tolls","event_id",unbilled),
               ("tollmatch_quality_logs","record_id",quality_rows)]
        self.save_stage_collections(run_id,items,clear,run_doc,progress=progress)
    def save_run(self,run_id,rows,progress=None):
        self.setup()
        # Replace only this run's deterministic output; other run IDs remain untouched.
        clear=("tollmatch_gps_raw","tollmatch_invoices_raw","tollmatch_trips","tollmatch_toll_events","tollmatch_reconciliation","tollmatch_unbilled_tolls","tollmatch_quality_logs","tollmatch_tollguru_responses","tollmatch_gps_gaps")
        items=[("tollmatch_gps_raw","_record_id",rows["gps"])]
        for name,key in (("tollmatch_invoices_raw","record_id"),("tollmatch_trips","trip_id"),("tollmatch_toll_events","event_id"),("tollmatch_reconciliation","record_id"),("tollmatch_unbilled_tolls","event_id"),("tollmatch_quality_logs","record_id"),("tollmatch_tollguru_responses","trip_id"),("tollmatch_gps_gaps","gap_id")):
            items.append((name,key,rows.get(name,[])))
        self.save_stage_collections(run_id,items,clear,rows["run"],progress=progress)
    def close(self): self.client.close()

    @staticmethod
    def _match_field_name(keys,aliases):
        by_norm={str(k).strip().lower().replace(" ","_").replace("-","_"):k for k in keys}
        for alias in aliases:
            if alias in by_norm:
                return by_norm[alias]
        compact={k.replace("_",""):v for k,v in by_norm.items()}
        for alias in aliases:
            token=alias.replace("_","")
            if token in compact:
                return compact[token]
        return None

    @staticmethod
    def discover_gps_schema(client,source_db,gps_collection="gps_points"):
        """Inspect a small sample of GPS docs to detect actual field names without a full scan."""
        db=client[source_db]
        names=set(db.list_collection_names())
        if gps_collection not in names:
            raise ValueError(f"GPS collection {source_db}.{gps_collection} does not exist; available collections: {', '.join(sorted(names))}")
        sample_keys=[]
        seen_keys=set()
        for doc in db[gps_collection].find({}).limit(20):
            if isinstance(doc,dict):
                for key in doc:
                    if key!="_id" and key not in seen_keys:
                        seen_keys.add(key); sample_keys.append(key)
        field_map={canonical:Store._match_field_name(sample_keys,aliases) for canonical,aliases in _GPS_FIELD_ALIASES.items()}
        for key in MOTION_FIELDS:
            match = Store._match_field_name(sample_keys, (key,))
            if match:
                field_map[key] = match
        name_field=Store._match_field_name(sample_keys,_UNIT_NAME_ALIASES)
        if name_field:
            field_map["name"]=name_field
        missing=[k for k in _GPS_FIELD_ALIASES if not field_map.get(k)]
        if missing:
            raise ValueError(f"GPS collection {source_db}.{gps_collection} sample missing required fields {sorted(missing)}; found {sample_keys}")
        estimated=db[gps_collection].estimated_document_count()
        return field_map,estimated,names

    @staticmethod
    def detect_units_from_mongo(client,source_db,gps_collection="gps_points"):
        """Aggregate unit summaries directly inside MongoDB so millions of GPS points stay out of RAM."""
        field_map,estimated,names=Store.discover_gps_schema(client,source_db,gps_collection)
        db=client[source_db]
        unit_field=field_map["unit"]
        ts_field=field_map["gps_timestamp"]
        group_stage={
            "_id":f"${unit_field}",
            "gps_point_count":{"$sum":1},
            "first_gps_timestamp":{"$min":f"${ts_field}"},
            "last_gps_timestamp":{"$max":f"${ts_field}"},
        }
        if field_map.get("name"):
            group_stage["gps_name"]={"$first":f"${field_map['name']}"}
        pipeline=[
            {"$match":{unit_field:{"$exists":True,"$ne":None}}},
            {"$group":group_stage},
        ]
        merged={}
        for row in db[gps_collection].aggregate(pipeline,allowDiskUse=True):
            raw_id=row["_id"]
            unit_id=identifier(raw_id)
            if not unit_id:
                continue
            entry=merged.get(unit_id)
            if entry is None:
                merged[unit_id]={
                    "unit_id":unit_id,
                    "raw_ids":[raw_id],
                    "gps_point_count":int(row.get("gps_point_count",0)),
                    "first_gps_timestamp":row.get("first_gps_timestamp"),
                    "last_gps_timestamp":row.get("last_gps_timestamp"),
                    "gps_name":row.get("gps_name"),
                }
            else:
                if raw_id not in entry["raw_ids"]:
                    entry["raw_ids"].append(raw_id)
                entry["gps_point_count"]+=int(row.get("gps_point_count",0))
                first_ts=row.get("first_gps_timestamp")
                last_ts=row.get("last_gps_timestamp")
                if first_ts is not None and (entry["first_gps_timestamp"] is None or str(first_ts)<str(entry["first_gps_timestamp"])):
                    entry["first_gps_timestamp"]=first_ts
                if last_ts is not None and (entry["last_gps_timestamp"] is None or str(last_ts)>str(entry["last_gps_timestamp"])):
                    entry["last_gps_timestamp"]=last_ts
                if not entry.get("gps_name") and row.get("gps_name"):
                    entry["gps_name"]=row.get("gps_name")
        vehicles=list(db.vehicles.find({}).sort("_id",1)) if "vehicles" in names else []
        summaries=[merged[k] for k in sorted(merged)]
        return summaries,field_map,vehicles,estimated

    @staticmethod
    def has_unit_index(client,source_db,gps_collection,unit_field):
        """Return True if an index exists whose leading key matches unit_field."""
        try:
            for info in client[source_db][gps_collection].index_information().values():
                keys=info.get("key") or []
                if keys and keys[0][0]==unit_field:
                    return True
        except Exception:
            pass
        return False

    @staticmethod
    def iter_unit_gps_batches(client,source_db,gps_collection,raw_unit_ids,field_map,batch_size=5000):
        """Stream only one vehicle's GPS documents from MongoDB in cursor batches."""
        unit_field=field_map["unit"]
        query={unit_field:raw_unit_ids[0]} if len(raw_unit_ids)==1 else {unit_field:{"$in":list(raw_unit_ids)}}
        projection={"_id":1,unit_field:1,field_map["latitude"]:1,field_map["longitude"]:1,field_map["gps_timestamp"]:1}
        projection.update({field_map[key]: 1 for key in MOTION_FIELDS if key in field_map})
        cursor=client[source_db][gps_collection].find(query,projection).batch_size(max(1,int(batch_size)))
        batch=[]
        try:
            for doc in cursor:
                batch.append(doc)
                if len(batch)>=batch_size:
                    yield batch
                    batch=[]
            if batch:
                yield batch
        finally:
            cursor.close()

    @staticmethod
    def discover_invoice_collection(client,source_db,invoice_collection=None,invoice_db=None,target_db=None,gps_collection="gps_points"):
        """Discover invoice collection metadata and estimated count without loading all invoice rows."""
        selected_invoice_db=invoice_db or source_db
        if not invoice_collection:
            observed={}
            def collection_fields(database,name):
                fields=set()
                for sample in client[database][name].find({},{"_id":0}).limit(10):
                    if isinstance(sample,dict): fields.update(str(k).lower().replace(" ","_").replace("-","_") for k in sample)
                observed[f"{database}.{name}"]=sorted(fields)
                return fields
            def invoice_shaped(database,name):
                fields=collection_fields(database,name)
                compact={field.replace("_","") for field in fields}
                return (bool(compact & {"transactionid", "transid", "txnid"}) and
                        bool(compact & {"amount", "billedamount", "tollspaid"}) and
                        bool(compact & {"tagno", "tagnumber", "tag", "tag/plateid"}))
            databases=[invoice_db] if invoice_db else [source_db]
            if not invoice_db:
                if target_db and target_db not in databases: databases.append(target_db)
                try: databases.extend(name for name in client.list_database_names() if name not in databases and name not in ("admin","config","local"))
                except Exception: pass
            matches=[]
            for database_name in databases:
                database=client[database_name]
                for name in database.list_collection_names():
                    if name.startswith("tollmatch_") and name not in ("tollmatch_ivoices_raw","tollmatch_invoices_raw"): continue
                    if invoice_shaped(database_name,name): matches.append((database_name,name))
            preferred_names=("tollmatch_ivoices_raw","tollmatch_invoices_raw","invoices","invoice_transactions","toll_invoices","toll_invoice_transactions")
            preferred=[item for name in preferred_names for item in matches if item[1]==name]
            if preferred: matches=preferred
            if len(matches)==1: selected_invoice_db,invoice_collection=matches[0]
            elif len(matches)>1:
                choices=", ".join(f"{database}.{name}" for database,name in matches)
                raise ValueError(f"Multiple invoice-like MongoDB collections found: {choices}. Specify --invoice-db and --invoice-collection.")
            else:
                schema=json.dumps(observed,sort_keys=True)
                raise ValueError(f"No invoice collection with transaction ID, amount, and tag fields was found. GPS exists at {source_db}.{gps_collection}. Inspected collection field names (no values): {schema}. The current TollTally app import endpoint accepts GPS and vehicle files, not invoice files. If one collection contains invoice data under different field names, specify --invoice-db and --invoice-collection and share its field names so the importer can map them; otherwise import the invoice rows into MongoDB first.")
        invoice_database=client[selected_invoice_db]
        if invoice_collection not in invoice_database.list_collection_names():
            raise ValueError(f"Invoice collection {selected_invoice_db}.{invoice_collection} does not exist")
        coll=invoice_database[invoice_collection]
        estimated=coll.estimated_document_count()
        headers=[]
        seen=set()
        for sample in coll.find({},{"_id":0}).limit(10):
            if isinstance(sample,dict):
                for key in sample:
                    if key not in seen:
                        seen.add(key); headers.append(key)
        return selected_invoice_db,invoice_collection,estimated,headers

    @staticmethod
    def invoice_vehicle_classes(client,invoice_db,invoice_collection,headers):
        """Fetch only distinct unit -> toll_class fallback mappings via MongoDB aggregation."""
        unit_field=Store._match_field_name(headers,_INVOICE_UNIT_ALIASES)
        class_field=Store._match_field_name(headers,_INVOICE_CLASS_ALIASES)
        if not unit_field or not class_field:
            return {}
        pipeline=[
            {"$match":{unit_field:{"$exists":True,"$ne":None},class_field:{"$exists":True,"$ne":None}}},
            {"$group":{"_id":f"${unit_field}","toll_class":{"$first":f"${class_field}"}}},
        ]
        result={}
        for row in client[invoice_db][invoice_collection].aggregate(pipeline,allowDiskUse=True):
            unit=str(row["_id"]).strip()
            vclass=str(row.get("toll_class") or "").strip()
            if unit and vclass and unit not in result:
                result[unit]=vclass
        return result

    @staticmethod
    def iter_invoice_batches(client,invoice_db,invoice_collection,batch_size=2000,query=None):
        """Stream invoice documents from MongoDB in cursor batches sorted by indexed _id."""
        cursor=client[invoice_db][invoice_collection].find(query or {}).sort("_id",1).batch_size(max(1,int(batch_size)))
        batch=[]
        try:
            for doc in cursor:
                batch.append(doc)
                if len(batch)>=batch_size:
                    yield batch
                    batch=[]
            if batch:
                yield batch
        finally:
            cursor.close()

    @staticmethod
    def compute_mongo_run_id(client,source_db,gps_collection,invoice_db=None,invoice_collection=None,start=None,end=None,
                             gps_timezone=None):
        """Compute a stable run ID from collection counts and boundary _ids without reading all docs."""
        digest=hashlib.sha256()
        def add_coll(db_name,coll_name):
            if not db_name or not coll_name:
                digest.update(b"none\0"); return
            coll=client[db_name][coll_name]
            count=coll.estimated_document_count()
            first=coll.find_one({},{"_id":1},sort=[("_id",1)])
            last=coll.find_one({},{"_id":1},sort=[("_id",-1)])
            digest.update(f"{db_name}.{coll_name}:{count}:{first.get('_id') if first else None}:{last.get('_id') if last else None}\0".encode())
        add_coll(source_db,gps_collection)
        add_coll(invoice_db,invoice_collection)
        digest.update(f"{start.isoformat() if start else ''}|{end.isoformat() if end else ''}".encode())
        if gps_timezone:
            digest.update(f"|gps_timezone:{gps_timezone}".encode())
        return "tm_"+digest.hexdigest()[:24]

    @staticmethod
    def read_gps_inputs(uri,source_db,gps_collection="gps_points"):
        """Read imported GPS and vehicle collections without modifying the TollTally database."""
        client=MongoClient(uri,serverSelectionTimeoutMS=7000)
        try:
            db=client[source_db]
            names=set(db.list_collection_names())
            if gps_collection not in names:
                raise ValueError(f"GPS collection {source_db}.{gps_collection} does not exist; available collections: {', '.join(sorted(names))}")
            gps=list(db[gps_collection].find({}).sort("_id",1))
            vehicles=list(db.vehicles.find({}).sort("_id",1)) if "vehicles" in names else []
            return gps,vehicles
        finally: client.close()

    @staticmethod
    def read_invoice_inputs(uri,source_db,invoice_collection=None,invoice_db=None,target_db=None,gps_collection="gps_points"):
        """Discover and read imported invoice records without modifying source collections."""
        client=MongoClient(uri,serverSelectionTimeoutMS=7000)
        try:
            selected_invoice_db,invoice_collection,_count,_headers=Store.discover_invoice_collection(
                client,source_db,invoice_collection,invoice_db,target_db,gps_collection
            )
            invoices=list(client[selected_invoice_db][invoice_collection].find({}).sort("_id",1))
            return invoices,selected_invoice_db,invoice_collection
        finally: client.close()

    @staticmethod
    def read_uploaded_inputs(uri,source_db,gps_collection="gps_points",invoice_collection=None,invoice_db=None,target_db=None):
        """Read imported source collections without modifying the TollTally database."""
        gps,vehicles=Store.read_gps_inputs(uri,source_db,gps_collection)
        invoices,selected_invoice_db,invoice_collection=Store.read_invoice_inputs(uri,source_db,invoice_collection,invoice_db,target_db,gps_collection)
        return gps,invoices,vehicles,selected_invoice_db,invoice_collection

    def reconciliation_for_run(self,run_id):
        rows=list(self.db.tollmatch_reconciliation.find({"run_id":run_id},{"_id":0}).sort("source_index",1))
        for row in rows:
            for field in ("billed_amount","calculated_amount","delta"):
                if hasattr(row.get(field),"to_decimal"): row[field]=row[field].to_decimal()
        return rows

    def quality_for_run(self,run_id):
        return list(self.db.tollmatch_quality_logs.find({"run_id":run_id},{"_id":0}).sort("record_id",1))
