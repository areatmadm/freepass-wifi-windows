#!/usr/bin/env python3
"""Self-check for collect.py against the loopback mock portal. No network, no Wi-Fi.

    python tools/survey/selftest.py

Checks that `collect` only sends GET requests and stops at the consent form,
that its summary carries none of the bundle's marker values (fake MAC, IP,
session) while raw/ does, and that `har` masks a synthetic HAR.
"""

import importlib.util
import io
import json
import sys
import tempfile
import threading
from contextlib import redirect_stdout
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
TESTDATA = ROOT / "testdata"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


collect = load("collect", HERE / "collect.py")
server = load("mock_server", ROOT / "tools" / "mock-portal" / "server.py")

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'}  {name}{'' if ok else '  ' + detail}")


def marker_forms(value):
    return {value, quote(value, safe=""), value.upper(), value.replace(":", "-")}


def test_collect(tmp, portal, scenario, expected, raw_markers=True):
    markers = [m["value"] for m in json.loads((TESTDATA / portal / "markers.json").read_text(encoding="utf-8"))["markers"]]
    mock_out = tmp / "mock" / scenario
    srv = server.build_server(str(TESTDATA), portal, scenario, mock_out, port=0, quiet=True)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        argv = ["collect", "--no-bind", "--ssid", "KT_starbucks", "--out", str(tmp / "survey"),
                "--probe", "http://captive.apple.com/hotspot-detect.html"]
        for host in ("captive.apple.com", "first.wifi.olleh.com", "offportal.test"):
            argv += ["--resolve", f"{host}=127.0.0.1:{port}"]
        with redirect_stdout(io.StringIO()):
            code = collect.main(argv)
    finally:
        srv.shutdown()
        srv.server_close()
    check(f"{scenario}: collect exits 0", code == 0, str(code))
    lines = [json.loads(l) for l in (mock_out / "index.jsonl").read_text(encoding="utf-8").splitlines()]
    seen = [f"{l['method']} {l['host']} {l['path']}" for l in lines]
    check(f"{scenario}: only GET requests", all(l["method"] == "GET" for l in lines), str(seen))
    check(f"{scenario}: request order", seen == expected, f"{seen} != {expected}")
    out = next((tmp / "survey").iterdir())
    for name in ("summary.json", "summary.md"):
        text = (out / name).read_text(encoding="utf-8")
        leaked = [m for m in markers for form in marker_forms(m) if form in text]
        check(f"{scenario}: {name} has no marker values", not leaked, str(sorted(set(leaked))))
    raw_text = b"".join(p.read_bytes() for p in (out / "raw").glob("*.http")).decode("utf-8", "replace")
    if raw_markers:
        check(f"{scenario}: raw/ holds the markers (test is meaningful)", any(m in raw_text for m in markers))
    return json.loads((out / "summary.json").read_text(encoding="utf-8")), out


