import os, re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

LOCAL_TZ = ZoneInfo("Europe/Warsaw")

NGINX_LOG_PATH = Path(os.getenv("NGINX_ACCESS_LOG", "/var/log/nginx/locker_access.log"))
NGINX_ERROR_PATH = Path(os.getenv("NGINX_ERROR_LOG", "/var/log/nginx/locker_error.log"))
APP_LOG_PATH = Path(os.getenv("APP_LOG_PATH", "logs/app.log"))
APP_ERROR_PATH = Path(os.getenv("APP_ERROR_PATH", "logs/error.log"))

NGINX_RE = re.compile(
    r'^(?P<timestamp>\S+)\s*\|\s*'
    r'ip=(?P<ip>[^\|]+?)\s*\|\s*'
    r'status=(?P<status>\d{3})\s*\|\s*'
    r'method=(?P<method>[A-Z]+)\s*\|\s*'
    r'uri="(?P<uri>[^"]*)"\s*\|\s*'
    r'rt=(?P<rt>[0-9.]+)\s*\|\s*'
    r'ua="(?P<ua>[^"]*)"$'
)

APP_RE = re.compile(
    r'^(?P<timestamp>\d{2}-\d{2}-\d{4}\s+\d{2}:\d{2}:\d{2})\s*\|\s*'
    r'(?P<level>[A-Z]+)\s*\|\s*'
    r'ip=(?P<ip>[^\|]+?)\s*\|\s*'
    r'req=(?P<req>[^\|]+?)\s*\|\s*'
    r'(?P<module>[^\|]+?)\s*\|\s*'
    r'(?P<message>.*)$'
)

def analyze_nginx_access(path: Path) -> dict:
    stats = {
        "liczba_zapytan": 0,
        "niesparowane_linie": 0,
        "kody_statusu": Counter(),
        "unikalne_ip": Counter(),
        "user_agent": Counter(),
        "endpointy": Counter(),
        "zdarzenia_bezpieczenstwa": [],
    }

    if not path.exists():
        print(f"[!] Nie znaleziono pliku Nginx access: {path}")
        return stats

    with path.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue

            m = NGINX_RE.match(line)
            if not m:
                stats["niesparowane_linie"] +=1
                continue

            data = m.groupdict()
            stats["liczba_zapytan"] += 1

            status = int(data["status"])
            ip = data["ip"].strip()
            ua = data["ua"].strip() or "-"
            clean_uri = data["uri"].strip("?")[0]
            endpoint = f"{data['method']} {clean_uri}"

            stats["kody_statusu"][status] += 1
            stats["unikalne_ip"][ip] += 1
            stats["user_agent"][ua] += 1 
            stats["endpointy"][endpoint] +=1

            if status >= 400:
                stats["zdarzenia_bezpieczenstwa"].append(
                    f"[{data['timestamp']}] {ip} -> {endpoint} (HTTP {status}, rt={data['rt']}s)"
                )

    return stats

def analyze_nginx_error(path: Path) -> dict:
    stats = {
        "liczba_wpisow": 0,
        "blokady_rate_limit": 0,
        "za_duzy_payload": 0,
        "wpisy": []
    }

    if not path.exists():
        return stats

    with path.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue

            stats["liczba_wpisow"] += 1
            if "limiting requests" in line:
                stats["blokady_rate_limit"] += 1
            if "too large body" in line:
                stats["za_duzy_payload"] += 1
            stats["wpisy"].append(line)

    return stats

