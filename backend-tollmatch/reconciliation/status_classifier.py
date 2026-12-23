from decimal import Decimal

STATUSES=("Unassigned","Duplicate","No GPS","Misread","Max Toll","Unmatched","Matched")
MISMATCH_STATUSES=frozenset(("Duplicate","Misread","Max Toll","Unmatched","Unassigned"))
def delta(status,billed,calculated):
    if status in ("Matched","Max Toll","Unmatched"): return billed-calculated if billed is not None and calculated is not None else None
    if status in ("Duplicate","Misread"): return billed
    return None

def classify(invoice,events,gaps,has_gps,window_minutes=30,used=None,pricing_available=True):
    unit=invoice.get("unit"); stamp=invoice.get("toll_timestamp"); billed=invoice.get("amount")
    if not unit: return "Unassigned",None,None,"No valid unit/tag mapping is available for the toll date"
    if not stamp: return "No GPS",None,None,"Missing toll transaction timestamp; posting date was not used"
    close=[]
    for event in events:
        if event.get("unit_id") != unit or not event.get("timestamp"): continue
        try:
            from datetime import datetime
            et=datetime.fromisoformat(str(event["timestamp"]).replace("Z","+00:00"))
            secs=abs((et-stamp).total_seconds())
            if secs <= window_minutes*60: close.append((secs,event))
        except Exception: continue
    matching_plaza=[]
    plaza_text=" ".join(str(invoice.get(k) or "").casefold() for k in ("entry_plaza","exit_plaza"))
    for secs,event in close:
        name=str(event.get("plaza_name") or "").casefold()
        if name and (name in plaza_text or plaza_text in name): matching_plaza.append((secs,event))
    candidates=matching_plaza or close
    if candidates:
        secs,event=min(candidates,key=lambda x:x[0])
        eventid=event.get("event_id")
        if eventid in (used or set()): return "Duplicate",event,None,"A prior invoice line already used this calculated toll event"
        calculated=event.get("amount")
        if calculated is None: return "Unmatched",event,None,"TollGuru event has no individual price; amount is unavailable"
        if event.get("distance_based") and (not event.get("entry_read") or not event.get("exit_read")) and billed is not None and billed != calculated:
            return "Max Toll",event,calculated,"Distance-based toll has an unread entry or exit and the billed amount differs from the calculated route event"
        if billed == calculated: return "Matched",event,calculated,"Unit, time, plaza evidence, and billed amount agree"
        return "Unmatched",event,calculated,"GPS/provider event candidate found, but billed amount differs or plaza detail is incomplete"
    in_gap=any(g["unit_id"]==unit and g["previous_timestamp"] <= stamp <= g["next_timestamp"] for g in gaps)
    if in_gap: return "No GPS",None,None,"Transaction falls inside a GPS gap; possible missed toll evidence"
    if not has_gps: return "No GPS",None,None,"No usable GPS evidence exists for this unit"
    if not pricing_available: return "No GPS",None,None,"Toll calculation is unavailable, so plaza presence cannot be established"
    return "Misread",None,None,"Usable GPS exists, but no calculated toll event supports the billed plaza and time"

def build_reconcile_index(events,trips):
    units_with_trips={t.get("vehicle_id") for t in trips}
    events_by_unit={}
    for event in events:
        events_by_unit.setdefault(event.get("unit_id"),[]).append(event)
    return units_with_trips,events_by_unit

def reconcile(invoices,events,trips,gaps,run_id,window_minutes=30,pricing_by_unit=None,progress=None,used=None,return_unbilled=True,index=None):
    if used is None: used=set()
    out=[]
    units_with_trips,events_by_unit=index if index is not None else build_reconcile_index(events,trips)
    total=len(invoices)
    if progress and total==0: progress(0,0)
    for idx,inv in enumerate(invoices,1):
        unit=inv.get("unit")
        candidates=events_by_unit.get(unit,[])
        status,event,calculated,reason=classify(inv,candidates,gaps,unit in units_with_trips,window_minutes,used,(pricing_by_unit or {}).get(unit,False))
        if event and status in ("Matched","Unmatched","Max Toll"): used.add(event.get("event_id"))
        delta_value=delta(status,inv.get("amount"),calculated)
        out.append({"run_id":run_id,"record_id":inv["record_id"],"source_index":inv["source_index"],"transaction_id":inv["transaction_id"],"unit_id":unit,"tag_no":inv.get("tag_no"),
                    "agency":inv.get("agency"),"toll_timestamp":inv.get("toll_timestamp"),"posting_date":inv.get("posting_date"),
                    "billed_amount":inv.get("amount"),"calculated_amount":calculated,"delta":delta_value,"status":status,
                    "matched_trip_id":event.get("trip_id") if event else None,"matched_toll_event_id":event.get("event_id") if event else None,
                    "matched_plaza":event.get("plaza_name") if event else None,"match_time_difference_seconds":None,
                    "match_reason":reason,"entry_plaza":inv.get("entry_plaza"),"exit_plaza":inv.get("exit_plaza")})
        if progress and (idx==total or idx%25==0):
            progress(idx,total)
    unbilled=[e for e in events if e.get("event_id") not in used] if return_unbilled else []
    return out,unbilled
