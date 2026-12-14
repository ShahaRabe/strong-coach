"""Strong Coach: Home Assistant add-on web app and share listener."""
import asyncio
import json
import logging
import os
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import aiohttp
from aiohttp import web

import strong

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("strong_coach")

DATA = Path(os.environ.get("STRONG_DATA", "/data"))
HISTORY = DATA / "history.json"
LAST_PLAN = DATA / "last_plan.json"
SETTINGS = DATA / "settings.json"
HERE = Path(__file__).parent
TOKEN = os.environ.get("SUPERVISOR_TOKEN", "")
CORE = os.environ.get("CORE_URL", "http://supervisor/core")
PORT = int(os.environ.get("PORT", "8099"))


def options():
    try:
        o = json.loads((DATA / "options.json").read_text())
    except (OSError, ValueError):
        o = {}
    o.setdefault("agent_id", "conversation.claude")
    o.setdefault("timezone", "Asia/Jerusalem")
    o.setdefault("history_workouts", 0)
    return o


def load_settings():
    try:
        return json.loads(SETTINGS.read_text())
    except (OSError, ValueError):
        return {}


def save_settings(d):
    DATA.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(d, ensure_ascii=False))


GYMS = {
    "work": ("the work gym, a fully equipped modern commercial gym. Assume any machine, cable station, "
             "rack, barbell, dumbbell or other equipment you want is available."),
    "home": "the home gym. ONLY this equipment is available:\n{equipment}\n"
            "Use nothing else. Where a usual exercise needs missing equipment, substitute one that this "
            "equipment allows and keep its Strong name exact. Machine settings and loads logged at the work "
            "gym may not carry over to home equipment, so choose loads with that in mind.",
    "away": ("an away location with NO equipment at all: no weights, bands, bars, benches or machines. "
             "Plan a bodyweight-only workout that needs nothing but the floor (a wall, chair or bed edge "
             "is fine). Use Strong's bodyweight exercises (for example Push Up, Squat (Bodyweight), "
             "Lunge (Bodyweight), Plank, Glute Bridge, Burpee) with exact Strong names, give weight_kg 0, "
             "and progress with reps, tempo, harder variations or short rests instead of load. "
             "Use duration_s instead of reps for timed holds like planks."),
}


def gym_text(gym):
    if gym not in GYMS:
        return ""
    if gym == "home":
        eq = (load_settings().get("home_equipment") or "").strip()
        if not eq:
            raise ValueError("Add your home gym equipment first (under Home gym equipment).")
        return "Today's session is at " + GYMS["home"].format(equipment=eq) + "\n"
    return "Today's session is at " + GYMS[gym] + "\n"


def load_history():
    try:
        return json.loads(HISTORY.read_text())
    except (OSError, ValueError):
        return []


def save_history(rows):
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = HISTORY.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows, ensure_ascii=False))
    tmp.replace(HISTORY)


_lock = asyncio.Lock()


async def add_rows(incoming):
    async with _lock:
        before = {strong.workout_key(r) for r in load_history()}
        merged = strong.merge(load_history(), incoming)
        save_history(merged)
        after = {strong.workout_key(r) for r in merged}
        new_keys = {strong.workout_key(r) for r in incoming}
        return {"workouts_in_file": len(new_keys),
                "new": len(after - before),
                "total": len(after)}


# ---------- Home Assistant API ----------

def _headers():
    return {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}


async def ha_post(session, path, payload, timeout=30):
    async with session.post(f"{CORE}/api/{path}", json=payload, headers=_headers(),
                            timeout=aiohttp.ClientTimeout(total=timeout)) as r:
        body = await r.text()
        if r.status >= 400:
            raise RuntimeError(f"Home Assistant returned {r.status}: {body[:300]}")
        return json.loads(body) if body else {}


async def notify(session, title, message):
    try:
        await ha_post(session, "services/persistent_notification/create",
                      {"title": title, "message": message, "notification_id": "strong_coach"})
    except Exception as e:  # noqa: BLE001
        log.warning("notification failed: %s", e)


async def handle_share(session, ev):
    """Every text shared to Home Assistant is treated as a Strong workout."""
    parts = [str(ev.get(k) or "") for k in ("subject", "text", "url")]
    log.info("share received from %s: %s", ev.get("caller") or "unknown app",
             ", ".join(f"{k}={len(v)} chars" for k, v in zip(("subject", "text", "url"), parts)))
    text = parts[1] or parts[0]
    # some apps put the body in subject and the link in url; keep both
    if parts[0] and parts[1] and not parts[1].startswith(parts[0].strip()[:20]):
        text = parts[0] + "\n" + parts[1]
    if not text.strip():
        await notify(session, "Strong Coach", "A share arrived without any text, so there was no workout to add.")
        return
    try:
        rows = strong.parse_shared_text(text, options()["timezone"])
        res = await add_rows(rows)
        await notify(session, "Strong Coach",
                     f"Added **{rows[0]['Workout']}** ({rows[0]['Date'][:16]}), "
                     f"{len({r['Exercise'] for r in rows})} exercises. "
                     f"{res['total']} workouts in history.")
        log.info("added shared workout %s %s", rows[0]["Workout"], rows[0]["Date"][:16])
    except Exception as e:  # noqa: BLE001
        log.warning("shared text is not a workout: %s", e)
        await notify(session, "Strong Coach",
                     f"Couldn't read the shared text as a Strong workout: {e}")


