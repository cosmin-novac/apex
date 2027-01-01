"""Counts who uses which page, without cookies and without keeping an IP address.

The browser reports a page key when a page is opened, and again the first
time somebody operates something on it (assets/visit_counter.js). Each
visitor counts once per day and page. A finished Trade Republic sync is
counted by the server itself (sync_reporter).

To tell visitors apart within a day, the server hashes IP address and browser
with a random salt that belongs to that day. Once the day is over, the day's
hashes and the salt are deleted and only the totals stay. So nobody can be
followed from one day to the next, and a sum over several days counts a person
once for each day they came.

Files in the stats directory:
  2026-12-26.salt   random bytes, today only
  2026-12-26.log    "<visitor> <page> <event>" per line, today only
  totals.json       {"2026-12-25": {"visits": 3, "used": 1, "syncs": 1,
                     "pages": {"compare": [2, 1]}}}
"""

import hashlib
import json
import logging
import os
import re
import threading
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import has_request_context, request

log = logging.getLogger(__name__)

# The keys of main._PAGES that are counted. The legal pages are not.
PAGES = ("home", "compare", "psim", "backtesting", "realcost", "buyrent",
         "ranks", "riskbands")
# What a browser may report.
EVENTS = ("open", "use")

# A flood of made-up visitors stops here instead of filling the disk.
MAX_LINES_PER_DAY = 50_000

_TZ = ZoneInfo("Europe/Berlin")
_BOTS = re.compile(r"bot|crawl|spider|slurp|preview|headless|lighthouse|monitor"
                   r"|python|curl|wget", re.I)
_LOCK = threading.Lock()
# Lines already in today's log, so a repeat costs no disk access.
_seen = {"path": None, "lines": set()}


def stats_dir() -> Path:
    configured = os.environ.get("APEX_STATS_DIR")
    if configured:
        return Path(configured)
    if os.environ.get("WEBSITE_SITE_NAME"):
        # Azure App Service keeps /home across restarts and deployments. The
        # process's own home directory is not kept.
        return Path("/home/apex_stats")
    return Path.home() / ".apex" / "stats"


def today() -> str:
    return datetime.now(_TZ).date().isoformat()


def _salt(directory: Path, day: str) -> bytes:
    path = directory / f"{day}.salt"
    try:
        with open(path, "xb") as fh:
            fh.write(os.urandom(16))
    except FileExistsError:
        pass
    return path.read_bytes()


def _read_lines(path: Path) -> set:
    try:
        return set(path.read_text(encoding="utf-8").splitlines())
    except FileNotFoundError:
        return set()


def _summarise(lines) -> dict:
    visitors, users, syncers, pages = set(), set(), set(), {}
    for line in lines:
        parts = line.split(" ")
        if len(parts) != 3 or parts[1] not in PAGES:
            continue
        visitor, page, event = parts
        if event == "sync":
            syncers.add(visitor)
            users.add(visitor)
            continue
        if event not in EVENTS:
            continue
        visitors.add(visitor)
        if event == "use" and page != "home":
            # A click on the home page only leads to another page.
            users.add(visitor)
        pages.setdefault(page, [set(), set()])[EVENTS.index(event)].add(visitor)
    return {"visits": len(visitors), "used": len(users), "syncs": len(syncers),
            "pages": {page: [len(opened | used), len(used)]
                      for page, (opened, used) in pages.items()}}


def _load_totals(directory: Path) -> dict:
    try:
        return json.loads((directory / "totals.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def _close_finished_days(directory: Path, day: str) -> None:
    """Turn every finished day into totals, then delete its log and salt."""
    logs = [p for p in directory.glob("*.log") if p.stem < day]
    if logs:
        totals = _load_totals(directory)
        for path in logs:
            totals[path.stem] = _summarise(_read_lines(path))
        tmp = directory / "totals.json.tmp"
        tmp.write_text(json.dumps(totals, sort_keys=True), encoding="utf-8")
        os.replace(tmp, directory / "totals.json")
        for path in logs:
            path.unlink(missing_ok=True)
    for path in directory.glob("*.salt"):
        if path.stem < day:
            path.unlink(missing_ok=True)


def used(day_totals: dict) -> int:
    """How many people used Apex that day, out of one entry of daily_totals().

    Days closed before this number existed only have it per page. Somebody who
    used two pages is in there twice, so the highest page is what is certain.
    """
    if "used" in day_totals:
        return day_totals["used"]
    return max((counts[1] for page, counts in day_totals.get("pages", {}).items()
                if page != "home"), default=0)


def record(page: str, event: str, ip: str, user_agent: str) -> bool:
    """Count one report from a browser. False if it is not a countable one."""
    if page not in PAGES or event not in EVENTS:
        return False
    return _count(page, event, ip, user_agent)


def client_ip() -> str:
    """The visitor's address in the current request."""
    # Azure's front end puts the visitor's address first. Entries can carry a
    # port that changes with every connection, so IPv4 ports are cut off.
    first = (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
    ip = first or request.remote_addr or ""
    if ip.startswith("["):
        return ip[1:].split("]")[0]
    return ip.split(":")[0] if ip.count(":") == 1 else ip


def sync_reporter():
    """A function that counts the current visitor as somebody who synced.

    Made while the visitor's request is there, called once the sync in the
    background has worked. It only counts somebody whose browser reported an
    opened page today, which keeps the operator's own browser out.
    """
    if not has_request_context():
        return lambda: None
    ip, user_agent = client_ip(), request.headers.get("User-Agent", "")

    def report():
        try:
            _count("compare", "sync", ip, user_agent, only_known=True)
        except (OSError, ValueError) as exc:
            log.warning("Sync not counted: %s", exc)
    return report


def _count(page: str, event: str, ip: str, user_agent: str,
           only_known: bool = False) -> bool:
    if not user_agent or _BOTS.search(user_agent):
        return False
    with _LOCK:
        day, directory = today(), stats_dir()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{day}.log"
        if _seen["path"] != path:
            _close_finished_days(directory, day)
            _seen.update(path=path, lines=_read_lines(path))
        visitor = hashlib.blake2s(f"{ip}\n{user_agent}".encode("utf-8", "replace"),
                                  key=_salt(directory, day), digest_size=8).hexdigest()
        line = f"{visitor} {page} {event}"
        if line in _seen["lines"]:
            return True
        if only_known and not any(seen.startswith(visitor + " ") for seen in _seen["lines"]):
            return False
        if len(_seen["lines"]) >= MAX_LINES_PER_DAY:
            return False
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        _seen["lines"].add(line)
    return True


def daily_totals() -> dict:
    """Totals per day, oldest first, today included once somebody came."""
    with _LOCK:
        day, directory = today(), stats_dir()
        if not directory.is_dir():
            return {}
        _close_finished_days(directory, day)
        totals = _load_totals(directory)
        lines = _read_lines(directory / f"{day}.log")
        if lines:
            totals[day] = _summarise(lines)
    return dict(sorted(totals.items()))
