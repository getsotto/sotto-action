"""Serve the synthetic snapshot with python3 -I fixture.py <env-file> <scenario>.

To regenerate snapshot.json, copy the imports for b64encode, assemble_token,
vault and wrap, plus the fixture helpers through Fixture.snapshot, from Sotto's
crates/cli/tests/machine_check_cli.rs into a scratch Rust binary. Use a scratch
Cargo workspace or a disposable copy of the Sotto workspace. Set the live row's
value to b"value-canary", omit expires_at and expires_in_days from the grant, and
print fixture(&[row("PRESENT")]).snapshot() to snapshot.json. Keep MACHINE_SECRET
and the API bearer unchanged to retain the synthetic token below.
"""

import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


API_TOKEN = "smt_api-canary"
MACHINE_KEY = "MT1-89144-GJ289-144GJ-28914-4GJ28-9144G-J2891-44GJ2-89144-GJ289-1EN3G"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/machine/secrets":
            status, body = 404, b"{}"
        elif self.headers.get("Authorization") != f"Bearer {API_TOKEN}":
            status, body = 401, b"{}"
        else:
            status, body = 200, self.server.snapshot

        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format, *args):
        pass


class FixtureServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        # A client may close its connection before reading the response.
        pass


def main(env_file, scenario):
    required = {"complete": "PRESENT", "incomplete": "MISSING"}[scenario]
    Path("deployment template.env").write_text(f"{required}=template-canary\n", encoding="utf-8")
    snapshot = Path(__file__).with_name("snapshot.json").read_bytes()
    with FixtureServer(("127.0.0.1", 0), Handler) as server:
        server.snapshot = snapshot
        host, port = server.server_address
        with Path(env_file).open("a", encoding="utf-8") as env:
            env.write(
                f"SOTTO_SERVER=http://{host}:{port}\n"
                f"SOTTO_TOKEN={API_TOKEN}.{MACHINE_KEY}\n"
            )
        server.serve_forever()


if __name__ == "__main__":
    try:
        main(sys.argv[1], sys.argv[2])
    except KeyboardInterrupt:
        pass
