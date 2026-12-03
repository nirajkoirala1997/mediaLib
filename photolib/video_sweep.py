"""Headless-Firefox video playback sweep (report only).

  ./run.command photolib.video_sweep [--limit N] [--format mp4] [--json] [--out report.json]

Loads each unique live video into a <video> element in headless Firefox and records whether
`loadeddata` fires with a decoded video frame (`videoWidth > 0`) or `error` / timeout occurs.
Report only: originals are never modified, and conversion waits for ffmpeg.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from . import db as pdb, server as srv
from .organize import VISIBLE

FIREFOX_CANDIDATES = (
    Path("/Applications/Firefox.app/Contents/MacOS/firefox"),
    Path("/Applications/Firefox Developer Edition.app/Contents/MacOS/firefox"),
)

_RUNNER_HTML = """<!doctype html>
<meta charset="utf-8">
<title>photolib video sweep</title>
<script>
const TIMEOUT_MS = __TIMEOUT_MS__;
const ERR_NAMES = {1: "ABORTED", 2: "NETWORK", 3: "DECODE", 4: "SRC_NOT_SUPPORTED"};

function checkOne(item) {
  return new Promise(resolve => {
    const vid = document.createElement("video");
    vid.muted = true;
    vid.playsInline = true;
    vid.preload = "auto";
    let settled = false;
    const done = res => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      vid.onloadeddata = vid.onerror = null;
      vid.removeAttribute("src");
      vid.load();
      resolve(Object.assign({id: item.id}, res));
    };
    const timer = setTimeout(() => done({ok: false, code: 0, reason: "timeout"}), TIMEOUT_MS);
    vid.onloadeddata = () => {
      if (vid.videoWidth > 0) {
        done({ok: true, width: vid.videoWidth, height: vid.videoHeight, duration: vid.duration || 0});
      } else {
        done({ok: false, code: 0, reason: "no video track (videoWidth=0)"});
      }
    };
    vid.onerror = () => {
      const code = vid.error ? vid.error.code : 0;
      const reason = (vid.error && vid.error.message) || ERR_NAMES[code] || "error";
      done({ok: false, code, reason});
    };
    vid.src = "/video/" + item.id;
  });
}

