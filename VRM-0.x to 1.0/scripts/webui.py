# SPDX-License-Identifier: MIT
"""Local web UI for the VRM 0.x -> 1.0 converter.

    python webui.py [--port 8765]

Serves a single-page UI on http://127.0.0.1:<port>. Uploaded .vrm files are
converted with the local Blender (headless, via vrm0_to_vrm1.py) and validated
against the official vrm-c schemas (via validate_vrm1.py). Uses the Python
standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))

import validate_vrm1  # noqa: E402  (needs SCRIPT_DIR on sys.path)

CONVERTER_SCRIPT = SCRIPT_DIR / "vrm0_to_vrm1.py"
UI_FILE = SCRIPT_DIR / "webui.html"
MODELS_DIR = PROJECT_ROOT / "models"
PORT_DEFAULT = 8765
MAX_UPLOAD_BYTES = 500 * 1024 * 1024

BLENDER_CANDIDATES = (
    r"D:\APP\steam\steamapps\common\Blender\blender.exe",
    r"C:\Program Files\Blender Foundation\Blender\blender.exe",
)


def find_blender() -> Path | None:
    env = os.environ.get("BLENDER_EXE")
    candidates = [Path(env)] if env else []
    candidates.append(Path(BLENDER_CANDIDATES[0]))
    candidates.extend(Path(r"C:\Program Files\Blender Foundation").glob("Blender*/blender.exe"))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


BLENDER_EXE = find_blender()

# ---------------------------------------------------------------------------
# Job queue
# ---------------------------------------------------------------------------

JOBS: dict[str, dict] = {}
JOB_QUEUE: queue.Queue = queue.Queue()
JOBS_LOCK = threading.Lock()
SAFE_NAME = re.compile(r"[^A-Za-z0-9_.\-\u4e00-\u9fff]+")


def new_job(name: str, mode: str, suffix: str) -> dict:
    job = {
        "id": uuid.uuid4().hex[:12],
        "name": name,
        "mode": mode,  # "convert" | "validate"
        "suffix": suffix,
        "status": "queued",  # queued | running | done | error
        "log": [],
        "exit_code": None,
        "error": None,
        "output_name": None,
        "validation": None,
        "submitted": time.time(),
    }
    with JOBS_LOCK:
        JOBS[job["id"]] = job
    return job


def job_log(job: dict, line: str) -> None:
    job["log"].append(line.rstrip("\r\n"))


def worker_loop() -> None:
    while True:
        job = JOB_QUEUE.get()
        try:
            run_job(job)
        except Exception as error:  # noqa: BLE001
            job["status"] = "error"
            job["error"] = str(error)
            job_log(job, f"[webui] Error: {error}")


def run_job(job: dict) -> None:
    job["status"] = "running"
    job_log(job, f"[webui] Job started: {job['name']} ({'validate only' if job['mode'] == 'validate' else 'convert'})")

    source = job.pop("_source_path")
    if job["mode"] == "validate":
        validate_path(job, source)
    else:
        convert_path(job, source)

    job_log(job, "[webui] Job finished")
    job["status"] = "done" if job["error"] is None else "error"


def validate_path(job: dict, path: Path) -> None:
    job_log(job, f"[webui] Validating {path.name} …")
    try:
        schema_errors, semantic_errors = validate_vrm1.validate_file(
            path, validate_vrm1.DEFAULT_SCHEMA_ROOT
        )
        job["validation"] = {
            "ok": not schema_errors and not semantic_errors,
            "schema_errors": schema_errors,
            "semantic_errors": semantic_errors,
        }
        for error in schema_errors + semantic_errors:
            job_log(job, f"[validate] {error}")
    except Exception as error:  # noqa: BLE001
        job["validation"] = {"ok": False, "error": str(error)}
        job_log(job, f"[validate] could not validate: {error}")
        job["error"] = f"Validation failed: {error}"


def convert_path(job: dict, source: Path) -> None:
    if BLENDER_EXE is None:
        job["error"] = "Blender not found. Set the BLENDER_EXE environment variable or check the install path"
        job_log(job, f"[webui] {job['error']}")
        return

    output = source.with_name(f"{source.stem}{job['suffix']}.vrm")
    command = [
        str(BLENDER_EXE),
        "--background",
        "--python",
        str(CONVERTER_SCRIPT),
        "--",
        str(source),
        "-s",
        job["suffix"],
    ]
    job_log(job, f"[webui] Starting Blender conversion (large models may take a while)…")
    # Headless-friendly: skip the add-on's interactive license confirmation dialog
    env = os.environ.copy()
    env["BLENDER_VRM_AUTOMATIC_LICENSE_CONFIRMATION"] = "true"
    job_log(job, "[webui] License confirmation: automatic (BLENDER_VRM_AUTOMATIC_LICENSE_CONFIRMATION=true)")
    try:
        process = subprocess.Popen(
            command,
            cwd=str(PROJECT_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
    except OSError as error:
        job["error"] = f"Failed to launch Blender: {error}"
        job_log(job, f"[webui] {job['error']}")
        return

    for line in process.stdout:  # type: ignore[union-attr]
        job_log(job, line)
    job["exit_code"] = process.wait()

    if job["exit_code"] != 0:
        job["error"] = f"Blender exited with code {job['exit_code']}"
        return
    if not output.is_file():
        job["error"] = "Conversion finished but output file not found"
        return

    job["output_name"] = output.name
    job["_download_path"] = str(output)
    job_log(job, f"[webui] Output: {output}")
    validate_path(job, output)


# ---------------------------------------------------------------------------
# HTTP handler
# ---------------------------------------------------------------------------


def parse_multipart(content_type: str, body: bytes) -> dict[str, tuple[str | None, bytes]]:
    boundary = None
    for part in content_type.split(";"):
        part = part.strip()
        if part.startswith("boundary="):
            boundary = part[len("boundary=") :].strip('"').encode("latin1")
    if not boundary:
        raise ValueError("multipart body without boundary")
    fields: dict[str, tuple[str | None, bytes]] = {}
    for section in body.split(b"--" + boundary):
        section = section.lstrip(b"\r\n")
        if not section or section in (b"--", b"--\r\n"):
            continue
        head, separator, data = section.partition(b"\r\n\r\n")
        if not separator:
            continue
        data = data.removesuffix(b"\r\n")
        disposition = ""
        for line in head.split(b"\r\n"):
            if line.lower().startswith(b"content-disposition:"):
                disposition = line.split(b":", 1)[1].decode("latin1")
        name = filename = None
        for item in disposition.split(";"):
            item = item.strip()
            if item.startswith("name="):
                name = item[len("name=") :].strip('"')
            elif item.startswith("filename="):
                filename = item[len("filename=") :].strip('"')
        if name:
            fields[name] = (filename, data)
    return fields


def safe_model_name(filename: str | None) -> str:
    base = Path(filename or "model.vrm").name
    base = SAFE_NAME.sub("_", base)
    if not base.lower().endswith(".vrm"):
        base += ".vrm"
    return base


class Handler(BaseHTTPRequestHandler):
    server_version = "VRMConverterWebUI/1.0"

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        pass  # keep the console clean; the UI shows job logs

    # -- helpers ----------------------------------------------------------

    def send_json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_bytes(self, data: bytes, content_type: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    # -- GET --------------------------------------------------------------

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self.send_bytes(UI_FILE.read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/info":
            self.send_json(
                {
                    "blender": str(BLENDER_EXE) if BLENDER_EXE else None,
                    "modelsDir": str(MODELS_DIR),
                    "port": self.server.server_address[1],  # type: ignore[attr-defined]
                }
            )
        elif path.startswith("/api/job/"):
            job_id = path.rsplit("/", 1)[-1]
            with JOBS_LOCK:
                job = JOBS.get(job_id)
                if job is None:
                    self.send_json({"error": "no such job"}, 404)
                    return
                snapshot = dict(job)
                snapshot.pop("_source_path", None)
                snapshot.pop("_download_path", None)
            self.send_json(snapshot)
        elif path.startswith("/api/download/"):
            job_id = path.rsplit("/", 1)[-1]
            with JOBS_LOCK:
                job = JOBS.get(job_id)
                download_path = job.get("_download_path") if job else None
            if not download_path or not Path(download_path).is_file():
                self.send_json({"error": "no downloadable file"}, 404)
                return
            data = Path(download_path).read_bytes()
            name = Path(download_path).name
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header(
                "Content-Disposition", f'attachment; filename="{name.encode("ascii", "ignore").decode() or "output.vrm"}"'
            )
            self.end_headers()
            self.wfile.write(data)
        else:
            self.send_json({"error": "not found"}, 404)

    # -- POST -------------------------------------------------------------

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path != "/api/convert":
            self.send_json({"error": "not found"}, 404)
            return

        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_UPLOAD_BYTES:
            self.send_json({"error": f"Request body size must be within 0 ~ {MAX_UPLOAD_BYTES} bytes"}, 413)
            return
        body = self.rfile.read(length)
        try:
            fields = parse_multipart(self.headers.get("Content-Type", ""), body)
        except ValueError as error:
            self.send_json({"error": str(error)}, 400)
            return

        upload = fields.get("file")
        if not upload or not upload[0]:
            self.send_json({"error": "Missing upload field 'file'"}, 400)
            return
        filename, data = upload
        mode = (fields.get("mode", ("convert", b""))[1].decode() or "convert").strip()
        mode = "validate" if mode == "validate" else "convert"
        suffix = (fields.get("suffix", ("", b""))[1].decode() or "_vrm1").strip()
        suffix = suffix if re.fullmatch(r"[\w.\-]*", suffix) else "_vrm1"

        existed = False
        if mode == "convert":
            MODELS_DIR.mkdir(parents=True, exist_ok=True)
            target = MODELS_DIR / safe_model_name(filename)
            existed = target.is_file()
            target.write_bytes(data)
            source = target
        else:
            temp_dir = Path(tempfile.mkdtemp(prefix="vrmui_"))
            source = temp_dir / safe_model_name(filename)
            source.write_bytes(data)

        job = new_job(source.name, mode, suffix)
        job["_source_path"] = source
        with JOBS_LOCK:
            JOBS[job["id"]] = job
        JOB_QUEUE.put(job)
        self.send_json({"id": job["id"], "existed": existed and mode == "convert"})


class Server(ThreadingHTTPServer):
    # On Windows, SO_REUSEADDR (allow_reuse_address=True) permits double-binding
    # a port that another process is already listening on, which silently breaks
    # both listeners. Disable it and probe the port before binding instead.
    allow_reuse_address = False


def port_is_occupied(port: int) -> bool:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def main() -> int:
    parser = argparse.ArgumentParser(description="VRM 0.x -> 1.0 converter web UI")
    parser.add_argument("--port", type=int, default=PORT_DEFAULT)
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser")
    args = parser.parse_args()

    threading.Thread(target=worker_loop, daemon=True).start()
    server = None
    port = args.port
    for _ in range(10):
        if port_is_occupied(port):
            print(f"port {port} is in use, trying {port + 1} ...")
            port += 1
            continue
        try:
            server = Server(("127.0.0.1", port), Handler)
            break
        except OSError as error:
            print(f"failed to bind port {port} ({error}), trying {port + 1} ...")
            port += 1
    if server is None:
        print(f"ports {args.port}..{port} are all in use, cannot start")
        return 1

    url = f"http://127.0.0.1:{server.server_port}"
    print(f"VRM converter WebUI: {url}", flush=True)
    print(
        f"Blender: {BLENDER_EXE if BLENDER_EXE else 'not found - set the BLENDER_EXE environment variable'}",
        flush=True,
    )
    print(f"models directory: {MODELS_DIR}", flush=True)
    print("press Ctrl+C to stop", flush=True)
    if not args.no_browser:
        import webbrowser

        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
