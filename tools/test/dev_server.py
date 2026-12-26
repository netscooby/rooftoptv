"""Stand-in for nginx during tests: serves ../../web, /hls and /rec from .work, proxies /api to the backend on :8109."""
import os, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
T = os.path.dirname(os.path.abspath(__file__)); W = T + "/.work"
SRC = os.path.abspath(T + "/../../web")
MAP = [("/hls/", W + "/hls/"), ("/rec/", W + "/rec/")]
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, code, body, ct):
        self.send_response(code); self.send_header("Content-Type", ct); self.send_header("Content-Length", str(len(body))); self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(body)
    def go(self):
        p = self.path.split("?")[0]
        if p.startswith("/api/"):
            n = int(self.headers.get("Content-Length") or 0); data = self.rfile.read(n) if n else None
            r = urllib.request.Request("http://127.0.0.1:8109" + self.path, data=data, method=self.command, headers={"X-Real-IP": self.client_address[0], "Content-Type": self.headers.get("Content-Type", "application/json")})
            try:
                with urllib.request.urlopen(r, timeout=60) as x: return self.send(x.status, x.read(), "application/json")
            except urllib.error.HTTPError as e: return self.send(e.code, e.read(), "application/json")
        for pre, d in MAP:
            if p.startswith(pre):
                f = os.path.join(d, p[len(pre):])
                if os.path.isfile(f): return self.send(200, open(f, "rb").read(), "application/vnd.apple.mpegurl" if f.endswith("m3u8") else "video/mp2t")
                return self.send(404, b"", "text/plain")
        f = SRC + ("/index.html" if p == "/" else p)
        if os.path.isfile(f): return self.send(200, open(f, "rb").read(), "text/html")
        self.send(404, b"", "text/plain")
    do_GET = go; do_POST = go
ThreadingHTTPServer(("0.0.0.0", 8108), H).serve_forever()
