import gzip, os, re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Iterator
from zoneinfo import ZoneInfo
from fpdf import FPDF

LOCAL_TZ = ZoneInfo("Europe/Warsaw")
MAX_ROTATED_FILES = 3

NGINX_LOG_PATH = Path(os.getenv("NGINX_ACCESS_LOG", "/var/log/nginx/locker_access.log"))
NGINX_ERROR_PATH = Path(os.getenv("NGINX_ERROR_LOG", "/var/log/nginx/locker_error.log"))
APP_LOG_PATH = Path(os.getenv("APP_LOG_PATH", "logs/app.log"))
APP_ERROR_PATH = Path(os.getenv("APP_ERROR_PATH", "logs/errors.log"))
REPORTS_DIR = Path("reports")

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


def get_rotated_files(base_path: Path, max_files = MAX_ROTATED_FILES) -> list[Path]:
    candidates: list[Path] = []

    for idx in range(max_files - 1, 0, -1):
        plain = Path(f"{base_path}.{idx}")
        gz = Path(f"{base_path}.{idx}.gz")
        if plain.exists():
            candidates.append(plain)
        elif gz.exists():
            candidates.append(gz)

    if base_path.exists():
        candidates.append(base_path)

    return candidates


def iter_log_lines(base_path: Path, max_files = MAX_ROTATED_FILES) -> tuple[list[str], Iterator[str]]:
    files = get_rotated_files(base_path, max_files=max_files)
    loaded_names = [f.name for f in files]

    def reader() -> Iterator[str]:
        for file_path in files:
            try:
                if file_path.suffix == ".gz":
                    with gzip.open(file_path, "rt", encoding="utf-8", errors="replace") as f:
                        yield from f
                else:
                    with file_path.open("r", encoding="utf-8", errors="replace") as f:
                        yield from f
            except PermissionError:
                print(f"[!] Brak uprawnien do odczytu pliku: {file_path} (sprobuj z sudo)")

    return loaded_names, reader()

def format_ts(raw_ts: str) -> str:
    if "T" in raw_ts:
        dt_part = raw_ts.split("+")[0].split("Z")[0]
        date_str, time_str = dt_part.split("T", 1)
        yyyy, mm, dd = date_str.split("-")
        return f"{dd}-{mm}-{yyyy} {time_str}"
    
    return raw_ts

def group_events(events: list[dict]) -> list[str]:
    grouped = defaultdict(lambda: {"count": 0, "ips": Counter(), "first_ts": "", "last_ts": ""})

    for ev in events:
        entry = grouped[ev["key"]]
        entry["count"] += 1
        entry["ips"][ev["ip"]] += 1
        ts_clean = format_ts(ev["ts"])
        if not entry["first_ts"]:
            entry["first_ts"] = ts_clean
        entry["last_ts"] = ts_clean

    sorted_items = sorted(grouped.items(), key=lambda x: x[1]["count"], reverse=True)
    result = []
    for key, info in sorted_items:
        ips_str = ", ".join(f"{ip} ({cnt}x)" for ip, cnt in info["ips"].most_common())
        first_dt, last_dt = info["first_ts"], info ["last_ts"]
        if first_dt == last_dt:
            time_span = first_dt
        elif first_dt[:10] == last_dt[:10]:
            time_span = f"{first_dt} - {last_dt[11:]}"
        else:
            time_span = f"{first_dt} - {last_dt}"
        result.append(f"[{info['count']}x] {key} | IP: {ips_str} | czas: {time_span}")
    return result


