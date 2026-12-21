#!/usr/bin/env python3
"""Dev check (plan step 8): the HTTP guard of a running helper. Run with the plugin data folder; it asks the helper for its
own tickets over ctl.sock and never prints a key.

  python3 tests/helper/guard_check.py --data <plugin data folder>
"""
import http.client
import json
import os
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugins" / "live-edit"))
from helper.paths import Paths  # noqa: E402

paths = Paths.default(sys.argv[sys.argv.index("--data") + 1])
port = json.loads(paths.helper_state.read_text())["port"]


def ctl(msg):
    s = socket.socket(socket.AF_UNIX)
    s.connect(str(paths.ctl_sock))
    s.sendall((json.dumps(msg) + "\n").encode())
    return json.loads(s.makefile().readline())


def post(path, body, headers):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request("POST", path, body=body, headers=headers)
    r = c.getresponse()
    return r.status, json.loads(r.read() or b"{}")


origin = f"http://127.0.0.1:{port}"
good = {"Host": f"127.0.0.1:{port}", "Origin": origin, "Content-Type": "application/json"}
ticket = ctl({"type": "ticket"})["url"].split("#t=")[1]
results = {}
results["wrong Host → 421"] = post("/api/redeem", json.dumps({"ticket": ticket}), {**good, "Host": f"evil.test:{port}"})[0] == 421
results["wrong Origin refused"] = post("/api/redeem", json.dumps({"ticket": ticket}), {**good, "Origin": "http://evil.test"})[0] == 403
results["non-JSON refused"] = post("/api/redeem", "ticket=" + ticket, {**good, "Content-Type": "text/plain"})[0] == 415
status, body = post("/api/redeem", json.dumps({"ticket": ticket}), good)
key = body.get("key")
results["ticket redeems once"] = status == 200 and bool(key)
results["redeemed ticket fails a second time"] = post("/api/redeem", json.dumps({"ticket": ticket}), good)[0] == 401
results["key works"] = post("/api/state", "{}", {**good, "X-Live-Edit-Key": key})[0] == 200
results["no key refused"] = post("/api/state", "{}", good)[0] == 401
results["cross-site fetch refused"] = post("/api/state", "{}", {**good, "X-Live-Edit-Key": key, "Sec-Fetch-Site": "cross-site"})[0] == 403
results["preflight refused"] = (lambda c: (c.request("OPTIONS", "/api/state", headers={"Host": good["Host"]}), c.getresponse().status)[1])(
    http.client.HTTPConnection("127.0.0.1", port, timeout=5)) == 403
if "--old-key" in sys.argv:
    old = sys.argv[sys.argv.index("--old-key") + 1]
    results["old key refused after restart"] = post("/api/state", "{}", {**good, "X-Live-Edit-Key": old})[0] == 401
Path(os.environ.get("TMPDIR", "/tmp")) / "lastkey".write_text(key or "")
print(json.dumps(results, indent=1))
print("ALL PASS" if all(results.values()) else "SOME FAILED")
