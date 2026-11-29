"""Start/stop one mitmdump process that listens on one port per role (upstream = Burp when configured)."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional

from mythcrawl.serve.egress import EgressMap

ADDON_PATH = Path(__file__).with_name("mitm_addon.py")


def build_mitm_args(ports: List[int], bind_host: str, upstream: Optional[str], confdir: Path) -> List[str]:
    args: List[str] = []
    for port in ports:
        mode = f"upstream:{upstream}" if upstream else "regular"
        args += ["--mode", f"{mode}@{bind_host}:{port}"]
    args += [
        "-s", str(ADDON_PATH),
        "--set", "ssl_insecure=true",            # Burp / ScopeWeaver MITM re-sign TLS with their own CA
        "--set", f"confdir={confdir}",
        "--set", "flow_detail=0",
        "--set", "connection_strategy=lazy",
        "-q",
    ]
    return args


def wait_ports(host: str, ports: List[int], timeout: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout
    pending = set(ports)
    probe = "127.0.0.1" if host in ("0.0.0.0", "") else host
    while pending and time.monotonic() < deadline:
        for port in list(pending):
            try:
                with socket.create_connection((probe, port), timeout=0.5):
                    pending.discard(port)
            except OSError:
                pass
        if pending:
            time.sleep(0.2)
    return not pending


class EgressRunner:
    def __init__(self, workdir: Path, bind_host: str = "127.0.0.1", upstream: Optional[str] = None) -> None:
        self.workdir = workdir
        self.bind_host = bind_host
        self.upstream = upstream or None
        self.map_path = workdir / "egress_map.json"
        self.flow_log = workdir / "egress_flows.jsonl"
        self.confdir = workdir / "mitm"
        self.proc: Optional[subprocess.Popen] = None
        self.ports: List[int] = []
        self.log_path = workdir / "mitmdump.log"

    def write_map(self, emap: EgressMap) -> None:
        emap.flow_log = str(self.flow_log)
        self.workdir.mkdir(parents=True, exist_ok=True)
        emap.write(self.map_path)

    def start(self, emap: EgressMap) -> None:
        self.stop()
        self.write_map(emap)
        self.confdir.mkdir(parents=True, exist_ok=True)
        self.ports = sorted(emap.ports)
        cmd = [sys.executable, "-c",
               "import sys; from mitmproxy.tools.main import mitmdump; sys.exit(mitmdump(sys.argv[1:]))"]
        cmd += build_mitm_args(self.ports, self.bind_host, self.upstream, self.confdir)
        env = {**os.environ, "MYTHCRAWL_EGRESS_MAP": str(self.map_path)}
        log = open(self.log_path, "ab")
        self.proc = subprocess.Popen(cmd, env=env, stdout=log, stderr=subprocess.STDOUT)
        if not wait_ports(self.bind_host, self.ports):
            self.stop()
            tail = self.log_path.read_text(errors="ignore")[-800:] if self.log_path.exists() else ""
            raise RuntimeError(f"mitmproxy không mở được cổng {self.ports}: {tail}")

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None

    def proxy_url(self, port: int) -> str:
        host = "127.0.0.1" if self.bind_host in ("0.0.0.0", "") else self.bind_host
        return f"http://{host}:{port}"

    def flows(self) -> List[Dict]:
        import json

        if not self.flow_log.exists():
            return []
        out = []
        for line in self.flow_log.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
        return out