async def share_listener(app):
    """Listen for Android 'share to Home Assistant' events with a Strong workout."""
    url = CORE.replace("http", "ws", 1) + "/websocket"
    session = app["session"]
    while True:
        try:
            async with session.ws_connect(url, heartbeat=30) as ws:
                await ws.receive_json()  # auth_required
                await ws.send_json({"type": "auth", "access_token": TOKEN})
                msg = await ws.receive_json()
                if msg.get("type") != "auth_ok":
                    raise RuntimeError(f"websocket auth failed: {msg}")
                await ws.send_json({"id": 1, "type": "subscribe_events",
                                    "event_type": "mobile_app.share"})
                log.info("listening for shared workouts")
                async for m in ws:
                    if m.type != aiohttp.WSMsgType.TEXT:
                        continue
                    data = json.loads(m.data)
                    if data.get("type") != "event":
                        continue
                    ev = data["event"].get("data", {})
                    await handle_share(session, ev)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("share listener reconnecting: %s", e)
        await asyncio.sleep(10)


# ---------- planning ----------

PROMPT = """You are a strength coach reviewing someone's full training log from the Strong app and planning their next gym session.
Do not control any devices; just answer with JSON.

Today is {today}.
{gym}{request}
Per-exercise summary over the whole history (e1RM = estimated one-rep max from the best working set,
first -> last session; for weighted bodyweight moves like Back Extension it is the added weight only):
{stats}

Workout log, oldest first (W = warm-up set, F = to failure, D = drop set, BW = bodyweight;
text in [brackets] is the lifter's own note, often a machine setting):

{history}

Step 1, analysis: review EVERY exercise in the summary above, one entry each, none skipped. For each, judge
the trend (improving, flat, declining, stale = not done for a long time, or new = too little data) and give
one concrete takeaway (e.g. "add 2.5 kg", "stuck at 40 kg x5, try 3x8 at 35", "bring back, start lighter").
Step 2, plan ONE workout for today using that analysis: add load or reps where sessions went well, hold or
reduce where reps dropped or sets were to failure, balance muscle groups against what was trained recently,
and consider bringing back stale exercises. Reuse exact exercise names from the log (Strong matches names
exactly) and keep machine-setting notes for exercises you reuse.

Reply with ONLY a JSON object, no other text:
{{"analysis": "3-5 sentences on overall progress and why this plan",
  "exercise_analysis": [
    {{"name": "Exact exercise name", "trend": "improving|flat|declining|stale|new", "takeaway": "one short sentence"}}
  ],
  "name": "short workout name",
  "notes": "optional workout note",
  "exercises": [
    {{"name": "Exact Strong exercise name", "notes": "machine setting or cue, may be empty",
      "rest_seconds": 120, "superset": "",
      "sets": [{{"type": "warmup|normal|failure|drop", "weight_kg": 40, "reps": 8}}]}}
  ]}}"""


def extract_json(text):
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if fence:
        text = fence.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("Claude didn't return a plan. Reply started with: " + text[:200])
    return json.loads(text[start:end + 1])


async def make_plan(session, request_text, gym=""):
    o = options()
    rows = load_history()
    if not rows:
        raise ValueError("No workouts yet. Upload your Strong export first.")
    workouts = strong.group_workouts(rows)
    limit = int(o["history_workouts"])
    if limit > 0:
        workouts = workouts[-limit:]
    history = "\n\n".join(strong.describe_workout(w) for w in workouts)
    exercises = sorted({r["Exercise"] for r in rows})
    now = datetime.now(ZoneInfo(o["timezone"]))
    stats = strong.exercise_stats(rows, now.replace(tzinfo=None))
    prompt = PROMPT.format(
        today=now.strftime("%A, %d %B %Y"), gym=gym_text(gym),
        request=f"The lifter asks: {request_text.strip()}\n" if request_text.strip() else "",
        history=history, stats=strong.describe_stats(stats))
    res = await ha_post(session, "conversation/process",
                        {"text": prompt, "agent_id": o["agent_id"], "language": "en"}, timeout=240)
    speech = (((res.get("response") or {}).get("speech") or {}).get("plain") or {}).get("speech", "")
    if (res.get("response") or {}).get("response_type") == "error":
        raise RuntimeError("The conversation agent returned an error: " + speech[:300])
    plan = extract_json(speech)
    csv_rows = strong.plan_to_rows(plan, o["timezone"], now)
    unknown = sorted({r["Exercise"] for r in csv_rows} - set(exercises))
    # keep the model's per-exercise notes, but make sure every exercise is listed
    given = {str(a.get("name", "")).strip(): a for a in plan.get("exercise_analysis") or [] if isinstance(a, dict)}
    plan["exercise_analysis"] = [
        {"name": st["name"], "trend": given.get(st["name"], {}).get("trend", ""),
         "takeaway": given.get(st["name"], {}).get("takeaway", "Not covered by Claude this time."),
         "sessions": st["sessions"], "last": st["last"],
         "first_e1rm": st["first_e1rm"], "last_e1rm": st["last_e1rm"]}
        for st in stats]
    result = {"plan": plan, "csv": strong.to_csv(csv_rows), "new_exercises": unknown,
              "date": csv_rows[0]["Date"][:16], "created": now.isoformat(), "gym": gym}
    LAST_PLAN.write_text(json.dumps(result, ensure_ascii=False))
    return result


