"""sessionwizard.py — v65: /generatesession wizard -> Telethon StringSession.

Builds a session string with a FRESH Telethon client (empty StringSession) —
it never touches the running userbot sessions from config.SESSIONS.

Telethon flow (exactly the library's own sequence):
    client = TelegramClient(StringSession(), api_id, api_hash)
    await client.connect()
    sent = await client.send_code_request(phone)          # -> sent.phone_code_hash
    await client.sign_in(phone=phone, code=code,
                         phone_code_hash=sent.phone_code_hash)
    # only when the account has 2FA telegram raises SessionPasswordNeededError:
    await client.sign_in(password=password)
    session_string = client.session.save()

Safety:
  * api_id / api_hash / phone / OTP / 2FA password live ONLY in this dict,
    in memory, and are never logged or echoed back into the chat.
  * every message of the flow (the user's answers AND our prompts, including
    the session string) is deleted after DELETE_AFTER seconds — best effort;
    if the user's own messages cannot be deleted the user is told plainly.
  * an idle wizard times out (TIMEOUT seconds) and is purged immediately.
  * /cancel purges at once.
"""
import asyncio
import logging
import re
import time

from telethon import TelegramClient
from telethon.errors import (SessionPasswordNeededError, PhoneCodeInvalidError,
                             PhoneCodeExpiredError, PhoneNumberInvalidError,
                             ApiIdInvalidError, FloodWaitError)
from telethon.sessions import StringSession

from config import API_ID, API_HASH

log = logging.getLogger("gensession")

TIMEOUT = 300          # seconds of inactivity before the wizard gives up
DELETE_AFTER = 120     # v65: delete every value + output after 2 minutes
MAX_MSG = 4096         # Telegram hard limit for one message

_STEPS = ("api_id", "api_hash", "phone", "code", "password")

# uid -> state dict
STATE = {}
_KEEP = []             # strong refs for purge tasks


def _delete_window():
    """Human text for DELETE_AFTER — '2 minutes', never '0 minutes'."""
    if DELETE_AFTER >= 60:
        return f"{int(DELETE_AFTER) // 60} minutes"
    return f"{DELETE_AFTER:g} seconds"


def _new_state(chat_id):
    return {"step": "api_id", "chat_id": chat_id, "msgs": [], "api_id": None,
            "api_hash": None, "phone": None, "phone_code_hash": None,
            "client": None, "created": time.time(), "timer": None,
            "done": False}


def is_active(uid):
    return uid in STATE


def _forget(uid):
    st = STATE.pop(uid, None)
    if not st:
        return None
    t = st.get("timer")
    if t is not None and not t.done():
        t.cancel()
    return st


async def _drop(st, reason=None):
    """Delete every message this wizard produced or captured, then forget it.
    Safe to call twice; `reason` is only for the log."""
    ids = list(dict.fromkeys(st.get("msgs") or []))
    chat_id = st.get("chat_id")
    if ids and chat_id:
        try:
            await st["_bot"].delete_messages(chat_id, ids)
        except Exception as e:
            log.info("gensession: bulk delete failed (%s) — trying one by one", type(e).__name__)
            failed = []
            for mid in ids:
                try:
                    await st["_bot"].delete_messages(chat_id, [mid])
                except Exception:
                    failed.append(mid)
            if failed:
                await _warn_delete_failed(st, len(failed))
    try:
        await st["client"].disconnect()
    except Exception:
        pass


async def _warn_delete_failed(st, n):
    """The bot could not delete the user's messages — say so in a message that
    is NOT itself scheduled for deletion."""
    try:
        await st["_bot"].send_message(
            st["chat_id"],
            f"⚠️ I could not delete {n} message(s) above (Telegram refused it). "
            "Please delete the messages that held your API ID, API hash, phone "
            "number, code or password yourself.")
    except Exception:
        pass


def _arm_timer(uid, st):
    old = st.get("timer")
    if old is not None and not old.done():
        old.cancel()

    async def _timeout():
        await asyncio.sleep(TIMEOUT)
        if STATE.get(uid) is not st:
            return
        log.info("gensession: wizard timed out")
        _forget(uid)
        try:
            await st["_bot"].send_message(
                st["chat_id"],
                "⌛ /generatesession timed out after "
                f"{TIMEOUT // 60} minutes — nothing was saved. The values you "
                "sent are being deleted. Start again with /generatesession.")
        except Exception:
            pass
        await _drop(st, "timeout")

    st["timer"] = asyncio.ensure_future(_timeout())


async def _say(st, text, **kw):
    """Send a wizard message and remember it for the purge."""
    msg = await st["_bot"].send_message(st["chat_id"], text, **kw)
    try:
        st["msgs"].append(msg.id)
    except Exception:
        pass
    return msg


