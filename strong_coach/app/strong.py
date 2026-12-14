"""Strong CSV and shared-text handling.

Strong's export and import use the same CSV layout:
Date,Timezone,Workout,Workout Duration (s),Group,Exercise,Set,Weight (kg),Reps,
RPE,Distance (m),Duration (s),Rest Timer (s),Workout Notes,Exercise Notes

Files must be UTF-8 without a BOM (a BOM breaks the Date column) and use
Windows line endings, like Strong's own export.
"""
import csv
import io
import re
from datetime import datetime
from zoneinfo import ZoneInfo

COLUMNS = [
    "Date", "Timezone", "Workout", "Workout Duration (s)", "Group", "Exercise",
    "Set", "Weight (kg)", "Reps", "RPE", "Distance (m)", "Duration (s)",
    "Rest Timer (s)", "Workout Notes", "Exercise Notes",
]
DATE_FMT = "%Y-%m-%d %H:%M:%S"
MAX_SANE_DURATION = 6 * 3600  # longer means the workout was never finished


def tz_label(tz_name, when=None):
    """'Asia/Jerusalem (+02:00)' as Strong writes it."""
    tz = ZoneInfo(tz_name)
    when = when or datetime.now(tz)
    off = when.astimezone(tz).strftime("%z")
    return f"{tz_name} ({off[:3]}:{off[3:]})"


# ---------- reading ----------

def read_csv_text(text):
    text = text.lstrip("﻿")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    missing = [c for c in ("Date", "Workout", "Exercise", "Set") if c not in (reader.fieldnames or [])]
    if missing:
        raise ValueError("Not a Strong CSV: missing column(s) " + ", ".join(missing))
    rows = []
    for r in reader:
        if not r.get("Date"):
            continue
        rows.append({c: (r.get(c) or "").strip() if c != "Exercise Notes" and c != "Workout Notes"
                     else (r.get(c) or "") for c in COLUMNS})
    return rows


def workout_key(row):
    # match to the minute: shared text has no seconds
    return row["Date"][:16]


def merge(existing, incoming):
    """Replace whole workouts that share a start minute; keep others.

    A workout that came from a CSV is not replaced by one from shared text,
    since the CSV has more detail (rest times, duration)."""
    incoming_keys = {}
    for r in incoming:
        incoming_keys.setdefault(workout_key(r), r.get("_source", "csv"))
    existing_src = {}
    for r in existing:
        existing_src.setdefault(workout_key(r), r.get("_source", "csv"))
    keep_existing = []
    skip_incoming = set()
    for r in existing:
        k = workout_key(r)
        if k in incoming_keys and not (existing_src[k] == "csv" and incoming_keys[k] == "text"):
            continue  # replaced
        if k in incoming_keys:
            skip_incoming.add(k)
        keep_existing.append(r)
    added = [r for r in incoming if workout_key(r) not in skip_incoming]
    merged = keep_existing + added
    merged.sort(key=lambda r: r["Date"])
    return merged


def group_workouts(rows):
    workouts = []
    index = {}
    for r in rows:
        k = workout_key(r)
        if k not in index:
            index[k] = len(workouts)
            workouts.append({"date": r["Date"], "name": r["Workout"],
                             "duration": r["Workout Duration (s)"],
                             "notes": r["Workout Notes"], "exercises": []})
        w = workouts[index[k]]
        if not w["exercises"] or w["exercises"][-1]["name"] != r["Exercise"]:
            w["exercises"].append({"name": r["Exercise"], "notes": r["Exercise Notes"],
                                   "rest": r["Rest Timer (s)"], "sets": []})
        w["exercises"][-1]["sets"].append({k2: r[k2] for k2 in (
            "Set", "Weight (kg)", "Reps", "RPE", "Distance (m)", "Duration (s)")})
    return workouts


def _num(s):
    try:
        f = float(s)
        return str(int(f)) if f == int(f) else str(f)
    except (TypeError, ValueError):
        return ""


