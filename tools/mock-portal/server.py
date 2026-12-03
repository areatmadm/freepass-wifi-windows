#!/usr/bin/env python3
"""Loopback mock of the KT_starbucks / KT_starbucks_Secure captive portal.

Replays the synthetic response bundles in testdata/<portal>/ and stores every
request it receives byte for byte. One scenario per process. Python 3 standard
library only. Binds to loopback addresses only.

    python server.py --portal kt-starbucks --scenario normal --port 8080
    python server.py --list

See README.md in this directory.
"""

import argparse
import datetime
import ipaddress
import json
import os
import re
import socket
import socketserver
import struct
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_TESTDATA = HERE.parent.parent / "testdata"
MAX_HEAD = 64 * 1024
REASONS = {200: "OK", 302: "Found", 400: "Bad Request", 404: "Not Found", 411: "Length Required"}


class ScenarioError(Exception):
    pass


def portals(testdata):
    return sorted(p.parent.name for p in Path(testdata).glob("*/scenarios.json"))


def read_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


class Scenario:
    """Routes and responses of one scenario, with body files already read."""

    def __init__(self, testdata, portal, name):
        self.testdata = Path(testdata).resolve()
        self.portal = portal
        self.name = name
        directory = self.testdata / portal
        manifest_path = directory / "scenarios.json"
        if not manifest_path.is_file():
            raise ScenarioError(f"no such portal bundle: {portal} (looked for {manifest_path})")
        manifest = read_json(manifest_path)
        if name not in manifest["scenarios"]:
            raise ScenarioError(
                f"no scenario {name!r} in {portal}; available: {', '.join(manifest['scenarios'])}"
            )
        spec = manifest["scenarios"][name]
        self.description = spec.get("description", "")
        self.expect = spec.get("expect", {})
        self.listen = spec.get("listen", True)
        self.slow = spec.get("slow", False)
        responses = dict(manifest["responses"])
        responses.update(spec.get("responses", {}))
        self.responses = {key: self._load(directory, value) for key, value in responses.items()}
        self.routes = list(spec.get("routes_first", [])) + list(manifest["routes"])
        for route in self.routes:
            for key in ("response", "otherwise"):
                if key in route and route[key] not in self.responses:
                    raise ScenarioError(f"route refers to unknown response {route[key]!r}")

    def _load(self, directory, value):
        value = dict(value)
        if "body_file" in value:
            path = (directory / value["body_file"]).resolve()
            if self.testdata not in path.parents:
                raise ScenarioError(f"body file outside testdata: {value['body_file']}")
            value["body"] = path.read_bytes()
        else:
            value["body"] = value.get("body", "").encode("utf-8")
        return value


def parse_head(head):
    """Return (method, target, version, headers) from the request head bytes."""
    lines = head.split(b"\r\n")
    parts = lines[0].decode("latin-1").split(" ")
    if len(parts) != 3:
        raise ValueError("bad request line")
    headers = []
    for line in lines[1:]:
        if b":" in line:
            key, _, value = line.partition(b":")
            headers.append((key.decode("latin-1").strip(), value.decode("latin-1").strip()))
    return parts[0], parts[1], parts[2], headers


def header_values(headers, name):
    return [value for key, value in headers if key.lower() == name.lower()]


def read_request(conn):
    """Read one request. Return (raw_bytes, head_info) or (None, None) on EOF."""
    buffer = b""
    while b"\r\n\r\n" not in buffer:
        if len(buffer) > MAX_HEAD:
            return buffer, None
        chunk = conn.recv(65536)
        if not chunk:
            return (buffer, None) if buffer else (None, None)
        buffer += chunk
    end = buffer.index(b"\r\n\r\n") + 4
    try:
        info = parse_head(buffer[: end - 4])
    except ValueError:
        return buffer[:end], None
    lengths = header_values(info[3], "Content-Length")
    if header_values(info[3], "Transfer-Encoding"):
        return buffer[:end], None
    length = int(lengths[0]) if lengths and lengths[0].isdigit() else 0
    while len(buffer) < end + length:
        chunk = conn.recv(65536)
        if not chunk:
            break
        buffer += chunk
    return buffer[: end + length], info


