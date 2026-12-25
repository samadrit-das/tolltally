from decimal import Decimal, InvalidOperation
from trip_processing.trip_adapter import engine_module
from reconciliation.status_classifier import apply_gps_evidence

def toll_event_time(event):
    arrival = event.get("arrival")
    return next((event[key] for key in ("timestamp_formatted", "timestamp", "time", "arrivalTime")
                 if event.get(key)), None) or (arrival.get("time") if isinstance(arrival, dict) else None)

def price_trip(trip, run_id, api_url, api_key):
    if not api_url or not api_key: return [], {"status":"unavailable","reason":"TOLLGURU_API_URL/API_KEY not configured"}
    trip_engine = engine_module()
    response = trip.get("_bridge_response")
    if response is None:
        points=[trip_engine.Point(trip["vehicle_id"],p["latitude"],p["longitude"],trip_engine.utc(p["timestamp"])) for p in trip["gps_points"]]
        response=trip_engine.send_tollguru(trip_engine.point_csv(points),trip["tollguru_type"],trip["trip_id"],api_url,api_key)
    body=response.get("response") if isinstance(response,dict) else None
    events=[]
    route=(body or {}).get("route",{}) if isinstance(body,dict) else {}
    for index,event in enumerate(route.get("tolls") or []):
        def pick(*keys): return next((event[k] for k in keys if event.get(k) is not None),None)
        amount=pick("tagCost","tagPriCost","cashCost","licensePlateCost","prepaidCardCost","cost")
        if isinstance(amount,dict): amount=amount.get("value",amount.get("amount"))
        try: amount=Decimal(str(amount)) if amount is not None else None
        except InvalidOperation: amount=None
        entry = event.get("entry") or event.get("start") or {}
        exit = event.get("exit") or event.get("end") or {}
        entry = entry if isinstance(entry, dict) else {}
        exit = exit if isinstance(exit, dict) else {}
        stamp = toll_event_time(event) or toll_event_time(exit) or toll_event_time(entry)
        if stamp:
            try: stamp=trip_engine.utc(stamp)
            except (ValueError,TypeError,OverflowError): stamp=None
        events.append({"run_id":run_id,"event_id":f"{trip['trip_id']}:event:{index}","trip_id":trip["trip_id"],
                       "unit_id":trip["vehicle_id"],"agency":pick("agency"),"plaza_id":pick("id","tollId") or exit.get("id") or entry.get("id"),
                       "plaza_name":pick("name","road") or exit.get("name") or entry.get("name"),"timestamp":stamp,
                       "entry_plaza":pick("entryPlaza") or entry.get("name"),"exit_plaza":pick("exitPlaza") or exit.get("name"),
                       "vehicle_class":trip.get("tollguru_type"),"axle_count":None,
                       "vehicle_type_source":trip.get("vehicle_type_source"),
                       "default_vehicle_class":trip.get("vehicle_type_source")=="default",
                       "pricing_source":"TollGuru","payment_method":"tag" if pick("tagCost","tagPriCost") is not None else "provider_default",
                       "distance_based":any(event.get(k) is not None for k in ("entry","exit","start","end")),
                       "entry_read":bool(event.get("entry") or event.get("start") or event.get("entryPlaza")),
                       "exit_read":bool(event.get("exit") or event.get("end") or event.get("exitPlaza")),
                       "amount":amount,"currency":event.get("currency") or (body.get("summary") or {}).get("currency"),"raw":event,
                       "response_status":response.get("http_status") if isinstance(response,dict) else None})
        apply_gps_evidence(events[-1], trip.get("gps_points", ()))
    status="completed" if response.get("ok") and isinstance(route,dict) and (isinstance(route.get("tolls"),list) or route.get("hasTolls") is False) else "incomplete"
    return events,{"status":status,"http_status":response.get("http_status"),"raw_response":body,"trip_total":route.get("costs") if isinstance(route,dict) else None,"event_count":len(events),"reason":None if status=="completed" else "Provider did not return an explicit toll event list"}

def detect_toll_events(trip_gps_points, toll_zones):
    """Configuration-backed point-radius crossing detector; geometry is never synthesized."""
    found=[]
    for point in trip_gps_points:
        for zone in toll_zones:
            loc=zone.get("location") or {}
            if loc.get("latitude") is None or loc.get("longitude") is None: continue
            from math import radians,sin,cos,asin,sqrt
            lat,lon=point["latitude"],point["longitude"]
            dlat=radians(loc["latitude"]-lat); dlon=radians(loc["longitude"]-lon)
            h=sin(dlat/2)**2+cos(radians(lat))*cos(radians(loc["latitude"]))*sin(dlon/2)**2
            if 12742000*asin(sqrt(h)) <= float(zone.get("radius_m",150)):
                found.append({"plaza_id":zone.get("plaza_id"),"plaza_name":zone.get("plaza_name"),"timestamp":point["timestamp"],
                              "location":{"latitude":lat,"longitude":lon},"evidence":"GPS point inside configured radius","confidence":"radius_match"})
    return found