def analyze_nginx_access(path: Path) -> dict:
    loaded_files, lines = iter_log_lines(path)
    stats = {
        "wczytane_pliki": loaded_files,
        "liczba_zapytan": 0,
        "niesparsowane_linie": 0,
        "kody_statusu": Counter(),
        "unikalne_ip": Counter(),
        "user_agent": Counter(),
        "endpointy": Counter(),
        "zdarzenia_bezpieczenstwa": [],
    }

    if not loaded_files:
        print(f"[!] Nie znaleziono plikow Nginx access dla: {path}")
        return stats

    for line in lines:
        line = line.strip()
        if not line:
            continue

        m = NGINX_RE.match(line)
        if not m:
            stats["niesparsowane_linie"] += 1
            continue

        data = m.groupdict()
        stats["liczba_zapytan"] += 1

        status = int(data["status"])
        ip = data["ip"].strip()
        ua = data["ua"].strip() or "-"
        clean_uri = data["uri"].split("?")[0]
        endpoint = f"{data['method']} {clean_uri}"

        stats["kody_statusu"][status] += 1
        stats["unikalne_ip"][ip] += 1
        stats["user_agent"][ua] += 1
        stats["endpointy"][endpoint] += 1

        if status >= 400:
            stats["zdarzenia_bezpieczenstwa"].append({
                "key": f"{endpoint} -> HTTP {status}",
                "ip": ip,
                "ts": data["timestamp"],
            })

    return stats


def analyze_nginx_error(path: Path) -> dict:
    loaded_files, lines = iter_log_lines(path)
    stats = {
        "wczytane_pliki": loaded_files,
        "liczba_wpisow": 0,
        "blokady_rate_limit": 0,
        "za_duzy_payload": 0,
        "wpisy": [],
    }

    if not loaded_files:
        return stats

    for line in lines:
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


def analyze_app_log(path: Path) -> dict:
    loaded_files, lines = iter_log_lines(path)
    stats = {
        "wczytane_pliki": loaded_files,
        "liczba_wpisow": 0,
        "poziomy": Counter(),
        "adresy_ip": Counter(),
        "zdarzenia_autoryzacji": [],
        "zdarzenia_serwisowe": [],
        "uzycie_klucza_api": defaultdict(Counter),
        "ostrzezenia_bledy": [],
    }

    if not loaded_files:
        print(f"[!] Nie znaleziono plikow aplikacji dla: {path}")
        return stats

    auth_keywords = ("logowani", "wylogowani", "token", "/api/auth")
    service_keywords = ("serwis", "technik")
    owner_pattern = re.compile(r'\bowner=([a-zA-Z0-9_-]+)', re.IGNORECASE)
    auth_entry_pattern = re.compile(r'Autoryzacja\s+([A-Z0-9_-]+)\s+poprawna', re.IGNORECASE)

    for line in lines:
        line = line.strip()
        if not line:
            continue

        m = APP_RE.match(line)
        if not m:
            continue

        data = m.groupdict()
        stats["liczba_wpisow"] += 1

        level = data["level"].strip()
        ip = data["ip"].strip()
        msg = data["message"].strip()
        msg_lower = msg.lower()
        ts = data["timestamp"]

        stats["poziomy"][level] += 1
        if ip and ip != "-":
            stats["adresy_ip"][ip] += 1

        owner_match = owner_pattern.search(msg)
        if owner_match:
            owner_name = owner_match.group(1)
            entity_match = auth_entry_pattern.search(msg)
            label = f"{owner_name} ({entity_match.group(1)})" if entity_match else owner_name
            stats["uzycie_klucza_api"][label][ip] += 1

        if any(kw in msg_lower for kw in auth_keywords):
            if not msg.startswith(("POST ", "GET ")):
                stats["zdarzenia_autoryzacji"].append({"key": f"({level}) {msg}", "ip": ip, "ts": ts})

        if any(kw in msg_lower for kw in service_keywords):
            stats["zdarzenia_serwisowe"].append(f"[{ts}] ({level}) ip={ip} | {msg}")

        if level in ("WARNING", "ERROR", "CRITICAL"):
            stats["ostrzezenia_bledy"].append({"key": f"({level}) {msg}", "ip": ip, "ts": ts})

    return stats


