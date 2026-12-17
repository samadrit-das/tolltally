"""Run the real Axum + MongoDB + Python pipeline with a loopback TollGuru stub."""
import argparse
import contextlib
import csv
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
from queue import Empty, Queue
from shutil import copyfile
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen
from uuid import uuid4

import pyarrow as pa
import pyarrow.parquet as pq


ROOT = Path(__file__).resolve().parents[1]
DAY = "2026-12-02"
FIRST = "00012345678901234567890"
SECOND = "900727225836562"


class LocalServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        if not isinstance(sys.exception(), (ConnectionResetError, BrokenPipeError)):
            super().handle_error(request, client_address)


class MockTollGuru(BaseHTTPRequestHandler):
    mode = "initial"
    requests = 0

    def log_message(self, *_args):
        pass

    def do_POST(self):
        cls = type(self)
        cls.requests += 1
        query = parse_qs(urlparse(self.path).query)
        label = query.get("vehicleName", [""])[0]
        rows = list(csv.DictReader(io.StringIO(self.rfile.read(int(self.headers["Content-Length"])).decode())))
        if (
            self.headers["x-api-key"] != "test-only"
            or self.headers["Content-Type"] != "text/csv"
            or query.get("mapProvider") != ["osrm"]
            or json.loads(query["vehicle"][0]) != {"type": "5AxlesTruck"}
            or len(rows) < 2
            or list(rows[0]) != ["latitude", "longitude", "timestamp"]
        ):
            self.respond(400, {"status": "ERROR"})
            return
        if (cls.mode == "initial" and cls.requests == 1) or (
            cls.mode == "day3_failure" and "_day2_" in label
        ):
            self.respond(500, {"status": "ERROR", "code": "ROUTING_ERROR"})
            return
        if cls.mode == "invalid":
            self.respond(400, {"status": "ERROR"})
            return
        if cls.mode == "malformed":
            self.respond(200, b"not JSON")
            return
        if cls.mode == "rate_limit":
            self.respond(429, {"status": "ERROR"}, {"Retry-After": "120"})
            return
        currency = "EUR" if cls.mode == "euro" else "USD"
        timestamp = rows[1]["timestamp"]
        barrier = {"id": 12, "type": "barrier", "name": "Barrier", "road": "Road",
                   "lat": 41.67, "lng": -87.75, "arrival": {"time": timestamp}, "tagCost": 2.25}
        ticket = {"type": "ticketSystem2", "cashCost": 3.0,
                  "start": {"name": "Entry", "road": "Turnpike", "arrival": {"time": rows[0]["timestamp"]}},
                  "end": {"name": "Exit", "road": "Turnpike", "arrival": {"time": rows[-1]["timestamp"]}}}
        events = [] if cls.mode == "zero" else [barrier, ticket, ticket]
        self.respond(200, {"status": "OK", "summary": {"currency": currency},
                           "route": {"hasTolls": bool(events), "tolls": events, "polyline": "example",
                                     "costs": {"tag": 8.25 if events else 0}}})

    def respond(self, status, payload, headers=None):
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)