(async () => {
  try {
    const items = await (await fetch("/list")).json();
    let batch = [];
    for (const item of items) {
      batch.push(await checkOne(item));
      if (batch.length >= 10) {
        await fetch("/result", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(batch)});
        batch = [];
      }
    }
    if (batch.length) {
      await fetch("/result", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(batch)});
    }
  } finally {
    await fetch("/done", {method: "POST", headers: {"Content-Type": "application/json"}, body: "{}"}).catch(() => {});
  }
})();
</script>
"""


def find_firefox():
    env = os.environ.get("PHOTOLIB_FIREFOX")
    if env and Path(env).is_file():
        return env
    for p in FIREFOX_CANDIDATES:
        if p.is_file():
            return str(p)
    return shutil.which("firefox")


def list_videos(db, limit=None, fmt=None):
    where = [f"content_hash IS NOT NULL AND kind = 'video' AND {VISIBLE}"]
    args = []
    if fmt:
        where.append("format = ?")
        args.append(fmt)
    rows = db.execute(f"""
        SELECT id, content_hash, rel_path, format, duration_s, size FROM (
          SELECT *, row_number() OVER (PARTITION BY content_hash ORDER BY rel_path) AS rn
          FROM media WHERE {' AND '.join(where)})
        WHERE rn = 1
        ORDER BY rel_path""", args).fetchall()
    out = [dict(r) for r in rows]
    return out[:limit] if limit else out


def _launch_firefox(firefox_bin: str, url: str, prof_dir: Path):
    (prof_dir / "user.js").write_text(
        'user_pref("browser.shell.checkDefaultBrowser", false);\n'
        'user_pref("toolkit.startup.max_resumed_crashes", -1);\n'
        'user_pref("browser.startup.homepage_override.mstone", "ignore");\n'
        'user_pref("datareporting.policy.dataSubmissionEnabled", false);\n'
        'user_pref("media.autoplay.default", 0);\n',
        encoding="utf-8",
    )
    return subprocess.Popen(
        [firefox_bin, "--headless", "--no-remote", "--profile", str(prof_dir), url],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def sweep(db, volume=None, limit=None, fmt=None, timeout_ms=8000, firefox_bin=None, launcher=None, progress=None):
    """Run the headless Firefox video playback sweep and return the report dict."""
    videos = list_videos(db, limit=limit, fmt=fmt)
    if not videos:
        return {"total": 0, "ok": 0, "failed": 0, "by_format": {}, "failures": []}

    if launcher is None:
        firefox_bin = firefox_bin or find_firefox()
        if not firefox_bin:
            raise FileNotFoundError("Firefox not found (checked /Applications/Firefox.app and PATH)")

    vol = pdb.VOLUME if volume is None else Path(volume)
    by_id = {v["id"]: v for v in videos}
    results = {}
    lock = threading.Lock()
    done_ev = threading.Event()
    html = _RUNNER_HTML.replace("__TIMEOUT_MS__", str(int(timeout_ms))).encode("utf-8")

    class SweepHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt_str, *args):
            pass

        def _send(self, code, ctype, body):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/":
                return self._send(200, "text/html; charset=utf-8", html)
            if path == "/list":
                payload = json.dumps([{"id": v["id"], "format": v["format"]} for v in videos]).encode("utf-8")
                return self._send(200, "application/json", payload)
            parts = path.strip("/").split("/")
            if parts[0] == "video" and len(parts) == 2 and parts[1].isdigit():
                v = by_id.get(int(parts[1]))
                if v is None:
                    return self._send(404, "text/plain", b"not found")
                return self._send_video(vol / v["rel_path"], srv.MIME.get(v["format"]))
            self._send(404, "text/plain", b"not found")

        def _send_video(self, path: Path, ctype):
            try:
                f = open(path, "rb")
            except OSError:
                return self._send(404, "text/plain", b"missing")
            with f:
                size = os.fstat(f.fileno()).st_size
                start, end = 0, size - 1
                rng = self.headers.get("Range")
                m = re.match(r"bytes=(\d*)-(\d*)$", rng or "")
                if m and (m[1] or m[2]):
                    if m[1]:
                        start, end = int(m[1]), (int(m[2]) if m[2] else size - 1)
                    else:
                        start = max(0, size - int(m[2]))
                    end = min(end, size - 1)
                    if start > end:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{size}")
                        self.send_header("Content-Length", "0")
                        return self.end_headers()
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                else:
                    self.send_response(200)
                length = end - start + 1
                self.send_header("Content-Type", ctype or "application/octet-stream")
                self.send_header("Content-Length", str(length))
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()
                if self.command == "HEAD":
                    return
                f.seek(start)
                rem = length
                try:
                    while rem > 0:
                        chunk = f.read(min(1 << 20, rem))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        rem -= len(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        def do_POST(self):
            path = urlparse(self.path).path
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n > 0 else b"{}"
            if path == "/result":
                items = json.loads(raw)
                with lock:
                    for item in items:
                        results[int(item["id"])] = item
                    count = len(results)
                if progress:
                    progress(count, len(videos))
                return self._send(200, "application/json", b'{"ok":true}')
            if path == "/done":
                done_ev.set()
                return self._send(200, "application/json", b'{"ok":true}')
            self._send(404, "text/plain", b"not found")

    class _QuietServer(ThreadingHTTPServer):
        daemon_threads = True

        def handle_error(self, request, client_address):
            import sys
            if isinstance(sys.exception(), (BrokenPipeError, ConnectionResetError)):
                return
            super().handle_error(request, client_address)

    httpd = _QuietServer(("127.0.0.1", 0), SweepHandler)
    port = httpd.server_address[1]
    srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    srv_thread.start()

    url = f"http://127.0.0.1:{port}/"
    deadline = time.monotonic() + max(30.0, len(videos) * (timeout_ms / 1000.0 + 1.0) + 20.0)
    with tempfile.TemporaryDirectory(prefix="photolib-ff-") as prof:
        proc = None
        try:
            if launcher is not None:
                launcher(url)
            else:
                proc = _launch_firefox(firefox_bin, url, Path(prof))
            while not done_ev.is_set() and time.monotonic() < deadline:
                if proc is not None and proc.poll() is not None:
                    break
                done_ev.wait(0.2)
        finally:
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(5)
                except subprocess.TimeoutExpired:
                    proc.kill()
            httpd.shutdown()
            httpd.server_close()

    by_format = defaultdict(lambda: {"ok": 0, "failed": 0})
    failures = []
    ok_count = 0
    for v in videos:
        fmt_key = v["format"] or "unknown"
        r = results.get(v["id"])
        if r and r.get("ok"):
            ok_count += 1
            by_format[fmt_key]["ok"] += 1
        else:
            by_format[fmt_key]["failed"] += 1
            failures.append({
                "id": v["id"],
                "content_hash": v["content_hash"],
                "rel_path": v["rel_path"],
                "format": fmt_key,
                "reason": r.get("reason", "no result from browser") if r else "no result from browser",
                "code": r.get("code", 0) if r else 0,
            })

    return {
        "total": len(videos),
        "ok": ok_count,
        "failed": len(failures),
        "by_format": dict(sorted(by_format.items())),
        "failures": failures,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(prog="photolib.video_sweep")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--format", dest="fmt")
    ap.add_argument("--timeout-ms", type=int, default=8000)
    ap.add_argument("--out", help="write JSON report to this path")
    ap.add_argument("--json", action="store_true", help="print JSON report to stdout")
    a = ap.parse_args(argv)

    db = pdb.connect()
    try:
        report = sweep(
            db,
            limit=a.limit,
            fmt=a.fmt,
            timeout_ms=a.timeout_ms,
            progress=(None if a.json else lambda n, tot: print(f"PROGRESS {n} {tot}", flush=True)),
        )
    finally:
        db.close()

    if a.out:
        Path(a.out).write_text(json.dumps(report, indent=2), encoding="utf-8")

    if a.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"video sweep: {report['ok']}/{report['total']} playable, {report['failed']} failed")
        for fmt_key, counts in report["by_format"].items():
            print(f"  {fmt_key:<8} ok={counts['ok']}  failed={counts['failed']}")
        for f in report["failures"][:25]:
            print(f"  FAIL [{f['format']}] {f['rel_path']}  ({f['reason']})")
        if len(report["failures"]) > 25:
            print(f"  ... and {len(report['failures']) - 25} more")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
