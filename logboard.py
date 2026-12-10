"""logboard.py — v65: ONE live message in a log channel showing what every
userbot is doing right now.

How it works
------------
* The WORKERS publish state here (flow.py / bot.py call `busy`, `waiting`,
  `idle`, `stage`). Publication is a plain dict write — it never waits, never
  raises and never touches Telegram, so a slow or broken board can never slow
  the scraper down. The board only READS that state; it never drives a worker.
* The board itself talks to the Bot API with BOT_TOKEN (richboard.api_call) —
  the bot account, never a userbot. No userbot call is spent on the board.
* Exactly ONE message is kept: it is created when the channel is attached and
  every refresh EDITs it in place. A stream of new messages is never produced.
* Refresh cadence: every REFRESH_SECONDS (15 s) while at least one worker is
  busy. When nothing is running the board is silent; the moment the last
  worker stops it is edited ONCE to a "finished" line and then left alone.
  When work starts again the same message starts updating again.

Config (Mongo config doc): log_channel, log_channel_title, log_board_msg.
"""
import asyncio
import html
import logging
import time

import db as DB
import richboard
from config import ADMIN_USER_ID

log = logging.getLogger("logboard")

REFRESH_SECONDS = 15          # refresh cadence while work is running
STALE_SECONDS = 300           # a worker that stopped publishing is not "busy"
MAX_ROWS = 30                 # hard cap on rendered userbots (pool is <= 21)
FAIL_BACKOFF = 300            # after a send/edit failure, retry after this
ALERT_EVERY = 3600            # one admin DM per hour per failure streak

# worker key -> record
WORKERS = {}

_state = {"was_active": False, "fail_streak": 0, "last_alert": 0.0,
          "next_try": 0.0, "task": None, "last_error": None}


# ---------------------------------------------------------------------------
# publish side — called by the workers
# ---------------------------------------------------------------------------
def wkey(worker_name):
    """'acc2/4' / 'acc2' / None -> ('acc2', 'Userbot 2').
    The key is the account slot, so the parallel dispatcher ('acc2/4') and the
    single-account path (None -> acc1) always land on the same row."""
    if not worker_name:
        return "acc1", "Userbot 1"
    base = str(worker_name).split("/")[0].strip() or "acc1"
    if base.startswith("acc") and base[3:].isdigit():
        return base, f"Userbot {int(base[3:])}"
    return base, base


def _rec(worker_name):
    key, label = wkey(worker_name)
    r = WORKERS.get(key)
    if r is None:
        r = WORKERS[key] = {"key": key, "label": label, "what": "idle",
                            "stage": None, "post_link": None, "post_id": None,
                            "target": None, "wait_left": None, "ts": 0.0}
    r["label"] = label
    r["ts"] = time.time()
    return r


def busy(worker_name, what="scraping", post_link=None, post_id=None,
         target=None, stage=None):
    """A worker is doing something. Clears the previous worker's wait/stage
    when a new post starts (post_id given) so no stale detail leaks through."""
    r = _rec(worker_name)
    r["what"] = what or "scraping"
    r["wait_left"] = None
    if post_id is not None:
        r["post_id"] = post_id
        r["post_link"] = post_link
        r["stage"] = stage
    else:
        r["post_link"] = post_link if post_link is not None else r["post_link"]
        r["stage"] = stage
    if target is not None:
        r["target"] = target
    if r.get("post_link"):
        _state["last_link"] = r["post_link"]   # kept for the "finished" line


def stage(worker_name, text):
    """Detail line for the current activity — cheap, called from flow._stage."""
    r = _rec(worker_name)
    if r["what"] == "idle":
        r["what"] = "scraping"
    r["stage"] = text


def waiting(worker_name, seconds):
    """Holding for a waittime pause — the board shows the seconds left."""
    r = _rec(worker_name)
    r["what"] = "waiting"
    r["wait_left"] = max(0, int(seconds))
    r["stage"] = None


def idle(worker_name):
    """Worker finished / is free. The row stays (so the board still lists it)
    but is marked idle and contributes nothing to 'is work running'."""
    r = _rec(worker_name)
    r["what"] = "idle"
    r["stage"] = None
    r["wait_left"] = None
    r["post_link"] = None
    r["post_id"] = None
    r["target"] = None


def reset():
    WORKERS.clear()
    _state["was_active"] = False


def post_link(chat_id, msg_id):
    """t.me/c/<internal>/<msg> — same form the rest of the bot uses."""
    if not chat_id or not msg_id:
        return None
    s = str(chat_id)
    if s.startswith("-100"):
        s = s[4:]
    return f"https://t.me/c/{s}/{msg_id}"


# ---------------------------------------------------------------------------
# read side — the board
# ---------------------------------------------------------------------------
def _rows(now=None):
    now = now or time.time()
    rows = []
    for r in WORKERS.values():
        if now - r["ts"] > STALE_SECONDS:
            continue                      # crashed worker: do not claim it is busy
        rows.append(dict(r))
    rows.sort(key=lambda r: (0, int(r["key"][3:])) if r["key"][3:].isdigit()
              else (1, 0))
    return rows[:MAX_ROWS]