def safe_name(text, limit=60):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text.strip("/"))[:limit] or "root"


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        server = self.server
        conn = self.request
        conn.settimeout(15)
        try:
            raw, info = read_request(conn)
        except (OSError, socket.timeout):
            return
        if raw is None:
            return
        if info is None:
            record = server.record(raw, "?", "?", "?", None, None, self.client_address)
            self.send(conn, server.fixed(400, "Bad Request"))
            return
        method, target, _version, headers = info
        host = (header_values(headers, "Host") or [""])[0].lower().rsplit(":", 1)[0]
        path = target.split("?", 1)[0]
        route_index, route, response_name, cookies_ok, state_before, state_after = server.dispatch(
            method, host, path, headers
        )
        server.record(
            raw, method, host, path, route_index, response_name, self.client_address,
            cookies_ok=cookies_ok, state_before=state_before, state_after=state_after,
        )
        if response_name is None:
            self.send(conn, server.fixed(404, "Not Found", b"synthetic: no route"))
            return
        self.respond(conn, server.scenario.responses[response_name])

    def send(self, conn, data):
        try:
            conn.sendall(data)
        except OSError:
            pass

    def respond(self, conn, spec):
        behavior = spec.get("behavior", "normal")
        if behavior == "close_silently":
            return
        if behavior == "reset":
            conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            conn.close()
            return
        if behavior == "hang":
            deadline = time.monotonic() + self.server.hang_seconds
            while time.monotonic() < deadline and not self.server.stopping:
                time.sleep(0.1)
            return
        body = spec["body"]
        status = spec["status"]
        reason = spec.get("reason", REASONS.get(status, "OK"))
        lines = [f"HTTP/1.1 {status} {reason}"]
        declared = len(body) + (100 if behavior == "truncate" else 0)
        for key, value in spec.get("headers", []):
            if key.lower() not in ("content-length", "connection"):
                lines.append(f"{key}: {value}")
        lines.append(f"Content-Length: {declared}")
        lines.append("Connection: close")
        head = ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8")
        if behavior == "truncate":
            body = body[: len(body) // 2]
        self.send(conn, head + body)


class MockServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR lets a second process bind the same port. Do not.
    allow_reuse_address = os.name != "nt"

    def __init__(self, address, scenario, out_dir, hang_seconds=30.0, quiet=False):
        super().__init__(address, Handler)
        self.scenario = scenario
        self.out_dir = Path(out_dir)
        self.hang_seconds = hang_seconds
        self.quiet = quiet
        self.stopping = False
        self.lock = threading.Lock()
        self.seq = 0
        self.state = "unauthorized"
        self.out_dir.mkdir(parents=True, exist_ok=True)
        for old in list(self.out_dir.glob("*.req")) + [self.out_dir / "index.jsonl"]:
            if old.exists():
                old.unlink()
        (self.out_dir / "meta.json").write_text(
            json.dumps(
                {
                    "portal": scenario.portal,
                    "scenario": scenario.name,
                    "started": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "expect": scenario.expect,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

    def fixed(self, status, reason, body=b""):
        head = f"HTTP/1.1 {status} {reason}\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n"
        return head.encode("ascii") + body

    def dispatch(self, method, host, path, headers):
        """Pick the route; return (index, route, response, cookies_ok, state_before, state_after)."""
        with self.lock:
            before = self.state
            for index, route in enumerate(self.scenario.routes):
                if route["host"].lower() != host:
                    continue
                if route["method"] not in ("*", method):
                    continue
                if route["path"] not in ("*", path):
                    continue
                want = route.get("when_state")
                if want == "authorized" and self.state != "authorized":
                    continue
                if want == "unauthorized" and self.state == "authorized":
                    continue
                cookies_ok = None
                response = route["response"]
                set_state = route.get("set_state")
                needed = route.get("require_cookies")
                if needed:
                    names = set()
                    for line in header_values(headers, "Cookie"):
                        for pair in line.split(";"):
                            names.add(pair.split("=", 1)[0].strip())
                    cookies_ok = all(name in names for name in needed)
                    if not cookies_ok:
                        response = route["otherwise"]
                        set_state = None
                if set_state:
                    self.state = set_state
                return index, route, response, cookies_ok, before, self.state
            return None, None, None, None, before, self.state

    def record(self, raw, method, host, path, route_index, response, peer, **extra):
        """Store the request bytes exactly as received and append an index line."""
        with self.lock:
            self.seq += 1
            seq = self.seq
        name = f"{seq:03d}-{method}-{safe_name(host, 40)}-{safe_name(path)}.req"
        (self.out_dir / name).write_bytes(raw)
        line = {
            "seq": seq,
            "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds"),
            "peer": f"{peer[0]}:{peer[1]}",
            "method": method,
            "host": host,
            "path": path,
            "bytes": len(raw),
            "file": name,
            "route": route_index,
            "response": response,
        }
        line.update(extra)
        with self.lock:
            with open(self.out_dir / "index.jsonl", "a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(line, ensure_ascii=False) + "\n")
        if not self.quiet:
            print(f"#{seq:03d} {method} {host}{path} -> {response or 'no route'}", flush=True)

    def shutdown(self):
        self.stopping = True
        super().shutdown()


def build_server(testdata, portal, name, out_dir, host="127.0.0.1", port=0, hang_seconds=30.0, quiet=False):
    if not ipaddress.ip_address(host).is_loopback:
        raise ScenarioError(f"refusing to bind {host}: loopback addresses only")
    scenario = Scenario(testdata, portal, name)
    if not scenario.listen:
        raise ScenarioError(
            f"scenario {name!r} needs nothing listening on the mapped port. Do not start any server."
        )
    return MockServer((host, port), scenario, out_dir, hang_seconds, quiet)


def list_scenarios(testdata):
    for portal in portals(testdata):
        manifest = read_json(Path(testdata) / portal / "scenarios.json")
        print(f"{portal}  (SSID {manifest['ssid']})")
        for name, spec in manifest["scenarios"].items():
            expect = spec.get("expect", {})
            result = expect.get("result", "?")
            step = f"/{expect['step']}" if "step" in expect else ""
            flags = " [slow]" if spec.get("slow") else ""
            flags += " [no server]" if spec.get("listen") is False else ""
            print(f"  {name:36} -> {result}{step}{flags}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--testdata", default=str(DEFAULT_TESTDATA), help="testdata directory")
    parser.add_argument("--portal", help="bundle name, for example kt-starbucks")
    parser.add_argument("--scenario", help="scenario name (see --list)")
    parser.add_argument("--bind", default="127.0.0.1", help="loopback address to bind (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8080, help="TCP port (default 8080; the portal's real port is 80)")
    parser.add_argument("--out", default="mock-out", help="directory for recorded requests (default ./mock-out)")
    parser.add_argument("--hang-seconds", type=float, default=30.0, help="how long net-hang holds the connection")
    parser.add_argument("--list", action="store_true", help="list portals and scenarios and exit")
    args = parser.parse_args(argv)

    if args.list:
        list_scenarios(args.testdata)
        return 0
    if not args.portal or not args.scenario:
        parser.error("--portal and --scenario are required (or use --list)")
    out_dir = Path(args.out) / args.portal / args.scenario
    try:
        server = build_server(
            args.testdata, args.portal, args.scenario, out_dir, args.bind, args.port, args.hang_seconds
        )
    except ScenarioError as error:
        print(f"error: {error}", file=sys.stderr)
        return 3
    except OSError as error:
        print(f"error: cannot bind {args.bind}:{args.port}: {error}", file=sys.stderr)
        return 4
    host, port = server.server_address[:2]
    print(f"listening on {host}:{port} portal={args.portal} scenario={args.scenario}", flush=True)
    print(f"recording requests in {out_dir.resolve()}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