def test_har(tmp):
    mac, ip, sess = "02:70:6c:65:61:6b", "192.0.2.123", "synthsess0123456789abcdef"
    har = {"log": {"entries": [
        {"startedDateTime": "2026-12-10T01:00:00.000Z", "_resourceType": "document",
         "request": {"method": "GET", "url": f"http://portal.test/start?mac={mac}&ip={ip}", "httpVersion": "HTTP/1.1",
                     "headers": [{"name": "Host", "value": "portal.test"}, {"name": "Cookie", "value": f"S={sess}"}],
                     "cookies": [{"name": "S", "value": sess}]},
         "response": {"status": 302, "headers": [{"name": "Location", "value": f"/next?ip={ip}"}],
                      "cookies": [{"name": "S", "value": sess}], "redirectURL": f"http://portal.test/next?ip={ip}",
                      "content": {"size": 0, "mimeType": "text/html"}}},
        {"startedDateTime": "2026-12-10T01:00:01.500Z", "_resourceType": "document",
         "request": {"method": "POST", "url": "http://portal.test/agree", "httpVersion": "HTTP/1.1",
                     "headers": [{"name": "Host", "value": "portal.test"}], "cookies": [],
                     "postData": {"mimeType": "application/x-www-form-urlencoded",
                                  "text": f"mac={quote(mac)}&ip={ip}&agree=Y"}},
         "response": {"status": 200, "headers": [], "cookies": [], "redirectURL": "",
                      "content": {"size": 10, "mimeType": "text/html"}}},
        {"startedDateTime": "2026-12-10T01:00:02.000Z", "_resourceType": "image",
         "request": {"method": "GET", "url": "http://portal.test/logo.png", "headers": [], "cookies": []},
         "response": {"status": 200, "headers": [], "cookies": [], "content": {"mimeType": "image/png"}}},
    ]}}
    path = tmp / "portal.har"
    path.write_text(json.dumps(har), encoding="utf-8")
    with redirect_stdout(io.StringIO()):
        code = collect.main(["har", str(path)])
    check("har: exits 0", code == 0)
    for name in ("portal.summary.json", "portal.summary.md"):
        text = (tmp / name).read_text(encoding="utf-8")
        leaked = [m for m in (mac, ip, sess) for form in marker_forms(m) if form in text]
        check(f"har: {name} has no marker values", not leaked, str(leaked))
    data = json.loads((tmp / "portal.summary.json").read_text(encoding="utf-8"))
    steps = data["steps"]
    check("har: images skipped by default", len(steps) == 2, str(len(steps)))
    check("har: POST field names kept, values masked",
          [f["name"] for f in steps[1]["post"]["fields"]] == ["mac", "ip", "agree"]
          and all(f["value"].startswith("<masked") for f in steps[1]["post"]["fields"]), str(steps[1].get("post")))
    check("har: cookie names kept", steps[0]["request_cookie_names"] == ["S"] and steps[0]["set_cookie_names"] == ["S"])
    check("har: timing relative", steps[1]["t_ms"] == 1500, str(steps[1]["t_ms"]))


def test_masking():
    url = "http://h.test/p/02:70:6c:65:61:6b/x?ip=192.0.2.1&mac=02%3A70%3A6c%3A65%3A61%3A6b&empty=#frag"
    masked = collect.mask_url(url)
    check("mask_url: query values, path MAC, fragment", masked == "http://h.test/p/<mac>/x?ip=<masked>&mac=<masked>&empty=",
          masked)
    guard = collect.LocalGuard(["AA-BB-CC-DD-EE-FF"], ["10.1.2.3"])
    text = guard.apply("aabbccddeeff AA:BB:CC:DD:EE:FF aa%3Abb%3Acc%3Add%3Aee%3Aff 10.1.2.3 110.1.2.34")
    check("LocalGuard: own MAC spellings and IP", text == "<local-mac> <local-mac> <local-mac> <local-ip> 110.1.2.34", text)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    test_masking()
    with tempfile.TemporaryDirectory() as tmp:
        summary, _ = test_collect(Path(tmp), "kt-starbucks", "normal", [
            "GET captive.apple.com /hotspot-detect.html",
            "GET first.wifi.olleh.com /webauth/index.html",
            "GET first.wifi.olleh.com /webauth/redirection.php",
        ])
        steps = summary["steps"]
        forms = [f for s in steps for f in s.get("forms", [])]
        check("normal: consent form listed, not submitted",
              any(f["method"] == "post" and f["action"].endswith("/starbucks/index_kr.html") for f in forms), str(forms))
        names = {fld.get("name") for f in forms for fld in f["fields"]}
        check("normal: form field names kept", {"mac", "ip", "ap_mac", "firstflag"} <= names, str(names))
        cookies = {c for s in steps for c in s.get("document_cookie_names", [])}
        check("normal: document.cookie names found", {"mac", "firstflag"} <= cookies, str(cookies))
        check("normal: probe marked intercepted", steps[0].get("intercepted") is True)
    with tempfile.TemporaryDirectory() as tmp:
        summary, _ = test_collect(Path(tmp), "kt-starbucks", "already-online",
                                  ["GET captive.apple.com /hotspot-detect.html"], raw_markers=False)
        check("already-online: probe not intercepted, noted",
              summary["steps"][0].get("intercepted") is False
              and any("no probe was intercepted" in n for n in summary["environment"]["notes"]), str(summary["steps"][0]))
    with tempfile.TemporaryDirectory() as tmp:
        test_har(Path(tmp))
    failed = results.count(False)
    print(f"\n{len(results) - failed}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