def describe_workout(w):
    """Compact text of one workout for the model."""
    lines = [f"{w['date'][:16]}  {w['name']}"]
    try:
        d = int(float(w["duration"]))
        if 0 < d <= MAX_SANE_DURATION:
            lines[0] += f"  ({d // 60} min)"
    except (TypeError, ValueError):
        pass
    if w["notes"].strip():
        lines.append(f"  note: {w['notes'].strip()}")
    for ex in w["exercises"]:
        head = f"  {ex['name']}"
        if ex["notes"].strip():
            head += "  [" + " / ".join(x.strip() for x in ex["notes"].splitlines() if x.strip()) + "]"
        if ex["rest"]:
            head += f"  rest {ex['rest']}s"
        lines.append(head)
        parts = []
        for s in ex["sets"]:
            t = s["Set"]
            label = {"W": "W", "F": "F", "D": "D"}.get(t, "")
            bits = []
            if _num(s["Weight (kg)"]) and _num(s["Weight (kg)"]) != "0":
                bits.append(f"{_num(s['Weight (kg)'])}kg")
            if _num(s["Reps"]):
                bits.append(f"x{_num(s['Reps'])}")
            if _num(s["Distance (m)"]):
                bits.append(f"{_num(s['Distance (m)'])}m")
            if _num(s["Duration (s)"]):
                bits.append(f"{_num(s['Duration (s)'])}s")
            if _num(s["RPE"]):
                bits.append(f"@RPE{_num(s['RPE'])}")
            txt = "".join(bits) or "bodyweight"
            if "kg" not in txt and _num(s["Reps"]):
                txt = "BW" + txt
            parts.append((label + ":" if label else "") + txt)
        lines.append("    " + ", ".join(parts))
    return "\n".join(lines)


# ---------- shared text ----------

SET_RE = re.compile(
    r"^(?:(?P<kind>[WFD])|Set\s+(?P<num>\d+))\s*:\s*(?P<body>.+)$", re.I)
WEIGHT_RE = re.compile(r"(?P<sign>[+-])?\s*(?P<w>\d+(?:[.,]\d+)?)\s*(?P<unit>kg|lb)s?\b", re.I)
REPS_RE = re.compile(r"(?P<r>\d+)\s*reps?\b", re.I)
DIST_RE = re.compile(r"(?P<d>\d+(?:[.,]\d+)?)\s*(?P<unit>km|m|mi)\b(?!in)", re.I)
TIME_RE = re.compile(r"(?:(?P<h>\d+):)?(?P<m>\d{1,2}):(?P<s>\d{2})")
RPE_RE = re.compile(r"@\s*(?P<rpe>\d+(?:[.,]\d+)?)")
DATE_LINE_RE = re.compile(r"^\w+,\s+(?P<d>\w+ \d{1,2}, \d{4}) at (?P<t>\d{1,2}:\d{2})(?:\s*(?P<ampm>[AP]M))?$", re.I)


def looks_like_shared_workout(text):
    return bool(text) and ("link.strong.app" in text or len(re.findall(r"^Set \d+:", text, re.M)) >= 2)