def is_running(rows=None):
    rows = _rows() if rows is None else rows
    return any(r["what"] != "idle" for r in rows)


def _esc(s):
    return html.escape(str(s), quote=False)


def _line_for(r):
    what = r["what"] or "idle"
    if what == "waiting" and r.get("wait_left") is not None:
        what = f"waiting {r['wait_left']}s"
    return what


def render(rows, ts=None):
    now = ts or time.time()
    clock = time.strftime("%H:%M:%S", time.gmtime(now))
    busy_n = sum(1 for r in rows if r["what"] != "idle")
    head = (f"🛰 <b>Live board</b> · {clock} UTC · "
            f"{busy_n}/{len(rows)} userbot(s) busy")
    lines = [head, ""]
    for r in rows:
        lines.append(f"👤 <b>{_esc(r['label'])}</b>: {_esc(_line_for(r))}")
        detail = []
        if r.get("post_link"):
            u = html.escape(r["post_link"], quote=True)
            detail.append(f'<a href="{u}">{_esc(r["post_link"])}</a>')
        if r.get("target"):
            detail.append(_esc(r["target"]))
        if detail:
            lines.append("   " + " · ".join(detail))
        if r.get("stage") and r["what"] not in ("waiting", "idle"):
            lines.append(f"   <i>{_esc(r['stage'])}</i>")
    return "\n".join(lines)


def render_finished(ts=None, last_row=None):
    clock = time.strftime("%H:%M:%S", time.gmtime(ts or time.time()))
    link = _state.get("last_link") or (last_row or {}).get("post_link")
    tail = ""
    if link:
        u = html.escape(link, quote=True)
        tail = f'\nLast post: <a href="{u}">{_esc(link)}</a>'
    return (f"🛰 <b>Live board</b> · finished {clock} UTC\n"
            f"✅ Nothing is running — no userbot is scraping. "
            f"This message stays silent until work starts again.{tail}")


def render_idle_attached():
    return ("🛰 <b>Live board</b> attached.\n"
            "This ONE message is edited in place (never reposted) and only "
            "while the userbots are working. Nothing is running right now.")


# ---------------------------------------------------------------------------
# Bot API transport (bot account only — never a userbot)
# ---------------------------------------------------------------------------
async def _call(method, payload):
    ok, res = await richboard.api_call(method, payload)
    if not ok and isinstance(res, str) and "message is not modified" in res.lower():
        return True, res                  # editing to identical text: fine
    return ok, res


def _msg_payload(chat_id, text, message_id=None):
    p = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
         "link_preview_options": {"is_disabled": True}}
    if message_id:
        p["message_id"] = message_id
    return p


async def _push(chat_id, text, msg_id):
    """Send a board message when there is none, otherwise edit it in place.
    Returns (ok, message_id_or_error)."""
    if msg_id:
        ok, res = await _call("editMessageText", _msg_payload(chat_id, text, msg_id))
        if ok:
            return True, msg_id
        low = str(res).lower()
        if "not modified" in low:
            return True, msg_id
        if "not found" not in low and "invalid" not in low and "message_id" not in low:
            return False, res             # real failure — keep the id for a retry
        log.warning("logboard: board message %s is gone (%s) — creating a new one",
                    msg_id, res)
    ok, res = await _call("sendMessage", _msg_payload(chat_id, text))
    if not ok:
        return False, res
    new_id = (res or {}).get("message_id") if isinstance(res, dict) else None
    if new_id:
        await DB.set_config("log_board_msg", int(new_id))
    return True, new_id


async def _alert_admin(chat_id, err):
    now = time.time()
    if not ADMIN_USER_ID or now - _state["last_alert"] < ALERT_EVERY:
        return
    _state["last_alert"] = now
    await _call("sendMessage", {
        "chat_id": ADMIN_USER_ID,
        "text": ("⚠️ Log board: the bot cannot post in the log channel "
                 f"<code>{chat_id}</code>.\n{html.escape(str(err))[:300]}\n"
                 "Check that the bot is still an ADMIN there, then run "
                 "/addlogchannel again."),
        "parse_mode": "HTML"})


# ---------------------------------------------------------------------------
# refresh loop
# ---------------------------------------------------------------------------
async def tick():
    chat_id = await DB.get_config("log_channel")
    rows = _rows()
    running = is_running(rows)
    if not chat_id:
        _state["was_active"] = False
        return
    if time.time() < _state["next_try"]:
        return
    if running:
        text = render(rows)
    elif _state["was_active"]:
        text = render_finished(last_row=rows[0] if rows else None)
    else:
        return                            # silent: nothing is being scraped
    msg_id = await DB.get_config("log_board_msg")
    ok, res = await _push(chat_id, text, int(msg_id) if msg_id else None)
    if ok:
        _state["fail_streak"] = 0
        _state["last_error"] = None
        _state["was_active"] = running
        return
    _state["fail_streak"] += 1
    _state["last_error"] = str(res)
    log.warning("logboard: cannot update the board in %s (%s)", chat_id, res)
    if _state["fail_streak"] >= 3:
        await _alert_admin(chat_id, res)
        _state["next_try"] = time.time() + FAIL_BACKOFF