# ---------- web ----------

routes = web.RouteTableDef()


@routes.get("/")
async def index(_req):
    return web.FileResponse(HERE / "index.html")


@routes.get("/api/status")
async def status(_req):
    rows = load_history()
    ws = strong.group_workouts(rows)
    last = None
    try:
        last = json.loads(LAST_PLAN.read_text())
        last.pop("csv", None)
    except (OSError, ValueError):
        pass
    return web.json_response({
        "workouts": len(ws),
        "recent": [{"date": w["date"][:16], "name": w["name"],
                    "exercises": [e["name"] for e in w["exercises"]]} for w in ws[-8:][::-1]],
        "last_plan": last, "agent_id": options()["agent_id"]})


@routes.post("/api/upload")
async def upload(req):
    reader = await req.multipart()
    part = await reader.next()
    while part is not None and part.name != "file":
        part = await reader.next()
    if part is None:
        return web.json_response({"error": "No file received"}, status=400)
    raw = await part.read(decode=False)
    try:
        rows = strong.read_csv_text(raw.decode("utf-8-sig"))
        if not rows:
            raise ValueError("The file has no workouts")
        return web.json_response(await add_rows(rows))
    except (ValueError, UnicodeDecodeError) as e:
        return web.json_response({"error": str(e)}, status=400)


@routes.post("/api/share")
async def share(req):
    body = await req.json()
    try:
        rows = strong.parse_shared_text(body.get("text", ""), options()["timezone"])
        res = await add_rows(rows)
        res["name"] = rows[0]["Workout"]
        res["date"] = rows[0]["Date"][:16]
        return web.json_response(res)
    except ValueError as e:
        return web.json_response({"error": str(e)}, status=400)


@routes.post("/api/plan")
async def plan(req):
    body = await req.json()
    try:
        res = await make_plan(req.app["session"], body.get("request", ""), body.get("gym", ""))
        res.pop("csv")
        return web.json_response(res)
    except (ValueError, RuntimeError, asyncio.TimeoutError, aiohttp.ClientError) as e:
        log.exception("planning failed")
        return web.json_response({"error": str(e) or e.__class__.__name__}, status=502)


@routes.get("/api/settings")
async def get_settings(_req):
    return web.json_response(load_settings())


@routes.post("/api/settings")
async def set_settings(req):
    body = await req.json()
    d = load_settings()
    if "home_equipment" in body:
        d["home_equipment"] = str(body["home_equipment"])[:5000]
    save_settings(d)
    return web.json_response(d)


@routes.get("/api/plan.csv")
async def plan_csv(_req):
    try:
        last = json.loads(LAST_PLAN.read_text())
    except (OSError, ValueError):
        return web.Response(status=404, text="No plan yet")
    stamp = last["date"].replace("-", "").replace(" ", "_").replace(":", "")
    return web.Response(
        body=last["csv"].encode("utf-8"),  # no BOM: Strong can't read the Date column with one
        content_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="strong_plan_{stamp}.csv"'})


@routes.get("/api/history.csv")
async def history_csv(_req):
    return web.Response(body=strong.to_csv(load_history()).encode("utf-8"), content_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="strong_history.csv"'})


async def on_startup(app):
    app["session"] = aiohttp.ClientSession()
    if TOKEN:
        app["listener"] = asyncio.create_task(share_listener(app))


async def on_cleanup(app):
    if "listener" in app:
        app["listener"].cancel()
    await app["session"].close()


def make_app():
    app = web.Application(client_max_size=20 * 1024 * 1024)
    app.add_routes(routes)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app


if __name__ == "__main__":
    web.run_app(make_app(), host="0.0.0.0", port=PORT)
