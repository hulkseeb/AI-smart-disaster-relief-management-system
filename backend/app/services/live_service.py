"""Real-time situation dashboard support (Feature 6): change detection, SSE stream and event timeline.

How it works
  * Every second each connected browser asks the shared ChangeFeed whether anything changed. The feed runs a handful
    of cheap aggregate queries at most once every 1.5 seconds, however many browsers are connected, and compares them with
    the previous result. Because it watches the database itself, changes made by ANY part of the app (or directly in
    phpMyAdmin) are noticed, so no other code needs to be edited.
  * When something changed, the server pushes a small `change` message such as {"seq": 7, "reasons": ["alerts", "deliveries"]}.
    It never contains row data. The browser then re-fetches /api/dashboard and /api/timeline, which apply the normal
    login and division-scope rules, so a coordinator can not receive another division's data through the stream.
  * A comment line is sent every 15 seconds so proxies do not close an idle connection, and the browser reconnects by itself.

The comparison and timeline-merging helpers are pure so they can be unit tested.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from collections import deque
from datetime import datetime

import pymysql

from ..db import query

# what to watch: name -> one aggregate query (any change in the numbers means something happened)
SOURCES = {
    "alerts": "SELECT COUNT(*) n, COALESCE(MAX(Alert_ID),0) m, COALESCE(SUM(Status='Open'),0) o, COALESCE(SUM(Status='Acknowledged'),0) a FROM alert",
    "reports": "SELECT COUNT(*) n, COALESCE(MAX(Report_ID),0) m, COALESCE(SUM(Status<>'Resolved'),0) o FROM emergency_report",
    "deliveries": "SELECT COUNT(*) n, COALESCE(SUM(Dis_Status='Delivered'),0) d, COALESCE(SUM(Dis_Status='In Transit'),0) t FROM relief_distribution",
    "coverage": "SELECT COALESCE(MAX(Coverage_ID),0) m FROM zone_coverage",
    "volunteers": "SELECT COALESCE(MAX(Assignment_ID),0) m, COALESCE(SUM(Status='Accepted'),0) a, COALESCE(SUM(Status='Completed'),0) c, "
                  "(SELECT COALESCE(SUM(Availability='Available'),0) FROM volunteer) av, "
                  "(SELECT COUNT(*) FROM volunteer_task) tn, (SELECT COALESCE(SUM(Status='Open'),0) FROM volunteer_task) tp FROM task_assignment",
    "stock": "SELECT COALESCE(SUM(Quantity),0) q FROM inventory",
    "shelters": "SELECT COALESCE(SUM(Current_Occupancy),0) o FROM shelter",
    "ledger": "SELECT COALESCE(MAX(Run_ID),0) m FROM ledger_verification_log",
}


def diff(old, new):
    """Names of the sources whose numbers changed. Pure."""
    return [k for k in new if old.get(k) != new[k]]


class ChangeFeed:
    """Shared, thread-safe change detector."""

    def __init__(self, min_interval=1.5, history=100):
        self.min_interval = min_interval
        self._lock = threading.Lock()
        self._prints = None
        self._checked = float("-inf")        # never checked yet
        self.seq = 0
        self._history = deque(maxlen=history)   # (seq, [reasons])

    def _fingerprint(self):
        out = {}
        for name, sql in SOURCES.items():
            try:
                row = query(sql)[0]
                out[name] = tuple(float(v) for v in row.values())
            except pymysql.err.ProgrammingError:
                continue   # a table that does not exist (for example before the Phase 3/4 migration) is simply not watched
        return out

    def refresh(self, force=False):
        with self._lock:
            now = time.monotonic()
            if not force and now - self._checked < self.min_interval:
                return
            self._checked = now
            current = self._fingerprint()
            if self._prints is not None:
                changed = diff(self._prints, current)
                if changed:
                    self.seq += 1
                    self._history.append((self.seq, changed))
            self._prints = current

    def since(self, last_seq):
        """(current_seq, merged reasons) for everything after last_seq."""
        with self._lock:
            if self.seq == last_seq:
                return self.seq, []
            reasons, oldest = [], self._history[0][0] if self._history else self.seq + 1
            if last_seq + 1 < oldest:
                reasons = ["all"]    # the browser was away for longer than the history: refresh everything
            for seq, why in self._history:
                if seq > last_seq:
                    reasons += [r for r in why if r not in reasons]
            return self.seq, reasons


FEED = ChangeFeed()


def sse(event, data, event_id=None):
    head = f"id: {event_id}\n" if event_id is not None else ""
    return f"{head}event: {event}\ndata: {json.dumps(data)}\n\n"


async def event_stream(is_disconnected, feed=FEED, poll_seconds=1.0, ping_every=15):
    """Async generator that produces the text/event-stream body. `is_disconnected` is an async callable."""
    if feed._prints is None:                    # very first connection: take the starting snapshot
        await asyncio.to_thread(feed.refresh, True)
    last = feed.seq
    yield "retry: 3000\n\n"
    yield sse("hello", {"seq": last, "server_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}, last)
    idle = 0
    while not await is_disconnected():
        try:
            await asyncio.to_thread(feed.refresh)
        except Exception:   # noqa: BLE001  (database briefly down: keep the connection and try again)
            pass
        seq, reasons = feed.since(last)
        if reasons:
            last, idle = seq, 0
            yield sse("change", {"seq": seq, "reasons": reasons}, seq)
        else:
            idle += 1
            if idle >= ping_every:
                idle = 0
                yield ": ping\n\n"
        await asyncio.sleep(poll_seconds)


# ---------------------------------------------------------------- timeline
def _t(v):
    return v.strftime("%Y-%m-%d %H:%M:%S") if isinstance(v, datetime) else (str(v) if v else None)


def merge_events(groups, limit):
    """Newest first, one list from many sources. Pure."""
    events = [e for g in groups for e in g if e.get("time")]
    events.sort(key=lambda e: (e["time"], e["key"]), reverse=True)
    return events[:limit]


def _scoped(scope, column="z.Division"):
    return (f" AND FIND_IN_SET({column},%s)", [scope]) if scope else ("", [])


def _safe(fn):
    try:
        return fn()
    except pymysql.err.ProgrammingError:
        return []   # table not installed yet


def timeline(scope=None, limit=40, include_ledger=False):
    n = max(10, min(int(limit), 100))
    frag, sp = _scoped(scope)

    def alerts():
        rows = query("""SELECT a.Alert_ID,a.Created_At,a.Alert_Type,a.Severity,a.Message,a.Status,a.Zone_ID,z.Zone_Name
                        FROM alert a LEFT JOIN zone z ON z.Zone_ID=a.Zone_ID WHERE 1=1""" + (frag if scope else "") +
                     " ORDER BY a.Created_At DESC, a.Alert_ID DESC LIMIT %s", tuple(sp + [n]))
        return [{"key": f"alert:{r['Alert_ID']}", "kind": "alert", "time": _t(r["Created_At"]), "severity": r["Severity"],
                 "title": r["Alert_Type"].replace("_", " ").capitalize(), "detail": r["Message"], "zone": r["Zone_Name"]} for r in rows]

    def reports():
        rows = query("""SELECT e.Report_ID,e.Created_At,e.Category,e.Urgency,e.People_Affected,e.Report_Text,e.Zone_ID,z.Zone_Name
                        FROM emergency_report e LEFT JOIN zone z ON z.Zone_ID=e.Zone_ID WHERE 1=1""" + (frag if scope else "") +
                     " ORDER BY e.Created_At DESC, e.Report_ID DESC LIMIT %s", tuple(sp + [n]))
        return [{"key": f"report:{r['Report_ID']}", "kind": "report", "time": _t(r["Created_At"]),
                 "severity": "Critical" if (r["Urgency"] or 0) >= 4 else "Warning" if (r["Urgency"] or 0) == 3 else "Info",
                 "title": f"Emergency report: {r['Category'] or 'Other'}",
                 "detail": ((r["Report_Text"] or "")[:110] + (f" ({r['People_Affected']} people)" if r["People_Affected"] else "")).strip(),
                 "zone": r["Zone_Name"]} for r in rows]

    def deliveries():
        rows = query("""SELECT d.Dis_ID,d.Dis_Status,d.Quantity,r.Resource_Name,r.Unit,z.Zone_Name,o.Organization_Name,d.Confirmed_By,
                               COALESCE(d.Confirmed_At,d.Delivered_At) AS t FROM relief_distribution d
                        JOIN zone z ON z.Zone_ID=d.Zone_ID JOIN resource r ON r.Resource_ID=d.Resource_ID
                        LEFT JOIN organization o ON o.Organization_ID=d.Organization_ID
                        WHERE d.Dis_Status IN ('Delivered','In Transit')""" + frag +
                     " ORDER BY t DESC, d.Dis_ID DESC LIMIT %s", tuple(sp + [n]))
        out = []
        for r in rows:
            done = r["Dis_Status"] == "Delivered"
            what = f"{int(r['Quantity']):,} {r['Unit'] or ''} {r['Resource_Name']}".replace("  ", " ")
            out.append({"key": f"{'delivery' if done else 'dispatch'}:{r['Dis_ID']}", "kind": "delivery" if done else "dispatch",
                        "time": _t(r["t"]), "severity": "Info",
                        "title": "Delivery confirmed" if done else "Shipment dispatched",
                        "detail": f"{what} to {r['Zone_Name']}" + (f", received by {r['Confirmed_By']}" if done and r["Confirmed_By"] else
                                                                   f" from {r['Organization_Name']}" if r["Organization_Name"] else ""),
                        "zone": r["Zone_Name"]})
        return out

    def volunteers():
        rows = query("""SELECT a.Assignment_ID,a.Assigned_At,a.Status,v.Full_Name,t.Title,z.Zone_Name FROM task_assignment a
                        JOIN volunteer v ON v.Volunteer_ID=a.Volunteer_ID JOIN volunteer_task t ON t.Task_ID=a.Task_ID
                        JOIN zone z ON z.Zone_ID=t.Zone_ID WHERE a.Status IN ('Accepted','Completed')""" + frag +
                     " ORDER BY a.Assigned_At DESC, a.Assignment_ID DESC LIMIT %s", tuple(sp + [n]))
        return [{"key": f"volunteer:{r['Assignment_ID']}", "kind": "volunteer", "time": _t(r["Assigned_At"]), "severity": "Info",
                 "title": "Volunteer assigned" if r["Status"] == "Accepted" else "Volunteer task completed",
                 "detail": f"{r['Full_Name']}: {r['Title']}", "zone": r["Zone_Name"]} for r in rows]

    def coverage():
        rows = query("""SELECT c.Computed_At,COUNT(*) n,SUM(c.Alert_Level='Critical') crit,SUM(c.Alert_Level='Watch') watch
                        FROM zone_coverage c JOIN zone z ON z.Zone_ID=c.Zone_ID WHERE 1=1""" + frag +
                     " GROUP BY c.Computed_At ORDER BY c.Computed_At DESC LIMIT 5", tuple(sp))
        return [{"key": f"coverage:{_t(r['Computed_At'])}", "kind": "coverage", "time": _t(r["Computed_At"]),
                 "severity": "Critical" if r["crit"] else "Info", "title": "Coverage recalculated",
                 "detail": f"{r['n']} zones scored: {int(r['crit'])} critical, {int(r['watch'])} watch", "zone": None} for r in rows]

    def ledger():
        rows = query("SELECT Run_ID,Run_At,Is_Valid,Summary FROM ledger_verification_log ORDER BY Run_ID DESC LIMIT 5")
        return [{"key": f"ledger:{r['Run_ID']}", "kind": "ledger", "time": _t(r["Run_At"]), "severity": "Info" if r["Is_Valid"] else "Critical",
                 "title": "Ledger verified" if r["Is_Valid"] else "Ledger integrity problem", "detail": r["Summary"], "zone": None} for r in rows]

    groups = [_safe(alerts), _safe(reports), _safe(deliveries), _safe(volunteers), _safe(coverage)]
    if include_ledger and not scope:
        groups.append(_safe(ledger))
    return merge_events(groups, n)