async def run_loop():
    await asyncio.sleep(5)                # let startup settle
    while True:
        try:
            await tick()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("logboard: refresh error (continuing)")
        await asyncio.sleep(REFRESH_SECONDS)


def start():
    """Idempotent: the refresh loop is started once per process."""
    if _state["task"] is not None and not _state["task"].done():
        return _state["task"]
    _state["task"] = asyncio.ensure_future(run_loop())
    return _state["task"]


# ---------------------------------------------------------------------------
# /addlogchannel · /removelogchannel support
# ---------------------------------------------------------------------------
async def attach(chat_id):
    """Verify the bot can post in `chat_id` and create the board message.
    Returns (ok, human_message)."""
    ok, res = await _call("getChat", {"chat_id": chat_id})
    if not ok:
        return False, (f"⚠️ The bot cannot see `{chat_id}`: {res}\n"
                       "Add the bot as an ADMIN of that channel first "
                       "(channels only let admins post).")
    if not isinstance(res, dict):
        return False, f"⚠️ `{chat_id}` did not resolve to a chat."
    kind = (res.get("type") or "").lower()
    title = res.get("title") or res.get("username") or str(chat_id)
    if kind not in ("channel", "supergroup"):
        return False, (f"⚠️ `{chat_id}` is a {kind or 'chat'} — the board needs a "
                       "CHANNEL (or supergroup) the bot can post in.")
    old_msg = await DB.get_config("log_board_msg")
    old_chat = await DB.get_config("log_channel")
    if old_msg and old_chat and int(old_chat) != int(chat_id):
        await _call("deleteMessage", {"chat_id": old_chat, "message_id": int(old_msg)})
    ok, res = await _call("sendMessage", _msg_payload(chat_id, render_idle_attached()))
    if not ok:
        return False, (f"⚠️ The bot found *{title}* but could not post there: {res}\n"
                       "Give it Post Messages / admin rights in the channel.")
    msg_id = (res or {}).get("message_id")
    await DB.set_config("log_channel", int(chat_id))
    await DB.set_config("log_channel_title", title)
    await DB.set_config("log_board_msg", int(msg_id) if msg_id else None)
    _state["was_active"] = False
    _state["fail_streak"] = 0
    _state["next_try"] = 0.0
    link = _chat_link(chat_id)
    return True, (f"✅ Log channel set to <b>{_esc(title)}</b>"
                  + (f" ({link})" if link else "")
                  + f"\nThe board message is live (id {msg_id}) and will be edited "
                  "in place — one message, never a stream.\n"
                  "Silent until the userbots start working; refreshes every "
                  f"{REFRESH_SECONDS}s while they do.\n"
                  "/removelogchannel to turn it off.")


def _chat_link(chat_id):
    s = str(chat_id)
    if s.startswith("-100"):
        return f"https://t.me/c/{s[4:]}"
    return None


async def detach():
    chat_id = await DB.get_config("log_channel")
    msg_id = await DB.get_config("log_board_msg")
    if chat_id and msg_id:
        ok, res = await _call("deleteMessage",
                              {"chat_id": chat_id, "message_id": int(msg_id)})
        if not ok:
            log.info("logboard: could not delete the board message: %s", res)
    await DB.set_config("log_channel", None)
    await DB.set_config("log_channel_title", None)
    await DB.set_config("log_board_msg", None)
    _state["was_active"] = False
    return chat_id


async def status_text():
    chat_id = await DB.get_config("log_channel")
    if not chat_id:
        return ("📡 Log channel: <b>not set</b> — no board is posted anywhere.\n"
                "Set it with /addlogchannel <channel id, @username or a message "
                "link> (the bot must be an admin there).")
    title = await DB.get_config("log_channel_title") or str(chat_id)
    link = _chat_link(chat_id)
    msg_id = await DB.get_config("log_board_msg")
    rows = _rows()
    running = is_running(rows)
    return (f"📡 Log channel: <b>{_esc(title)}</b>"
            + (f" ({link})" if link else "")
            + f"\nBoard message: {'id ' + str(msg_id) if msg_id else 'none yet'}"
            + f"\nNow: {'work running — updating every ' + str(REFRESH_SECONDS) +
               's' if running else 'silent (nothing is being scraped)'}"
            + f"\nUserbots published: {len(rows)}"
            + ("\n⚠️ Last post failed: " + _esc(_state["last_error"])
               if _state.get("last_error") else "")
            + "\n/removelogchannel to turn it off.")