def analyze_app_error_log(path: Path) -> dict:
    loaded_files, lines = iter_log_lines(path)
    stats = {
        "wczytane_pliki": loaded_files,
        "liczba_wpisow": 0,
        "wycofania_rollback": 0,
        "bledy_bazy": 0,
        "wpisy": [],
    }

    if not loaded_files:
        return stats

    for line in lines:
        line = line.strip()
        if not line:
            continue

        m = APP_RE.match(line)
        if m:
            data = m.groupdict()
            ts = data["timestamp"]
            level = data["level"].strip()
            ip = data["ip"].strip()
            req = data["req"].strip()
            msg = data["message"].strip()
            formatted = f"[{ts}] ({level}) ip={ip} req={req} | {msg}"
        else:
            msg = line
            formatted = f"    {line}"

        msg_lower = msg.lower()
        if m:
            stats["liczba_wpisow"] += 1
            if "rollback" in msg_lower:
                stats["wycofania_rollback"] += 1
            if any(kw in msg_lower for kw in ("sqlite", "sqlalchemy", "integrity", "database", "baza")):
                stats["bledy_bazy"] += 1

        stats["wpisy"].append(formatted)

    return stats


def build_report_text(nginx_access, nginx_error, app_stats, app_errors, report_time) -> str:
    lines: list[str] = []
    lines.append("=" * 78)
    lines.append(f"RAPORT ANALIZY LOGOW BLUE TEAM | {report_time}")
    lines.append("=" * 78)

    # 1. NGINX ACCESS
    files_str = ", ".join(nginx_access["wczytane_pliki"]) or "brak"
    lines.append(f"\n[1] WARSTWA BRZEGOWA (Nginx: {files_str})")
    lines.append(f"  Laczna liczba zapytan HTTP : {nginx_access['liczba_zapytan']}")
    if nginx_access["niesparsowane_linie"]:
        lines.append(f"  Niesparsowane linie        : {nginx_access['niesparsowane_linie']}")

    lines.append("\n  Rozklad kodow odpowiedzi HTTP:")
    for code in sorted(nginx_access["kody_statusu"].keys()):
        lines.append(f"    - HTTP {code}: {nginx_access['kody_statusu'][code]}")

    lines.append("\n  Unikalne adresy IP klientow:")
    for ip, count in nginx_access["unikalne_ip"].most_common():
        lines.append(f"    - {ip:<24} ({count} zapytan)")

    lines.append("\n  Wykryte User-Agenty:")
    for ua, count in nginx_access["user_agent"].most_common():
        lines.append(f"    - {ua:<32} ({count})")

    lines.append("\n  Najczesciej odpytywane endpointy (TOP 10):")
    for ep, count in nginx_access["endpointy"].most_common(10):
        lines.append(f"    - {ep:<44} ({count})")

    lines.append(f"\n  Zdarzenia bezpieczenstwa / odrzucone zapytania HTTP (lacznie {len(nginx_access['zdarzenia_bezpieczenstwa'])}, pogrupowane):")
    for ev in group_events(nginx_access["zdarzenia_bezpieczenstwa"]):
        lines.append(f"    ! {ev}")

    # 2. NGINX ERROR
    if nginx_error["liczba_wpisow"] > 0:
        err_files_str = ", ".join(nginx_error["wczytane_pliki"]) or "brak"
        lines.append("\n" + "-" * 78)
        lines.append(f"[2] BLEDY WARSTWY BRZEGOWEJ (Nginx: {err_files_str} | wpisow: {nginx_error['liczba_wpisow']})")
        lines.append(f"  - Blokady rate-limitera (429) : {nginx_error['blokady_rate_limit']}")
        lines.append(f"  - Za duzy payload (413)       : {nginx_error['za_duzy_payload']}")
        lines.append("  Ostatnie wpisy:")
        for ev in nginx_error["wpisy"][-10:]:
            lines.append(f"    ! {ev}")

    # 3. FASTAPI APP.LOG
    app_files_str = ", ".join(app_stats["wczytane_pliki"]) or "brak"
    lines.append("\n" + "-" * 78)
    lines.append(f"[3] WARSTWA APLIKACJI (FastAPI: {app_files_str})")
    lines.append(f"  Laczna liczba wpisow       : {app_stats['liczba_wpisow']}")
    lines.append(f"  Poziomy logow              : {dict(app_stats['poziomy'])}")

    if app_stats["uzycie_klucza_api"]:
        lines.append("\n  Wykryte uzycie kluczy API :")

        sorted_keys = sorted(
            app_stats["uzycie_klucza_api"].items(),
            key=lambda item: sum(item[1].values()),
            reverse=True,
        )

        for label, ip_count in sorted_keys:
            total = sum(ip_count.values())
            ips_str = ", ".join(f"{ip} ({cnt} razy)" for ip, cnt in ip_count.most_common())
            lines.append(f"    - {label:<22}: {total:<4} | IP: {ips_str}")

    lines.append(f"\n  Zdarzenia trybu serwisowego / technikow ({len(app_stats['zdarzenia_serwisowe'])}):")
    for ev in app_stats["zdarzenia_serwisowe"][-15:]:
        lines.append(f"    * {ev}")

    lines.append(f"\n  Zdarzenia autoryzacji i logowania (lacznie {len(app_stats['zdarzenia_autoryzacji'])}, pogrupowane):")
    for ev in group_events(app_stats["zdarzenia_autoryzacji"]):
        lines.append(f"    * {ev}")

    lines.append(f"\n  Ostrzezenia i bledy w app.log (lacznie {len(app_stats['ostrzezenia_bledy'])}, pogrupowane):")
    for ev in group_events(app_stats["ostrzezenia_bledy"]):
        lines.append(f"    ! {ev}")

    # 4. FASTAPI ERROR.LOG
    err_app_files_str = ", ".join(app_errors["wczytane_pliki"]) or "brak"
    lines.append("\n" + "-" * 78)
    lines.append(f"[4] BLEDY I WYJATKI APLIKACJI (FastAPI: {err_app_files_str})")
    lines.append(f"  Laczna liczba wpisow            : {app_errors['liczba_wpisow']}")
    lines.append(f"  Wykryte wycofania (db.rollback) : {app_errors['wycofania_rollback']}")
    lines.append(f"  Bledy bazy danych (SQLite/ORM)  : {app_errors['bledy_bazy']}")
    if app_errors["wpisy"]:
        lines.append("  Ostatnie wpisy (do 20 linii):")
        for ev in app_errors["wpisy"][-20:]:
            lines.append(f"    ! {ev}")

    lines.append("\n" + "=" * 78)
    return "\n".join(lines)


