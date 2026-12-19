#!/usr/bin/env python3
"""Ask a self-hosted UniFi Network controller to reconnect the gateway's Wi-Fi.

The Ariston gateway does not always reconnect to the MQTT broker after the
broker restarts (for example when the Home Assistant host reboots). Kicking
it off the Wi-Fi makes it reconnect, and it then reconnects to MQTT too.

The script:
  1. checks that the MQTT broker accepts TCP connections (exit 2 if not:
     kicking the gateway is pointless while the broker is down);
  2. sends `kick-sta` for the gateway's MAC (POST .../api/s/<site>/cmd/stamgr).

Two ways to authenticate:
  - UNIFI_API_KEY (UniFi OS / UniFi OS Server, Network 9+): sent as the
    X-API-KEY header, API under /proxy/network. No login needed.
  - UNIFI_USER + UNIFI_PASS (classic self-hosted controller): POST /api/login,
    then the cookie session, then logout.

Settings are read from a KEY=value file, by default `unifi_reconnect.env`
next to this script (see `unifi_reconnect.env.example`), or from the path
given as the first argument. Only the standard library is used, so it runs
inside the Home Assistant container through `shell_command`.

Exit codes: 0 kicked, 1 controller error, 2 broker down, 3 bad config.
"""

from __future__ import annotations

import http.cookiejar
import json
import socket
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path

REQUIRED = ("UNIFI_URL", "GATEWAY_MAC", "MQTT_HOST")
TIMEOUT = 10


def load_config(path: Path) -> dict[str, str]:
    cfg = {"UNIFI_SITE": "default", "UNIFI_VERIFY_SSL": "false", "MQTT_PORT": "1883"}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        cfg[key.strip()] = value.strip().strip("'\"")
    missing = [k for k in REQUIRED if not cfg.get(k)]
    if missing:
        raise ValueError(f"missing settings: {', '.join(missing)}")
    if not cfg.get("UNIFI_API_KEY") and not (cfg.get("UNIFI_USER") and cfg.get("UNIFI_PASS")):
        raise ValueError("set UNIFI_API_KEY, or UNIFI_USER and UNIFI_PASS")
    return cfg


def broker_up(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=5):
            return True
    except OSError:
        return False


class Controller:
    def __init__(self, url: str, site: str, verify_ssl: bool, api_key: str | None) -> None:
        self.url = url.rstrip("/")
        self.api_key = api_key
        self.prefix = "/proxy/network" if api_key else ""
        self.site = site
        ctx = ssl.create_default_context()
        if not verify_ssl:
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        self.cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=ctx),
            urllib.request.HTTPCookieProcessor(self.cookies),
        )
        self.csrf: str | None = None

    def post(self, path: str, body: dict) -> dict:
        req = urllib.request.Request(
            f"{self.url}{self.prefix}{path}",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        if self.api_key:
            req.add_header("X-API-KEY", self.api_key)
        if self.csrf:
            req.add_header("X-Csrf-Token", self.csrf)
        with self.opener.open(req, timeout=TIMEOUT) as resp:
            self.csrf = resp.headers.get("X-Csrf-Token") or self.csrf
            payload = resp.read()
        for cookie in self.cookies:
            if cookie.name == "csrf_token" and not self.csrf:
                self.csrf = cookie.value
        data = json.loads(payload or b"{}")
        rc = data.get("meta", {}).get("rc")
        if rc not in (None, "ok"):
            raise RuntimeError(f"{path}: {data.get('meta')}")
        return data

    def login(self, user: str, password: str) -> None:
        self.post("/api/login", {"username": user, "password": password})

    def kick(self, mac: str) -> None:
        self.post(f"/api/s/{self.site}/cmd/stamgr", {"cmd": "kick-sta", "mac": mac})

    def logout(self) -> None:
        try:
            self.post("/api/logout", {})
        except (OSError, RuntimeError, ValueError):
            pass


def normalise_mac(mac: str) -> str:
    digits = "".join(c for c in mac.lower() if c in "0123456789abcdef")
    if len(digits) != 12:
        raise ValueError(f"bad MAC address: {mac!r}")
    return ":".join(digits[i : i + 2] for i in range(0, 12, 2))


def main(argv: list[str]) -> int:
    path = Path(argv[1]) if len(argv) > 1 else Path(__file__).with_name("unifi_reconnect.env")
    try:
        cfg = load_config(path)
        mac = normalise_mac(cfg["GATEWAY_MAC"])
        port = int(cfg["MQTT_PORT"])
    except (OSError, ValueError) as err:
        print(f"config error ({path}): {err}", file=sys.stderr)
        return 3

    if not broker_up(cfg["MQTT_HOST"], port):
        print(f"MQTT broker {cfg['MQTT_HOST']}:{port} is not reachable yet", file=sys.stderr)
        return 2

    api_key = cfg.get("UNIFI_API_KEY") or None
    ctrl = Controller(
        cfg["UNIFI_URL"], cfg["UNIFI_SITE"], cfg["UNIFI_VERIFY_SSL"].lower() == "true", api_key
    )
    try:
        if not api_key:
            ctrl.login(cfg["UNIFI_USER"], cfg["UNIFI_PASS"])
        ctrl.kick(mac)
    except (OSError, RuntimeError, ValueError) as err:
        print(f"UniFi controller error: {err}", file=sys.stderr)
        return 1
    finally:
        if not api_key:
            ctrl.logout()
    print(f"asked the controller to reconnect {mac}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