def parse_shared_text(text, tz_name):
    lines = [l.rstrip() for l in text.replace("\r\n", "\n").split("\n")]
    while lines and not lines[0].strip():
        lines.pop(0)
    if len(lines) < 3:
        raise ValueError("Shared workout is too short")
    name = lines[0].strip()
    m = DATE_LINE_RE.match(lines[1].strip())
    if not m:
        raise ValueError(f"Can't read the date line: {lines[1]!r}")
    t = m.group("t") + (" " + m.group("ampm").upper() if m.group("ampm") else "")
    fmt = "%B %d, %Y %I:%M %p" if m.group("ampm") else "%B %d, %Y %H:%M"
    start = datetime.strptime(f"{m.group('d')} {t}", fmt).replace(tzinfo=ZoneInfo(tz_name))
    date_s = start.strftime(DATE_FMT)
    tzl = tz_label(tz_name, start)

    rows = []
    workout_notes = []
    blocks, cur = [], []
    for l in lines[2:]:
        if l.strip().startswith("http"):
            continue
        if not l.strip():
            if cur:
                blocks.append(cur)
                cur = []
        else:
            cur.append(l.strip())
    if cur:
        blocks.append(cur)

    for b in blocks:
        if not any(SET_RE.match(x) for x in b):
            workout_notes.extend(b)
            continue
        ex_name = b[0]
        notes, sets = [], []
        for x in b[1:]:
            sm = SET_RE.match(x)
            if sm:
                sets.append(sm)
            else:
                notes.append(x)
        for sm in sets:
            body = sm.group("body")
            weight = ""
            wm = WEIGHT_RE.search(body)
            if wm:
                w = float(wm.group("w").replace(",", "."))
                if wm.group("unit").lower() == "lb":
                    w = round(w * 0.45359237, 2)
                if wm.group("sign") == "-":
                    w = -w
                weight = _num(w)
            reps = ""
            rm = REPS_RE.search(body)
            if rm:
                reps = rm.group("r")
            dist = ""
            dm = DIST_RE.search(body) if not wm else None
            if dm:
                d = float(dm.group("d").replace(",", "."))
                d *= {"km": 1000, "mi": 1609.344}.get(dm.group("unit").lower(), 1)
                dist = _num(round(d))
            dur = ""
            tm = TIME_RE.search(body)
            if tm:
                dur = str(int(tm.group("h") or 0) * 3600 + int(tm.group("m")) * 60 + int(tm.group("s")))
            rpe = ""
            pm = RPE_RE.search(body)
            if pm:
                rpe = _num(pm.group("rpe").replace(",", "."))
            if weight == "" and reps:
                weight = "0"
            rows.append({
                "Date": date_s, "Timezone": tzl, "Workout": name,
                "Workout Duration (s)": "", "Group": "", "Exercise": ex_name,
                "Set": (sm.group("kind") or sm.group("num")).upper(),
                "Weight (kg)": weight, "Reps": reps, "RPE": rpe,
                "Distance (m)": dist, "Duration (s)": dur, "Rest Timer (s)": "",
                "Workout Notes": "", "Exercise Notes": "\n".join(notes),
                "_source": "text",
            })
    if not rows:
        raise ValueError("No sets found in the shared workout")
    if workout_notes:
        for r in rows:
            r["Workout Notes"] = "\n".join(workout_notes)
    return rows


# ---------- writing ----------

def to_csv(rows):
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=COLUMNS, extrasaction="ignore",
                       lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    w.writeheader()
    for r in rows:
        w.writerow({c: (r.get(c, "") or "").replace("\r\n", "\n") for c in COLUMNS})
    return out.getvalue()


def plan_to_rows(plan, tz_name, when=None):
    """Turn the model's JSON plan into Strong CSV rows dated `when` (default now)."""
    tz = ZoneInfo(tz_name)
    when = (when or datetime.now(tz)).replace(second=0, microsecond=0)
    date_s = when.strftime(DATE_FMT)
    tzl = tz_label(tz_name, when)
    name = str(plan.get("name") or "Planned Workout").strip()[:60]
    wnotes = str(plan.get("notes") or "").strip()
    rows, total = [], 0
    exercises = plan.get("exercises") or []
    if not exercises:
        raise ValueError("The plan has no exercises")
    for ex in exercises:
        ex_name = str(ex.get("name") or "").strip()
        if not ex_name:
            continue
        rest = ex.get("rest_seconds")
        rest = str(int(rest)) if isinstance(rest, (int, float)) and rest >= 0 else "120"
        group = str(ex.get("superset") or "").strip()[:1].upper()
        notes = str(ex.get("notes") or "").strip()
        n = 0
        for s in ex.get("sets") or []:
            kind = str(s.get("type") or "normal").lower()
            if kind.startswith("w"):
                label = "W"
            elif kind.startswith("f"):
                label = "F"
            elif kind.startswith("d"):
                label = "D"
            else:
                n += 1
                label = str(n)
            weight = s.get("weight_kg")
            weight = _num(weight) if isinstance(weight, (int, float)) and weight >= 0 else ""
            reps = s.get("reps")
            reps = str(int(reps)) if isinstance(reps, (int, float)) and reps > 0 else ""
            dist = s.get("distance_m")
            dist = _num(dist) if isinstance(dist, (int, float)) and dist > 0 else ""
            dur = s.get("duration_s")
            dur = str(int(dur)) if isinstance(dur, (int, float)) and dur > 0 else ""
            if weight == "" and reps:
                weight = "0"
            total += int(rest) + 45
            rows.append({
                "Date": date_s, "Timezone": tzl, "Workout": name,
                "Workout Duration (s)": "", "Group": group, "Exercise": ex_name,
                "Set": label, "Weight (kg)": weight, "Reps": reps, "RPE": "",
                "Distance (m)": dist, "Duration (s)": dur, "Rest Timer (s)": rest,
                "Workout Notes": wnotes, "Exercise Notes": notes,
            })
    if not rows:
        raise ValueError("The plan has no sets")
    for r in rows:
        r["Workout Duration (s)"] = str(total)
    return rows


