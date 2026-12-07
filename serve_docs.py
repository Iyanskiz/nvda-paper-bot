"""Preview the hosted (GitHub Pages) version of the dashboard locally: python serve_docs.py
Open http://[::1]:8800/ (not localhost, so the page behaves exactly like the hosted one).
--port N picks another port. --dev serves dashboard.html, classic.html and web/* straight from the source tree
(no rebuild) with the data files from docs/, so two people can preview different ports at once.
Uses HTTP/1.1 because the default HTTP/1.0 server cuts off big files on some Windows setups."""
import argparse
import functools
import os
import socket
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.join(HERE, "docs")


class Handler(SimpleHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass


class DevHandler(Handler):
    """source files from the repo, everything else (json, static/, research/) from docs/"""

    def _send(self, body, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)
        return True

    def _route(self):
        path = self.path.split("?", 1)[0].split("#", 1)[0]
        # the site can live under a prefix (pages: /nvda-paper-bot/), so match on the tail
        for pre in ("/nvda-paper-bot",):
            if path == pre or path.startswith(pre + "/"):
                path = path[len(pre):] or "/"
        if path in ("/", "/index.html"):
            import site_build
            with open(os.path.join(HERE, "dashboard.html"), encoding="utf-8") as f:
                html = f.read()
            have = {os.path.basename(p) for p in site_build.web_files(HERE)}
            return self._send(site_build.render_index(html, "dev", have).encode("utf-8"), "text/html; charset=utf-8")
        if path in ("/classic", "/classic/", "/classic/index.html"):
            if path == "/classic":
                self.send_response(301)
                self.send_header("Location", self.path.split("?")[0] + "/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return True
            with open(os.path.join(HERE, "classic.html"), "rb") as f:
                return self._send(f.read(), "text/html; charset=utf-8")
        if path.startswith("/web/"):
            name = os.path.basename(path)
            src = os.path.join(HERE, "web", name)
            if os.path.isfile(src):
                with open(src, "rb") as f:
                    ctype = "text/css" if name.endswith(".css") else "application/javascript"
                    return self._send(f.read(), ctype + "; charset=utf-8")
        if path in ("/manifest.json", "/icon-180.png", "/icon-512.png"):
            with open(os.path.join(HERE, path[1:]), "rb") as f:
                return self._send(f.read(), "application/json" if path.endswith(".json") else "image/png")
        self.path = path + ("?" + self.path.split("?", 1)[1] if "?" in self.path else "")
        return False

    def do_GET(self):
        if not self._route():
            super().do_GET()

    def do_HEAD(self):
        if not self._route():
            super().do_HEAD()


class Server(ThreadingHTTPServer):
    address_family = socket.AF_INET6


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8800)
    ap.add_argument("--dev", action="store_true", help="serve the page from the source tree, data from docs/")
    a = ap.parse_args()
    h = DevHandler if a.dev else Handler
    print(f"http://[::1]:{a.port}/" + (" (dev: page from the source tree)" if a.dev else ""))
    Server(("::", a.port), functools.partial(h, directory=DOCS)).serve_forever()