def check_lambda(binary, env, log, expected_status):
    responses = Queue()
    paths = iter(["/api/processing/status", "/api/trips/missing", "/api/processing/jobs/events"])

    class RuntimeApi(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            path = next(paths, None)
            if path is None:
                self.send_error(410)
                return
            event = {
                "version": "2.0", "routeKey": "$default", "rawPath": path, "rawQueryString": "",
                "headers": {"host": "tolltally.local"},
                "requestContext": {"accountId": "local", "apiId": "local", "domainName": "tolltally.local",
                                   "domainPrefix": "local", "stage": "$default", "requestId": "test",
                                   "routeKey": "$default", "time": "", "timeEpoch": 0,
                                   "http": {"method": "GET", "path": path, "protocol": "HTTP/1.1",
                                            "sourceIp": "127.0.0.1", "userAgent": "smoke-test"}},
                "isBase64Encoded": False,
            }
            data = json.dumps(event).encode()
            self.send_response(200)
            self.send_header("Lambda-Runtime-Aws-Request-Id", uuid4().hex)
            self.send_header("Lambda-Runtime-Deadline-Ms", str(int(time.time() * 1000) + 30_000))
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            responses.put((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.send_response(202)
            self.end_headers()

    with LocalServer(("127.0.0.1", 0), RuntimeApi) as runtime:
        threading.Thread(target=runtime.serve_forever, daemon=True).start()
        lambda_env = {
            **env, "AWS_LAMBDA_RUNTIME_API": f"127.0.0.1:{runtime.server_port}",
            "AWS_LAMBDA_FUNCTION_NAME": "tolltally-lambda", "AWS_LAMBDA_FUNCTION_MEMORY_SIZE": "256",
            "AWS_LAMBDA_FUNCTION_VERSION": "$LATEST",
        }
        process = subprocess.Popen([str(binary.resolve())], cwd=ROOT, env=lambda_env, stdout=log, stderr=log)
        try:
            try:
                path, first = responses.get(timeout=25)
                assert path.endswith("/response") and first["statusCode"] == 200, first
                assert json.loads(first["body"]) == expected_status, first
                path, second = responses.get(timeout=10)
                assert path.endswith("/response") and second["statusCode"] == 404, second
                assert json.loads(second["body"])["error"]["code"] == "NOT_FOUND", second
                path, third = responses.get(timeout=10)
                assert path.endswith("/response") and third["statusCode"] == 503, third
            except Empty:
                raise RuntimeError("Lambda Runtime API did not receive a response") from None
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)
            runtime.shutdown()
    print("PASS Lambda HTTP v2 request and JSON error through the local Runtime API")


def read_job_event(stream):
    event = None
    for line in stream:
        if line.startswith(b"event:"):
            event = line.partition(b":")[2].strip()
        if line.startswith(b"data:"):
            assert event == b"jobs", event
            return json.loads(line.partition(b":")[2])
    raise AssertionError("Job stream closed before it sent a snapshot")


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def fixtures(directory):
    vehicles = directory / "vehicles.csv"
    vehicles.write_text(
        f"vehicle_id,vehicle_type,axle_count\n{FIRST},5AxlesTruck,5\n{FIRST},5AxlesTruck,5\n"
        f"{SECOND},5AxlesTruck,5\n,garbage,0\nconflict,truck,2\nconflict,truck,3\n",
        encoding="utf-8",
    )
    start = datetime(2026, 12, 2, 10, tzinfo=timezone.utc)
    rows = [
        {"vehicle_id": vehicle, "latitude": 41.668 + i * 0.0015,
         "longitude": -87.75, "timestamp": start + timedelta(minutes=i)}
        for i in range(14) for vehicle in (FIRST, SECOND)
    ]
    gps = directory / "gps.parquet"
    pq.write_table(pa.Table.from_pylist([
        *rows, rows[0], {**rows[0], "latitude": 140.0},
        {**rows[0], "latitude": 0.0}, {**rows[1], "longitude": 0.0},
    ]), gps)
    revised = directory / "revised.parquet"
    pq.write_table(pa.Table.from_pylist([
        {**rows[0], "timestamp": start + timedelta(minutes=14), "latitude": 41.668 + 14 * 0.0015}
    ]), revised)
    earlier = directory / "earlier.parquet"
    pq.write_table(pa.Table.from_pylist([
        {**rows[0], "timestamp": start - timedelta(minutes=1), "latitude": 41.668 - 0.0015}
    ]), earlier)
    return vehicles, gps, revised, earlier


def mongo(container, name, expression):
    script = f"const testDb = db.getSiblingDB({json.dumps(name)}); {expression}"
    result = subprocess.run(["docker", "exec", container, "mongosh", "--quiet", "--eval", script],
                            capture_output=True, text=True, check=True)
    return result.stdout.strip()


def exercise(base, files, database, container, debug, migrate, sample_dir=None, check_worker=False):
    def request(path, payload=None, status=200, headers=None, method=None):
        headers = dict(headers or {})
        if isinstance(payload, dict):
            payload = json.dumps(payload).encode()
            headers["Content-Type"] = "application/json"
        req = Request(base + path, data=payload, headers=headers, method=method)
        try:
            response = urlopen(req, timeout=120)
        except HTTPError as error:
            response = error
        with response:
            body = response.read()
            assert response.status == status, (path, response.status, body[:1000])
            if status >= 400:
                assert json.loads(body)["error"]["code"], (path, body)
            return (json.loads(body) if response.headers.get_content_type() == "application/json" else body,
                    response.headers)

    def post(path, body, status=200):
        return request(path, body, status)[0]

    def get(path):
        return request(path)[0]

    def upload(kind, name, content, status=200):
        boundary = "tolltally-test"
        payload = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
                   'Content-Type: application/octet-stream\r\n\r\n').encode() + content + f"\r\n--{boundary}--\r\n".encode()
        return request(f"/api/import/upload/{kind}", payload, status,
                       {"Content-Type": f"multipart/form-data; boundary={boundary}"})[0]

    vehicles, gps, revised, earlier = files
    report = post("/api/import/vehicles", {"file_path": str(vehicles), "batch_size": 1})
    assert (report["total_records"], report["inserted"], report["rejected"], report["duplicates"]) == (6, 2, 3, 1), report
    assert upload("vehicles", vehicles.name, vehicles.read_bytes())["inserted"] == 0
    upload("vehicles", "../test.csv", vehicles.read_bytes(), 400)
    upload("gps", "text.parquet", b"plain text", 422)
    post("/api/import/vehicles", {"file_path": sys.executable}, 400)
    report = upload("gps", gps.name, gps.read_bytes())
    assert (report["total_records"], report["inserted"], report["rejected"], report["duplicates"]) == (32, 28, 3, 1), report
    assert report["trips_saved"] == 2, report
    import_csv, _ = request(f"/api/imports/{report['report_id']}/report")
    assert b"trip detection" in import_csv and b"ignored" in import_csv, import_csv
    assert import_csv.count(b"Latitude or longitude is zero") == 2, import_csv
    assert mongo(container, database, 'print(testDb.gps_points.countDocuments({$or:[{latitude:0},{longitude:0}]}));') == "0"
    indexes = mongo(container, database, """
        print(JSON.stringify({
          trip: testDb.trips.getIndexes().some(x => x.unique && x.key.trip_id === 1),
          toll: testDb.tolls.getIndexes().some(x => x.unique && x.key.toll_id === 1),
          gps: testDb.gps_points.getIndexes().some(x => x.key.date === 1)
        }));
    """)
    assert all(json.loads(indexes).values()), indexes
    mongo(container, database, f"""
        testDb.gps_points.updateOne(
            {{vehicle_id: "{FIRST}", timestamp: "2026-12-02T10:00:00.000000000Z"}},
            {{$set: {{timestamp: ISODate("2026-12-02T10:00:00Z")}}, $unset: {{date: "", timestamp_utc: "", timestamp_exact: ""}}}});
        testDb.gps_points.updateOne(
            {{vehicle_id: "{FIRST}", timestamp: "2026-12-02T10:01:00.000000000Z"}},
            {{$set: {{timestamp: "{'2026-12-02T05:01:00-05:00' if migrate else '2026-12-02T10:01:00.000000000Z'}"}},
              $unset: {{date: "", timestamp_utc: "", timestamp_exact: ""}}}});
    """)
    if migrate:
        migrate()
        assert mongo(container, database, "print(testDb.gps_points.countDocuments({timestamp_utc: {$type: 'date'}}));") == "28"
    parallel_import = post("/api/import/gps", {"file_path": str(gps), "batch_size": 1})
    assert (parallel_import["inserted"], parallel_import["already_present"], parallel_import["batches"]) == (0, 28, 28), parallel_import
    print("PASS vehicle and Parquet ingestion, path and content validation, duplicates, and MongoDB indexes")

    selection = {"vehicles": FIRST, "date": DAY}
    result = post("/api/trips/detect", selection)
    assert result["vehicles"][0]["inserted"] == 0, result
    trip_id = result["vehicles"][0]["trip_ids"][0]
    result = post("/api/trips/detect", selection)
    assert result["vehicles"][0]["inserted"] == result["vehicles"][0]["updated"] == 0, result
    trip = get(f"/api/trips/{trip_id}")
    assert trip["start_time"] == f"{DAY}T10:00:00.000Z" and trip["duration_seconds"] == 780, trip
    assert trip["gps_point_count"] == 14 and trip["toll_cost"] is None
    result = post("/api/tolls/process", selection)
    assert result["api_calls"] == 2 and result["results"][0]["toll_count"] == 3, result
    result = post("/api/tolls/process", selection)
    assert result["api_calls"] == 0 and result["results"][0]["cached"], result
    assert post("/api/trips/detect", selection)["vehicles"][0]["updated"] == 0
    trip = get(f"/api/trips/{trip_id}")
    assert trip["status"] == "completed" and trip["toll_cost"] == 8.25
    assert trip["route"]["polyline"] == "example" and len(trip["route_geometry"]["coordinates"]) == 14
    assert trip["tolls"][1]["entry_name"] == "Entry" and trip["tolls"][1]["exit_name"] == "Exit"
    assert trip["tolls"][1]["toll_id"] != trip["tolls"][2]["toll_id"]
    old_toll_id = trip["tolls"][0]["toll_id"]
    assert get(f"/api/tolls/{old_toll_id}")["charge"] == 2.25
    assert mongo(container, database, f'print(testDb.api_responses.countDocuments({{trip_id: "{trip_id}"}}));') == "1"
    legacy = post("/api/tollguru/calculate", {**selection, "max_calls": 1})
    assert legacy["api_calls"] == 1 and legacy["results"][0]["status"] == "completed", legacy
    legacy = post("/api/tollguru/calculate", {**selection, "max_calls": 1})
    assert legacy["api_calls"] == 0 and legacy["results"][0]["status"] == "cached", legacy
    if check_worker:
        stream_url = f"{base}/api/processing/jobs/events"
        stream_request = Request(stream_url, headers={"Origin": "http://localhost:3000"})
        with urlopen(stream_request, timeout=12) as stream:
            assert stream.headers.get_content_type() == "text/event-stream"
            assert stream.headers["Access-Control-Allow-Origin"] == "http://localhost:3000"
            assert read_job_event(stream) == []
            job_id = post("/api/processing/jobs", {"vehicles": FIRST}, 202)["id"]
            for _ in range(10):
                job = next(row for row in read_job_event(stream) if row["id"] == job_id)
                if job["status"] not in ("queued", "running"):
                    break
            assert (job["status"], job["processed"], job["failed"]) == ("completed", 1, 0), job
        with urlopen(stream_request, timeout=12) as stream:
            assert read_job_event(stream) == get("/api/processing/jobs") == [job]
        job_csv = get(f"/api/processing/jobs/{job_id}/report")
        assert trip_id.encode() in job_csv and b"true" in job_csv, job_csv
        print("PASS live worker SSE, terminal counts, reconnect snapshot and report")
    print("PASS mixed timestamps, deterministic trip persistence, HTTP 500 retry, ticket events, and cache reuse")

    assert get(f"/vehicles/{FIRST}")["latest_gps_timestamp"] == f"{DAY}T10:13:00.000Z"
    assert len(get("/vehicles")) == 2
    assert get(f"/vehicles/{FIRST}/trips?limit=1&sort=asc")["total"] == 1
    assert get(f"/trips?vehicle={FIRST}&from={DAY}&to={DAY}&status=completed")["items"][0]["trip_id"] == trip_id
    assert get("/tolls?limit=2")["total"] == 3
    assert len(get("/tolls?limit=2&page=2")["items"]) == 1
    assert get(f"/summary?from={DAY}&to={DAY}")["total_toll_cost"] == 8.25
    assert get("/api/import/reports")["total"] == 4
    request("/trips?limit=0", status=400)
    request("/trips/no-such-id", status=404)
    _, cors = request("/api/import/upload/vehicles", method="OPTIONS", headers={
        "Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST",
    })
    assert cors.get("Access-Control-Allow-Origin") == "http://localhost:3000"
    for export in ("trips", "tolls", "daily-summary"):
        output, _ = request(f"/api/exports/{export}")
        assert len(output.splitlines()) > 1 and output == request(f"/api/exports/{export}")[0]
    print("PASS dashboard APIs, pagination and filters, import reports, CORS, deterministic CSV exports")

    mongo(container, database, f"""
        testDb.gps_points.insertMany([
            {{vehicle_id:"{FIRST}",date:"2026-12-03",timestamp:"2026-12-03T10:00:00.000000001Z",latitude:41.65,longitude:-87.75}},
            {{vehicle_id:"{FIRST}",date:"2026-12-03",timestamp:"2026-12-03T10:00:00.000000002Z",latitude:41.66,longitude:-87.75}}
        ]);
    """)
    request(f"/api/day3/analyze?vehicle={FIRST}&date=2026-12-03", status=422)
    analysis = get(f"/api/day3/analyze?vehicle={FIRST}")
    assert analysis["day2_source"] == "stored_trips" and analysis["date"] == DAY, analysis
    assert all(mode["summary"]["status"] == "complete" for mode in analysis["modes"].values())
    assert analysis["daily_comparison"]["day2_minus_whole_day"]["toll_cost_difference"] == 0
    assert get(f"/api/day3/analyze?vehicle={FIRST}&date={DAY}")["cached"]
    MockTollGuru.mode = "day3_failure"
    analysis = get(f"/api/day3/analyze?vehicle={FIRST}&date={DAY}&retry=true")
    assert analysis["modes"]["day2"]["summary"]["status"] == "incomplete"
    assert analysis["modes"]["day2"]["summary"]["toll_cost"] is None
    assert analysis["modes"]["thirty_min"]["summary"]["status"] == "complete"
    assert list(debug.glob("*_day2_*.csv"))
    assert get(f"/trips/{trip_id}")["toll_cost"] == 8.25
    assert mongo(container, database, "print(testDb.day3_analyses.countDocuments());") == "1"
    print("PASS independent A/B/C runs, cached results, failed segment export, and untouched canonical totals")

    second = {"vehicles": SECOND, "date": DAY}
    assert post("/api/trips/detect", second)["total_trips_saved"] == 1
    for failure_mode, code in (
        ("invalid", "UPSTREAM_INPUT_ERROR"), ("malformed", "INVALID_UPSTREAM_RESPONSE"), ("rate_limit", "RATE_LIMIT")
    ):
        MockTollGuru.mode = failure_mode
        result = post("/api/tolls/process", second)
        assert result["api_calls"] == 1 and result["results"][0]["error"]["code"] == code, result
        assert get(f"/trips?vehicle={SECOND}")["items"][0]["toll_cost"] is None
    progress = get("/api/processing/status")
    assert progress["failed_trips"] == 1 and progress["completed_trips"] == 1
    MockTollGuru.mode = "euro"
    mongo(container, database, "testDb.runCommand({collMod:'tolls', validator:{test_missing_field:{$exists:true}}});")
    result = post("/api/tolls/process", second)
    assert result["results"][0]["error"]["code"] == "DATABASE_ERROR"
    assert result["results"][0]["failure_persisted"]
    mongo(container, database, "testDb.runCommand({collMod:'tolls', validator:{}});")
    result = post("/api/tolls/process", second)
    assert result["api_calls"] == 0 and result["results"][0]["status"] == "completed"
    summary = get("/api/summary")
    assert summary["total_toll_cost"] is None and summary["currency"] is None
    assert {row["currency"] for row in summary["totals_by_currency"]} == {"USD", "EUR"}
    print("PASS HTTP 400, malformed JSON, 429 Retry-After, database write recovery, and currency isolation")

    assert post("/api/import/gps", {"file_path": str(revised)})["trips_saved"] == 1
    request(f"/tolls/{old_toll_id}", status=404)
    assert mongo(container, database, f'print(testDb.tolls.countDocuments({{trip_id: "{trip_id}"}}));') == "3"
    MockTollGuru.mode = "zero"
    assert post("/api/tolls/process", selection)["results"][0]["toll_count"] == 0
    assert get(f"/trips/{trip_id}")["toll_cost"] == 0.0
    assert post("/api/import/gps", {"file_path": str(earlier)})["trips_saved"] == 1
    request(f"/trips/{trip_id}", status=404)
    assert get(f"/trips?vehicle={FIRST}")["total"] == 1
    print("PASS changed GPS, charge reconciliation, genuine zero cost, and superseded trip removal")

    if sample_dir:
        vehicle = "921744111967402"
        for kind, filename in [("vehicles", "vehicles.csv"), ("gps", "gps_2026-12.parquet")]:
            sample = files[0].parent / f"sample_{filename}"
            copyfile(sample_dir / filename, sample)
            report = post(f"/api/import/{kind}", {"file_path": str(sample), "vehicle_id": vehicle})
            assert report["inserted"] > 0, report
            print(f"PASS repository {kind} sample ({report['inserted']} inserted)")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--lambda-binary", type=Path)
    parser.add_argument("--init-binary", type=Path)
    parser.add_argument("--sample-dir", type=Path)
    parser.add_argument("--mongo-container", default="tolltally-mongodb")
    parser.add_argument("--mongo-uri", default="mongodb://127.0.0.1:27017")
    args = parser.parse_args()
    database = f"tolltally_smoke_{uuid4().hex}"
    port = free_port()
    with tempfile.TemporaryDirectory() as temporary, LocalServer(("127.0.0.1", 0), MockTollGuru) as mock:
        temp = Path(temporary)
        files = fixtures(temp)
        debug = temp / "failed_segments"
        threading.Thread(target=mock.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{port}"
        env = {**os.environ, "MONGO_URI": args.mongo_uri, "MONGO_DB": database, "HOST": "127.0.0.1",
               "PORT": str(port), "PYTHON_BIN": sys.executable, "PYTHON_COMMAND": sys.executable,
               "IMPORT_DIR": str(temp), "UPLOAD_DIR": str(temp / "uploads"), "DAY3_RESULTS_DIR": "",
               "DAY3_DEBUG_SEGMENTS_DIR": str(debug), "TOLLGURU_API_KEY": "test-only",
               "TOLLGURU_API_URL": f"http://127.0.0.1:{mock.server_port}/track", "DAY3_MAX_CALLS": "15",
               "PYTHONDONTWRITEBYTECODE": "1", "TOLLTALLY_LOG_FILE": str(temp / "tolltally.log")}
        try:
            mongo(args.mongo_container, database, "testDb.trips.createIndex({trip_id:1}, {unique:true});")
            with (temp / "backend.log").open("w", encoding="utf-8") as log:
                server = subprocess.Popen([str(args.binary.resolve())], cwd=ROOT, env=env, stdout=log, stderr=log)
                try:
                    for _ in range(120):
                        with contextlib.suppress(URLError, TimeoutError):
                            with urlopen(f"{base}/api/processing/status", timeout=1):
                                break
                        assert server.poll() is None, (temp / "backend.log").read_text()
                        time.sleep(0.25)
                    else:
                        raise RuntimeError("Backend failed to start")
                    def migrate():
                        result = subprocess.run(
                            [str(args.init_binary.resolve()), "--backfill-gps"], cwd=ROOT, env=env,
                            capture_output=True, text=True, check=True,
                        )
                        assert "GPS dates backfilled: 2." in result.stdout, result.stdout
                        print("PASS legacy GPS timestamp backfill")

                    exercise(base, files, database, args.mongo_container, debug,
                             migrate if args.init_binary else None, args.sample_dir, check_worker=True)
                    events = [json.loads(line) for line in (temp / "tolltally.log").read_text().splitlines()]
                    event = next(row["details"] for row in events if row["event"] == "tollguru_failure"
                                 and row["details"]["summary"]["code"] == "INVALID_UPSTREAM_RESPONSE")
                    assert event["request"]["body"] and event["response"]["body"], event
                    assert "test-only" not in json.dumps(event)
                    print("PASS TollGuru failure request and response logging")
                    if args.lambda_binary:
                        with urlopen(f"{base}/api/processing/status", timeout=5) as response:
                            expected_status = json.load(response)
                        check_lambda(args.lambda_binary, env, log, expected_status)
                finally:
                    server.terminate()
                    server.wait(timeout=10)
        except Exception:
            print((temp / "backend.log").read_text(), file=sys.stderr)
            raise
        finally:
            mock.shutdown()
            mongo(args.mongo_container, database, "testDb.dropDatabase();")


if __name__ == "__main__":
    main()