# ---------- per-exercise stats ----------

def _f(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def e1rm(weight, reps):
    """Epley estimate; None for bodyweight-only or reps > 15 (unreliable)."""
    if not weight or not reps or reps > 15:
        return None
    return weight * (1 + reps / 30) if reps > 1 else weight


def exercise_stats(rows, today=None):
    """One summary per exercise across the whole history, most recent first."""
    today = today or datetime.now()
    by_ex = {}
    for w in group_workouts(rows):
        for ex in w["exercises"]:
            work = [s for s in ex["sets"] if s["Set"] != "W"]
            best_e1, top_w, top_reps, vol = None, None, 0, 0.0
            for s in work:
                wt, rp = _f(s["Weight (kg)"]), _f(s["Reps"])
                if rp:
                    top_reps = max(top_reps, int(rp))
                if wt and rp:
                    vol += wt * rp
                    top_w = max(top_w or 0, wt)
                    e = e1rm(wt, rp)
                    if e and (best_e1 is None or e > best_e1):
                        best_e1 = e
            by_ex.setdefault(ex["name"], []).append({
                "date": w["date"][:10], "sets": len(work), "top_weight": top_w,
                "top_reps": top_reps, "e1rm": best_e1, "volume": vol,
                "failure_sets": sum(1 for s in work if s["Set"] == "F"),
            })
    out = []
    for name, sessions in by_ex.items():
        first, last = sessions[0], sessions[-1]
        e1s = [s["e1rm"] for s in sessions if s["e1rm"]]
        try:
            days = (today.date() - datetime.strptime(last["date"], "%Y-%m-%d").date()).days
        except ValueError:
            days = None
        out.append({
            "name": name, "sessions": len(sessions), "first": first["date"], "last": last["date"],
            "days_since": days,
            "first_e1rm": round(first["e1rm"], 1) if first["e1rm"] else None,
            "last_e1rm": round(last["e1rm"], 1) if last["e1rm"] else None,
            "best_e1rm": round(max(e1s), 1) if e1s else None,
            "last_top_weight": last["top_weight"], "last_top_reps": last["top_reps"],
            "last_failure_sets": last["failure_sets"],
        })
    out.sort(key=lambda x: x["last"], reverse=True)
    return out


def describe_stats(stats):
    lines = []
    for s in stats:
        bits = [f"{s['sessions']} session{'s' if s['sessions'] != 1 else ''}",
                f"last {s['last']}" + (f" ({s['days_since']} days ago)" if s["days_since"] is not None else "")]
        if s["best_e1rm"]:
            trend = f"e1RM {s['first_e1rm'] or '-'} -> {s['last_e1rm'] or '-'} kg (best {s['best_e1rm']})"
            bits.append(trend)
        elif s["last_top_reps"]:
            bits.append(f"bodyweight, best {s['last_top_reps']} reps last time")
        if s["last_failure_sets"]:
            bits.append(f"{s['last_failure_sets']} set(s) to failure last time")
        lines.append(f"- {s['name']}: " + "; ".join(bits))
    return "\n".join(lines)