def _remember(st, ev):
    try:
        st["msgs"].append(ev.message.id)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# validation (nothing is echoed back; only the field name is confirmed)
# ---------------------------------------------------------------------------
def _valid_api_id(raw):
    s = (raw or "").strip()
    if not s.isdigit():
        return None
    v = int(s)
    return v if 0 < v < 2 ** 31 else None


def _valid_api_hash(raw):
    s = (raw or "").strip()
    return s if re.fullmatch(r"[0-9a-fA-F]{32}", s) else None


def _valid_phone(raw):
    s = re.sub(r"[\s\-()]", "", (raw or "").strip())
    if not s.startswith("+"):
        return None
    if not s[1:].isdigit() or not (6 <= len(s[1:]) <= 15):
        return None
    return s


def _valid_code(raw):
    s = re.sub(r"\s+", "", (raw or "").strip())
    return s if s.isdigit() and 3 <= len(s) <= 8 else None


# ---------------------------------------------------------------------------
# wizard
# ---------------------------------------------------------------------------
async def start(bot, ev):
    uid = ev.sender_id
    old = _forget(uid)
    if old:
        await _drop(old, "restarted")
    st = _new_state(ev.chat_id)
    st["_bot"] = bot
    STATE[uid] = st
    _remember(st, ev)
    _arm_timer(uid, st)
    await _say(st,
               "🔐 <b>Session generator</b>\n"
               "I will ask for five things, one at a time. Your answers are "
               "used only for this login and are deleted from this chat after "
               f"{_delete_window()}.\n\n"
               "Send your <b>API ID</b> (the number from my.telegram.org).\n"
               "Cancel anytime with /cancel.")


async def _finish_ok(st, uid, client, me):
    """Signed in: hand back the string, then purge everything after 2 minutes."""
    try:
        session = client.session.save()
    except Exception as e:
        log.exception("gensession: could not save the session")
        await _say(st, f"⚠️ Login worked but the session could not be saved: {e}")
        _forget(uid)
        await _drop(st, "save failed")
        return
    who = " ".join(x for x in [getattr(me, "first_name", None),
                               getattr(me, "last_name", None)] if x) or "?"
    uname = getattr(me, "username", None)
    head = (f"✅ Signed in as <b>{who}</b>"
            + (f" (@{uname})" if uname else "")
            + f" · id {getattr(me, 'id', '?')}\n\n"
            "Put this string in your Render env as "
            "<code>STRING_SESSIONn</code> (or /addworker):")
    wrapped = f"<pre>{session}</pre>"
    if len(head) + len(wrapped) > MAX_MSG:
        # too long for a code block — plain text copies just as well
        head += "\n(too long to box — copy the line below)"
        wrapped = session
    await _say(st, head + "\n" + wrapped, parse_mode="HTML",
               link_preview=False)
    await _say(st,
               f"⏳ This message and everything you sent will be deleted in "
               f"{_delete_window()}. Copy the string now — it is the "
               "only time it is shown.")
    STATE.pop(uid, None)
    if st.get("timer") is not None and not st["timer"].done():
        st["timer"].cancel()
    _KEEP.append(asyncio.ensure_future(_purge_later(st)))


async def _purge_later(st):
    await asyncio.sleep(DELETE_AFTER)
    await _drop(st, "delivered")
    try:
        _KEEP.remove(asyncio.current_task())
    except Exception:
        pass


async def cancel(uid):
    """Drop an active wizard without messaging (the /cancel handler replies)."""
    st = _forget(uid)
    if st:
        await _drop(st, "cancelled")