def export_to_pdf(report_text, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)

    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.add_page()
    pdf.set_font("Times", size=10)

    for line in report_text.splitlines():
        # Bezpieczna normalizacja do ASCII na wypadek nietypowych znakow w logach
        safe_line = line.encode("latin-1", errors="replace").decode("latin-1")

        if safe_line.startswith("[") and "] " in safe_line:
            pdf.set_text_color(15, 76, 129)
        elif safe_line.strip().startswith("!"):
            pdf.set_text_color(170, 30, 30)
        else:
            pdf.set_text_color(30, 30, 30)

        pdf.multi_cell(w=0, h=4.2, text=safe_line, new_x="LMARGIN", new_y="NEXT")

    pdf.output(str(output_path))


if __name__ == "__main__":
    now_dt = datetime.now(LOCAL_TZ)
    report_time = now_dt.strftime("%d-%m-%Y %H:%M:%S")

    nginx_access_data = analyze_nginx_access(NGINX_LOG_PATH)
    nginx_error_data = analyze_nginx_error(NGINX_ERROR_PATH)
    app_data = analyze_app_log(APP_LOG_PATH)
    app_error_data = analyze_app_error_log(APP_ERROR_PATH)

    report = build_report_text(nginx_access_data, nginx_error_data, app_data, app_error_data, report_time)
    print(report)

    odp = input("Czy chcesz wygenerowac raport w postaci pliku pdf? (T/N): ").upper()

    if odp == "T":
        pdf_filename = REPORTS_DIR / f"raport_blue_team_{now_dt.strftime('%Y-%m-%d_%H-%M-%S')}.pdf"
        export_to_pdf(report, pdf_filename)
        print(f"\n[OK] Wygenerowano raport PDF: {pdf_filename}")
        print(f"     Otworz na Ubuntu komenda: xdg-open {pdf_filename}")
    else:
        print("Koniec")