async def handle(bot, ev):
    """One message from a user who has an active wizard."""
    uid = ev.sender_id
    st = STATE.get(uid)
    if not st:
        return
    st["_bot"] = bot
    raw = (ev.raw_text or "").strip()
    if raw.lower() == "/cancel":
        # the /cancel handler already answers "Cancelled." — just purge here
        _remember(st, ev)
        _forget(uid)
        await _drop(st, "cancelled")
        return
    if raw.startswith("/"):
        return                        # a command: let the normal handlers run
    _arm_timer(uid, st)               # every answer refreshes the idle timeout
    step = st["step"]

    if step == "api_id":
        v = _valid_api_id(raw)
        if v is None:
            await _say(st, "⚠️ That is not an API ID — send only the number "
                           "(e.g. <code>1234567</code>).\n/cancel to stop.")
            return
        st["api_id"] = v
        st["step"] = "api_hash"
        _remember(st, ev)
        await _say(st, "✅ API ID saved.\n\nNow send your <b>API HASH</b> "
                       "(the 32-character hex string).")
        return

    if step == "api_hash":
        v = _valid_api_hash(raw)
        if v is None:
            await _say(st, "⚠️ An API hash is 32 hex characters (0-9, a-f). "
                           "Copy it whole.\n/cancel to stop.")
            return
        st["api_hash"] = v
        st["step"] = "phone"
        _remember(st, ev)
        await _say(st, "✅ API hash saved.\n\nNow send the <b>phone number</b> "
                       "in international form, e.g. <code>+15551234567</code>.")
        return

    if step == "phone":
        v = _valid_phone(raw)
        if v is None:
            await _say(st, "⚠️ Send the number with its country code, starting "
                           "with <code>+</code> (e.g. <code>+15551234567</code>).")
            return
        _remember(st, ev)
        st["phone"] = v
        await _say(st, "📲 Requesting the login code…")
        client = TelegramClient(StringSession(), st["api_id"], st["api_hash"])
        st["client"] = client
        try:
            await client.connect()
            sent = await client.send_code_request(v)
            st["phone_code_hash"] = getattr(sent, "phone_code_hash", None)
            if not st["phone_code_hash"]:
                raise RuntimeError("Telegram did not return a phone_code_hash")
        except FloodWaitError as e:
            _forget(uid)
            await _say(st, f"⏳ Telegram says wait {e.seconds}s before trying "
                           "this number again. Nothing was saved.")
            await _drop(st, "floodwait")
            return
        except PhoneNumberInvalidError:
            st["client"] = None
            st["step"] = "phone"
            await _say(st, "⚠️ Telegram rejected that phone number — send it "
                           "again in international form (+countrycode…).")
            try:
                await client.disconnect()
            except Exception:
                pass
            return
        except ApiIdInvalidError:
            _forget(uid)
            await _say(st, "⚠️ Telegram rejected that API ID / API hash pair. "
                           "Check them on my.telegram.org and start again.")
            await _drop(st, "api id invalid")
            return
        except Exception as e:
            _forget(uid)
            await _say(st, f"⚠️ Could not request the code: "
                           f"{type(e).__name__}. Nothing was saved.")
            await _drop(st, "send_code failed")
            return
        st["step"] = "code"
        await _say(st, "📨 Telegram sent the code. Send the <b>OTP</b> exactly "
                       "as you received it (digits only).")
        return

    if step == "code":
        v = _valid_code(raw)
        if v is None:
            await _say(st, "⚠️ Send only the digits of the code Telegram sent "
                           "you.\n/cancel to stop.")
            return
        _remember(st, ev)
        client = st.get("client")
        if client is None:
            _forget(uid)
            await _say(st, "⚠️ This login expired — start again with "
                           "/generatesession.")
            await _drop(st, "no client")
            return
        try:
            await client.sign_in(phone=st["phone"], code=v,
                                 phone_code_hash=st["phone_code_hash"])
        except SessionPasswordNeededError:
            st["step"] = "password"
            await _say(st, "🔒 This account has <b>2FA</b> enabled.\n"
                           "Send your <b>2FA password</b>.")
            return
        except PhoneCodeInvalidError:
            await _say(st, "⚠️ That code is wrong — send it again.")
            return
        except PhoneCodeExpiredError:
            _forget(uid)
            await _say(st, "⌛ The code expired. Start again with "
                           "/generatesession.")
            await _drop(st, "code expired")
            return
        except FloodWaitError as e:
            _forget(uid)
            await _say(st, f"⏳ Telegram says wait {e.seconds}s. Nothing saved.")
            await _drop(st, "floodwait sign_in")
            return
        except Exception as e:
            _forget(uid)
            await _say(st, f"⚠️ Sign-in failed ({type(e).__name__}). Start again "
                           "with /generatesession.")
            await _drop(st, "sign_in failed")
            return
        try:
            me = await client.get_me()
        except Exception:
            me = None
        await _finish_ok(st, uid, client, me)
        return

    if step == "password":
        if not raw:
            await _say(st, "⚠️ The password cannot be empty.")
            return
        _remember(st, ev)
        client = st.get("client")
        try:
            await client.sign_in(password=raw)
        except FloodWaitError as e:
            _forget(uid)
            await _say(st, f"⏳ Telegram says wait {e.seconds}s. Nothing saved.")
            await _drop(st, "floodwait password")
            return
        except Exception as e:
            # wrong password: keep the step so the user can retry
            name = type(e).__name__
            if "Password" in name:
                await _say(st, "⚠️ Wrong 2FA password — send it again "
                               "(or /cancel).")
                return
            _forget(uid)
            await _say(st, f"⚠️ Two-factor sign-in failed ({name}). Start again "
                           "with /generatesession.")
            await _drop(st, "password failed")
            return
        try:
            me = await client.get_me()
        except Exception:
            me = None
        await _finish_ok(st, uid, client, me)
        return
