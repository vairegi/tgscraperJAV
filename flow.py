"""flow.py — the full per-post chain, PER-TARGET bot discovery:
Download button (t.me/<LINK_BOT>?start=...) -> LINK_BOT link message ->
bypass group Open link -> LINK_BOT final message (t.me/<MEDIA_BOT>?start=...)
-> MEDIA_BOT videos+srt -> cover post + media to DB channel.

v20: LINK_BOT and MEDIA_BOT are no longer hardcoded from env vars — each
target channel's Download button ALREADY points at its own LINK_BOT, and
LINK_BOT's final reply names its own MEDIA_BOT. So targets that use
different bots (Hanime Alliance vs I-ANIME etc.) all work with a single
scraper session, and adding a new channel with a new bot pair needs
ZERO config — just /target and go."""
import asyncio, logging, re, time
from telethon.tl.types import User
from config import (BTN_DOWNLOAD, BTN_SHORT_LINK, BTN_OPEN_LINK, FUBUKI_BOT, MEDIA_BOT,
                    ADMIN_USER_ID, WAIT_BOT_REPLY, WAIT_BYPASS_REPLY, POLL_INTERVAL, STEP_DELAY)
from scraper import (find_button, parse_tg_start, iter_tg_starts, has_tg_link,
                     first_url, norm, is_video_msg, is_srt_msg,
                     find_caption_url, is_image_msg,  # v42: caption links + keepimages
                     match_domain_rule)  # v39: domain-based bypass routing
import db as DB
import forwarder
import logboard  # v65: live board — workers publish what they are doing

class Abort(Exception):
    pass

class FlowState:
    def __init__(self):
        self.stage = "idle"
        self.current_post = None
        self.abort = False
        self.running = False
        self.paused = False
        self.started = False   # scraping runs ONLY after /start
        self.reset_gen = 0     # bumped by /reset and /goto -> aborts the current pass
        self.paused_ids = set()  # target ids paused via /pause <n> (synced from Mongo)
        # v39: per-worker stages for parallel scraping — {worker_name: stage}.
        # The legacy `stage`/`current_post` fields still track the single-account
        # path (bot.py only sets them then), so /status keeps working either way.
        self.workers = {}

log = logging.getLogger("flow")

state = FlowState()


async def _link_btn_labels():
    """Labels that identify LINK_BOT's link button: the built-in default plus
    every custom label the owner added via /linkbutton (Mongo-backed, active
    immediately — no redeploy when the bot renames its buttons)."""
    custom = await DB.get_link_buttons()
    return [BTN_SHORT_LINK] + [b for b in custom if norm(b) != norm(BTN_SHORT_LINK)]

async def _last_id(client, entity):
    msgs = await client.get_messages(entity, limit=1)
    return msgs[0].id if msgs else 0


def _rich_strings(node):
    """v58: recursively collect every string out of a Bot API RichText node
    (TextConcat/TextPlain/TextBold/TextAutoUrl/TextUrl/...). Tobi Bypass Bot's
    reply is a RichMessage — ALL content lives in rich_message.blocks, while
    message/entities/reply_markup are empty. This flattens the nested tree."""
    if node is None:
        return []
    out = []
    t = getattr(node, "text", None)
    if isinstance(t, str) and t:
        out.append(t)
    elif t is not None:
        out.extend(_rich_strings(t))          # nested rich text (TextBold.text ...)
    for sub in (getattr(node, "texts", None) or []):   # TextConcat.texts
        out.extend(_rich_strings(sub))
    u = getattr(node, "url", None)            # TextUrl-style hyperlink node
    if isinstance(u, str) and u:
        out.append(u)
    return out


def _harvest_block(blk, urls):
    """v58: pull every URL/string from one PageBlock* — its text, caption,
    nested sub-blocks (PageBlockBlockquoteBlocks) and caption buttons
    (PageBlockButtonRow -> PageButton.type.url / copy payload)."""
    urls.extend(_rich_strings(blk))
    cap = getattr(blk, "caption", None)
    if cap is not None:
        urls.extend(_rich_strings(cap))
    for sub in (getattr(blk, "blocks", None) or []):
        _harvest_block(sub, urls)
    for b in (getattr(blk, "buttons", None) or []):
        urls.extend(_rich_strings(getattr(b, "text", None)))
        bt = getattr(b, "type", None)
        u = getattr(bt, "url", None)
        if isinstance(u, str) and u:
            urls.append(u)
        for attr in ("copy_text", "text"):
            ct = getattr(bt, attr, None)
            if isinstance(ct, str) and ct:
                urls.append(ct)


def _button_urls(button):
    """Accept legacy buttons, MessageButton wrappers and typed inline buttons."""
    urls = []
    nodes = [button, getattr(button, "button", None)]
    for node in list(nodes):
        if node is not None:
            nodes.append(getattr(node, "type", None))
    for node in nodes:
        if node is None:
            continue
        for attr in ("url", "copy_text"):
            value = getattr(node, attr, None)
            if isinstance(value, str) and value:
                urls.append(value)
        if type(node).__name__ == "KeyboardButtonCopy":
            value = getattr(node, "text", None)
            if isinstance(value, str) and value:
                urls.append(value)
    return urls


def _msg_urls(m):
    """v54: every URL a message CARRIES — not just its literal text. Bypass
    bots (e.g. Tobi Bypass Bot) hide the bypassed t.me deep link inside a
    COLLAPSIBLE quote block / inline hyperlink entity and/or on an 'OPEN
    LINK' URL button; the plain .text then contains no 't.me/' literal at
    all, so the old text-only detection timed out after 60s even though the
    reply was right there. Duck-typed: entities/buttons that carry a URL
    expose it as .url; plain auto-linkified URLs stay in .text and are
    covered by the text harvester."""
    urls = []
    for e in (getattr(m, "entities", None) or []):
        u = getattr(e, "url", None)
        if u:
            urls.append(u)
    for row in (getattr(m, "buttons", None) or []):
        for b in (row or []):
            urls.extend(_button_urls(b))
            u = getattr(b, "url", None)
            if u:
                urls.append(u)
            # v56: caption "COPY LINK" buttons (Bot API copy_text -> MTProto
            # keyboardButtonCopy) CARRY the bypassed link in .text — they have
            # no .url, so entity/button-url harvesting never saw them. This is
            # how Tobi Bypass Bot's reply hides the deep link.
            if type(b).__name__ == "KeyboardButtonCopy":
                ct = getattr(b, "text", None)
                if ct:
                    urls.append(ct)
    # v56 fallback: read the raw reply_markup too, in case a brand-new button
    # type makes Telethon's .buttons helper come back empty.
    rm = getattr(m, "reply_markup", None)
    for row in (getattr(rm, "rows", None) or []):
        for b in (getattr(row, "buttons", None) or []):
            urls.extend(_button_urls(b))
            u = getattr(b, "url", None)
            if u:
                urls.append(u)
            if type(b).__name__ == "KeyboardButtonCopy":
                ct = getattr(b, "text", None)
                if ct:
                    urls.append(ct)
    # v58: RichMessage replies keep everything in rich_message.blocks
    # (message/entities/reply_markup stay empty) — harvest the block tree.
    rich = getattr(m, "rich_message", None)
    for blk in (getattr(rich, "blocks", None) or []):
        _harvest_block(blk, urls)
    return urls


def _bypass_starts(message):
    """v62/v64: extract only usable starts, never developer/update-channel
    credits. Labels/quote formatting is irrelevant, and every official
    Telegram host and deep-link form is normalised here to ONE canonical
    (bot username, payload) pair — the raw URL never leaves this function.
    Payload bytes retain their case."""
    strings = [getattr(message, "message", None) or
               getattr(message, "text", None) or ""] + _msg_urls(message)
    starts = []
    for text in strings:
        for bot, payload in iter_tg_starts(text):
            if bot and payload and (bot, payload) not in starts:
                starts.append((bot, payload))
    return starts


async def _wait_bypass_reply(client, endpoint, after_id, timeout):
    """Re-read pending/edited replies until a real deep link is available."""
    deadline = time.monotonic() + timeout
    seen = set()
    while time.monotonic() < deadline:
        if state.abort:
            raise Abort()
        messages = await client.get_messages(endpoint, limit=30, min_id=after_id)
        for message in sorted((m for m in messages if m and m.id > after_id),
                              key=lambda m: m.id, reverse=True):
            if getattr(message, "out", False):
                continue
            starts = _bypass_starts(message)
            shape = (message.id, bool(starts))
            if shape not in seen:
                seen.add(shape)
                log.info("bypass-reply endpoint=%s msg=%s usable_starts=%s "
                         "entities=%s rich=%s", endpoint, message.id, len(starts),
                         len(getattr(message, "entities", None) or []),
                         bool(getattr(message, "rich_message", None)))
            if starts:
                return message
        await asyncio.sleep(POLL_INTERVAL)
    raise TimeoutError(f"no usable Telegram start link from {endpoint} within {timeout}s")


async def _wait_new(client, entity, after_id, timeout, need_button=None, need_text=None,
                     need_tg_link=False):
    """Poll a chat for the oldest message with id > after_id that matches filters.
    v55: fast bypass bots (Tobi ~1s) can answer and scroll PAST the tiny
    min_id window before the next poll — especially when the caller was busy
    (config wait / paused loop) so the 'after_id' baseline is already stale.
    Each poll now re-reads a WIDER slice of recent history (min_id is kept,
    but the limit is larger) so an already-arrived reply is matched on the
    very next fetch instead of timing out for 60s.
    v64: need_tg_link waits for a message that carries ANY official Telegram
    link (t.me / telegram.me / telegram.dog / telegram.org / tg://), so a
    mirror-host final link is no longer missed by a literal 't.me/' test."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if state.abort:
            raise Abort()
        msgs = await client.get_messages(entity, limit=30, min_id=after_id)
        for m in sorted([m for m in msgs if m and m.id > after_id], key=lambda x: x.id):
            if need_button and not find_button(m, need_button):
                continue
            if need_text and norm(need_text) not in norm(m.text) \
                    and norm(need_text) not in norm(" ".join(_msg_urls(m))):
                continue   # v54: also match links hidden in entities/buttons
            if need_tg_link and not has_tg_link(
                    (m.text or "") + "\n" + "\n".join(_msg_urls(m))):
                continue   # v64: hidden entities/buttons counted too
            return m
        await asyncio.sleep(POLL_INTERVAL)
    raise TimeoutError(f"no matching reply in chat {entity} within {timeout}s")

async def _follow_button(msg, needle, client=None):
    """Find a button by partial text and ACTIVATE it properly.
    - URL buttons deep-linking to a bot (t.me/<bot>?start=<payload>): send
      '/start <payload>' to that bot — a bare click fires plain /start, which
      only gets the bot's generic welcome instead of the linked content.
      Returns (url, button, bot_username) so callers can learn WHICH bot
      this deep link addressed (used for per-target LINK_BOT discovery).
    - other URL buttons: return (url, button, None).
    - callback buttons: real msg.click(). Returns (result, button, None)."""
    found = find_button(msg, needle)
    if not found:
        raise RuntimeError(f"button '{needle}' not found")
    r, c, b = found
    url = getattr(b, "url", None)
    if url:
        bot, payload = parse_tg_start(url)
        if bot and client is not None:
            await client.send_message(bot, f"/start {payload}" if payload else "/start")
            return url, b, bot
        return url, b, bot
    res = await msg.click(i=c, j=r)
    return res, b, None


class BypassFailed(Exception):
    """One bypass endpoint didn't come back with a usable link (timeout,
    unresolvable, reply without a t.me deep link). process_post catches this
    and falls through to the ALT bypass endpoint (/altbypass)."""
    pass


async def _stage(name, txt):
    """v39: record a worker's stage. With a worker name (parallel mode) it
    goes to state.workers[name] so workers don't clobber each other; without
    one (single-account path) it updates the legacy global state.stage
    exactly like the original code, so /status behaves as before."""
    if name:
        state.workers[name] = txt
    else:
        state.stage = txt
    logboard.stage(name, txt)  # v65: the live log board shows this detail


async def _wait_for_waittime(worker_name, wait_time, wait_start, msg_id):
    """v59: hold before following the bypassed link. The clock started when the
    LINK_BOT handed over its short link (wait_start). If that was already >=
    wait_time seconds ago (a slow bypass bot), follow IMMEDIATELY — the wait is
    a MINIMUM age for the link, never an extra delay on top of a slow bypass.
    Sleeps in 2s slices so /skip and /pause stay responsive mid-wait, and
    /status shows the countdown."""
    if not wait_time or not wait_start:
        return
    remaining = wait_time - (time.time() - wait_start)
    if remaining <= 0:
        return
    log.info("post %s: waittime — holding %ss before following the bypassed link "
             "(link is %ss old, minimum %ss)", msg_id, int(remaining + 0.5),
             int(time.time() - wait_start), wait_time)
    while remaining > 0:
        if state.abort:
            raise Abort()
        logboard.waiting(worker_name, remaining)
        await _stage(worker_name,
                     f"waittime: following bypassed link in {int(remaining)}s")
        await asyncio.sleep(min(remaining, 2.0))
        remaining = wait_time - (time.time() - wait_start)
    logboard.busy(worker_name, "scraping")


async def _bypass_once(client, endpoint, short_link, link_bot, msg, worker_name=None,
                       wait_time=0, wait_start=None):
    """v59: wait_time/wait_start — hold the bypassed link until the LINK_BOT's
    short link is at least wait_time seconds old before following it.
    Send short_link to ONE bypass endpoint and follow the result.
    - BOT endpoint (e.g. @dex_fekkyeww_bot): replies in DM with a formatted
      message — the bypassed link is the t.me/?start=... URL in its text.
    - GROUP endpoint: someone tags with an 'Open link' BUTTON — clicked.
    Returns (link_bot, base_f) — link_bot may CHANGE if the bypassed link /
    Open button addresses a different bot than the Download one.
    Raises BypassFailed (never Abort — aborts always propagate)."""
    try:
        ent = await client.get_entity(endpoint)
    except Exception as e:
        raise BypassFailed(f"can't resolve {endpoint}: {e}")
    is_bot = isinstance(ent, User) and getattr(ent, "bot", False)
    await _stage(worker_name, f"waiting bypass {'bot' if is_bot else 'group'} reply ({endpoint})")
    sent = await client.send_message(endpoint, short_link)
    # v55: catch-up — if the endpoint already replied (fast bot, or the caller
    # was stuck in a config/paused wait so the baseline is stale), grab the
    # NEWEST matching reply right now instead of starting a fresh 60s poll
    # over a window that has already scrolled past.
    try:
        recent = await client.get_messages(endpoint, limit=30, min_id=sent.id)
        recent = sorted([m for m in recent if m and m.id > sent.id], key=lambda x: x.id)
    except Exception:
        recent = []
    def _ok(m):
        if is_bot:
            return not getattr(m, "out", False) and bool(_bypass_starts(m))
        return bool(find_button(m, BTN_OPEN_LINK))
    bm = next((m for m in reversed(recent) if _ok(m)), None)
    if bm is None:
        try:
            if is_bot:
                bm = await _wait_bypass_reply(client, endpoint, sent.id, WAIT_BYPASS_REPLY)
            else:
                bm = await _wait_new(client, endpoint, sent.id, WAIT_BYPASS_REPLY,
                                     need_button=BTN_OPEN_LINK)
        except Abort:
            raise
        except Exception as e:
            # v56: log WHAT the endpoint actually showed us — message ids,
            # first 120 chars, entity/button TYPE NAMES — so the next failure
            # log says exactly which message shape Telethon saw.
            try:
                seen = await client.get_messages(endpoint, limit=6, min_id=sent.id)
                for sm_ in [x for x in (seen or []) if x]:
                    log.warning(
                        "bypass-debug %s msg %s: text=%r entities=%s buttons=%s",
                        endpoint, sm_.id, (sm_.text or "")[:120],
                        [type(x).__name__ for x in (sm_.entities or [])],
                        [type(b).__name__ for row in (sm_.buttons or [])
                         for b in (row or [])])
            except Exception:
                pass
            raise BypassFailed(f"{endpoint}: {e}")

    if is_bot:
        # formatted reply, e.g. '◈ Bypassed Link ➤ https://t.me/<bot>?start=...'
        # — harvest every Telegram deep link; prefer the LAST one (that IS the
        # bypassed one); '@credit' usernames are not links so they are ignored.
        # v54: harvest from text AND entities AND buttons (collapsible-quote /
        # inline-hyperlink replies, Tobi-Bypass-Bot style).
        # v64: every official host/form normalises to (bot, payload) inside
        # _bypass_starts, so the raw URL shape never reaches this point and the
        # case-sensitive payload keeps its exact mixed case.
        starts = _bypass_starts(bm)
        if not starts:
            raise BypassFailed(f"bypass bot {endpoint} replied with no Telegram start link")
        new_bot, payload_in = starts[-1]
        log.info("post %s: bypass bot %s returned deep link -> @%s",
                 msg.id, endpoint, new_bot)
        if new_bot != link_bot:
            link_bot = new_bot
        # v59: don't follow a link that's too fresh — wait out the rest
        await _wait_for_waittime(worker_name, wait_time, wait_start, msg.id)
        base_f = await _last_id(client, link_bot)
        await _stage(worker_name, f"opening bypassed link at @{link_bot}")
        await client.send_message(link_bot,
                                   f"/start {payload_in}" if payload_in else "/start")
        return link_bot, base_f

    # GROUP path — click the tagged 'Open link' button (original behavior).
    # v42: base_f is taken AFTER the button is followed — with caption-mode
    # targets link_bot can still be unknown (None) here, so computing it
    # before the click was impossible; the open_bot result resolves the bot.
    # v59: same wait applies before clicking the group's Open link button
    await _wait_for_waittime(worker_name, wait_time, wait_start, msg.id)
    await _stage(worker_name, f"clicking Open link (back to @{link_bot})")
    _, _, open_bot = await _follow_button(bm, BTN_OPEN_LINK, client)
    if open_bot and open_bot != link_bot:
        log.info("post %s: Open link routes to @%s (not @%s) — switching",
                 msg.id, open_bot, link_bot)
        link_bot = open_bot
    if not link_bot:
        raise BypassFailed("Open link button didn't reveal a bot to continue with")
    base_f = await _last_id(client, link_bot)
    return link_bot, base_f


async def _alert_admins(text):
    """v39: DM the ⚠️ alert to the owner (ADMIN_USER_ID) AND every admin from
    /addadmin, via the CONTROL BOT (botapi.bot) when it's online; falls back
    to the userbot's DM otherwise. One failure for one recipient never blocks
    the others. NOTE: a control bot can only DM users who have /start'ed it
    at least once — the owner has; added admins should too."""
    import botapi
    ctl = getattr(botapi, "bot", None)
    async def _dm(uid):
        if ctl is not None:
            try:
                await ctl.send_message(uid, text, parse_mode="md")
                return True
            except Exception as e:
                log.warning("control-bot alert DM to %s failed (%s) — userbot fallback", uid, e)
        try:
            client = state.scrape_client
            if client is not None:
                await client.send_message(uid, text, parse_mode="md")
                return True
        except Exception as e:
            log.warning("userbot alert DM to %s failed: %s", uid, e)
        return False
    sent = False
    if ADMIN_USER_ID:
        sent = await _dm(ADMIN_USER_ID) or sent
    for a in await DB.get_admins():
        if a != ADMIN_USER_ID:
            sent = await _dm(a) or sent
    if not sent:
        log.warning("admin alert could not be delivered to anyone: %s", text[:120])


async def _alert_bypass_failure(short_link, endpoint, worker_name, target, msg_id, reason):
    """v39: instant ⚠️ Bypass Failure Alert when a bypass endpoint fails its
    2nd attempt (or yields an invalid response), in the owner's format."""
    await _alert_admins(
        "⚠️ **Bypass Failure Alert**\n"
        f"• **Failed Link:** `{short_link}`\n"
        f"• **Bypass Bot:** `@{endpoint}`\n"
        f"• **Userbot Used:** `{worker_name or 'main'}`\n"
        f"• **Target Channel:** `{target}`\n"
        f"• **Post Msg ID:** `{msg_id}`\n"
        f"• **Reason:** {str(reason)[:200]}")
    log.warning("bypass failure alert sent: post %s link %s via %s", msg_id, short_link, endpoint)


async def _bypass_chain(client, short_link, link_bot, msg, cfg, target, worker_name=None,
                        wait_time=0, wait_start=None):
    """v39: route the short link to its bypass endpoint and run it.
    ROUTING: if the link's domain matches a /domainbypass rule, ONLY that
    designated endpoint handles the link (other pool bots are NOT tried for
    it). Otherwise every pool bot from /bypass + /addbypass is tried in list
    order, then /altbypass as the last-resort fallback.
    RETRY: each endpoint gets 2 attempts (initial + 1 retry); on the 2nd
    failure an instant ⚠️ admin alert fires, then the chain moves on.
    Raises BypassFailed when every candidate failed."""
    rules = await DB.get_bypass_domains()
    designated = match_domain_rule(short_link, rules)
    if designated is not None:
        candidates = [designated]
        log.info("post %s: domain rule routes %s -> %s", msg.id, short_link, designated)
    else:
        candidates = list(await DB.get_bypass_pool())
        if not candidates and cfg.get("bypass_id") is not None:
            candidates = [cfg["bypass_id"]]  # safety net if pool migration hasn't run
        alt = cfg.get("alt_bypass_id")
        if alt is not None and alt not in candidates:
            candidates.append(alt)
    candidates = [c for c in candidates if c is not None]
    if not candidates:
        raise BypassFailed("no bypass endpoints configured (/bypass or /addbypass)")
    last_err = None
    for endpoint in candidates:
        for attempt in (1, 2):
            if state.abort:
                raise Abort()
            try:
                return await _bypass_once(client, endpoint, short_link,
                                          link_bot, msg, worker_name,
                                          wait_time, wait_start)
            except Abort:
                raise
            except BypassFailed as e:
                last_err = e
                log.warning("post %s: bypass %s attempt %d/2 failed (%s)",
                            msg.id, endpoint, attempt, e)
        await _alert_bypass_failure(short_link, endpoint, worker_name,
                                    target, msg.id, last_err)
        if designated is None:
            continue  # try the next pool bot
        break       # domain rule: ONLY the designated endpoint handles this link
    raise BypassFailed(f"all bypass endpoints failed (last: {last_err})")


async def _alert_admin(client, target, msg, reason):
    """DM the owner (ADMIN_USER_ID) when BOTH bypass endpoints failed —
    includes a tappable post link so it can be checked in one tap.
    v39: routed through _alert_admins so owner + added admins all get it."""
    tid = str(target)
    if tid.startswith("-100"):
        link = f"https://t.me/c/{tid[4:]}/{msg.id}"
    else:
        link = f"https://t.me/{tid.lstrip('@')}/{msg.id}"
    await _alert_admins(
        f"\U0001F6A8 BYPASS FAILED — post needs attention\n"
        f"Target: {target}\nPost: {link}\nReason: {reason}")
    log.info("admin alerted for post %s", msg.id)


async def _collect_media(client, entity, after_id, max_wait=90, quiet=5):
    """Collect EVERYTHING the media bot sends after after_id — videos, srt,
    photos, stickers, AND text-only messages — stopping after a `quiet`-second
    gap or max_wait. The only thing excluded is our own '/start' trigger.
    v17 fix: the media bot posts its decorative stickers/text INSTANTLY but
    takes many seconds to upload the actual video files (hundreds of MB).
    A bare quiet-timer fired in the gap between the sticker burst and the
    first video upload, and the DB channel silently got ONLY the stickers.
    The quiet timer now only counts once at least one VIDEO has arrived,
    and a collection with ZERO videos raises instead of archiving junk.
    v21: text messages collected too (owner wants a full mirror of the bot's
    response, including its notes/warnings like the 12h-deletion notice)."""
    media, top, last_seen = [], after_id, time.time()
    saw_video = False
    deadline = time.time() + max_wait
    while time.time() < deadline:
        if state.abort:
            raise Abort()
        msgs = await client.get_messages(entity, limit=20, min_id=after_id)
        for m in sorted([m for m in msgs if m and m.id > top], key=lambda x: x.id):
            top = max(top, m.id)
            # skip OUR OWN trigger message (/start <payload>) — everything
            # else the chat gained is the bot's delivery and gets mirrored
            if (not (m.media or m.photo or m.document or m.video or m.sticker)
                    and norm(m.text or "").startswith("/start")):
                continue
            # collect EVERYTHING: media messages AND text-only messages
            if (m.media or m.photo or m.document or m.video or m.sticker
                    or (m.text or "").strip()):
                media.append(m)
                last_seen = time.time()
                if is_video_msg(m):
                    saw_video = True
        # quiet-gap break is armed ONLY after a video is in hand — otherwise
        # the fast sticker burst ends collection before videos finish uploading
        if media and saw_video and time.time() - last_seen > quiet:
            break
        await asyncio.sleep(POLL_INTERVAL)
    if media and not saw_video:
        raise RuntimeError(
            f"@{entity} sent {len(media)} message(s) but NO video within "
            f"{max_wait}s (stickers/text only) — not archiving this post")
    return media

def _peek_link_bot(msg, needle=None):
    """Read the LINK_BOT username from the link button's URL WITHOUT clicking
    it. v51: `needle` = the target's custom button text (link_trigger); default
    stays BTN_DOWNLOAD."""
    found = find_button(msg, needle or BTN_DOWNLOAD)
    if not found:
        return None
    _, _, b = found
    url = getattr(b, "url", None) or ""
    bot, _ = parse_tg_start(url)
    return bot


async def process_post(client, cfg, msg, worker_name=None):
    """worker_name (v39): set when running under the parallel dispatcher in
    bot.py — stages then go to state.workers[name] instead of the global
    state.stage so parallel workers don't clobber each other."""
    target, bypass, dbc = cfg["target_id"], cfg.get("bypass_id"), cfg["db_id"]
    link_mode = cfg.get("link_mode") or "button"          # v42
    link_trigger = cfg.get("link_trigger")                # v42
    wait_time = int(cfg.get("wait_time") or 0)            # v59: per-target wait (s)
    wait_start = None                                     # v59: stamped at short-link capture

    # v65: tell the live log board what this worker just picked up. This is a
    # dict write — the board posts through the Bot API, so no userbot call is
    # ever spent on the board and nothing here can slow the flow down.
    logboard.busy(worker_name, "scraping", post_id=msg.id,
                  post_link=logboard.post_link(target, msg.id),
                  target=getattr(getattr(msg, "chat", None), "title", None))
    if not worker_name:
        state.current_post = msg.id

    if link_mode == "caption":
        # v42: the download URL is an EMBEDDED hyperlink inside the caption
        # text (no inline button at all). The exact trigger text carries a
        # hidden URL (MessageEntityTextUrl). Two forms are handled:
        #  - t.me/<LINK_BOT>?start=<payload>  -> same deep-link path as a
        #    Download button: /start the bot and pull the Short link message;
        #  - any other URL                   -> it IS the short link already:
        #    skip steps 1-3 and go straight to the bypass chain.
        link_bot = None
        if not link_trigger:
            raise RuntimeError("target link_mode is 'caption' but no trigger text is "
                               "configured — set it with /targatelinkmode <n> caption <text>")
        cap_url = find_caption_url(msg, link_trigger)
        if not cap_url:
            raise RuntimeError(f"caption trigger {link_trigger!r} carries no embedded link "
                               f"in post {msg.id} (rename? update /targatelinkmode)")
        log.info("post %s: caption link found behind %r -> %s", msg.id, link_trigger, cap_url)
        cb, payload = parse_tg_start(cap_url)
        if cb:
            link_bot = cb
            await _stage(worker_name, f"opening caption deep link (LINK_BOT=@{link_bot})")
            base_f = await _last_id(client, link_bot)
            await client.send_message(link_bot, f"/start {payload}" if payload else "/start")
            await asyncio.sleep(STEP_DELAY)
            # 2/3) identical to button mode — LINK_BOT replies with the Short
            #      link message; activate it / take the link from the text
            await _stage(worker_name, f"waiting @{link_bot} short-link message")
            labels = await _link_btn_labels()
            fm = None
            for attempt in (1, 2):
                try:
                    fm = await _wait_new(client, link_bot, base_f, WAIT_BOT_REPLY,
                                         need_button=labels)
                except TimeoutError:
                    try:
                        fm = await _wait_new(client, link_bot, base_f, 10,
                                             need_text="http")
                    except TimeoutError:
                        fm = None  # welcome-only round -> retry nudge
                if fm:
                    break
                if attempt == 1:
                    await client.send_message(link_bot, "/start")
                    base_f = await _last_id(client, link_bot)
            if not fm:
                raise RuntimeError(
                    f"@{link_bot} sent neither a link button nor a link "
                    f"(wanted one of {labels} — add the new label with /linkbutton)")
            await _stage(worker_name, "getting short link")
            short_link = first_url(fm.text or "")
            if not short_link:
                res, b, _ = await _follow_button(fm, labels, client)
                short_link = getattr(b, "url", None) or (
                    res if isinstance(res, str) and "http" in res else None)
            if not short_link:
                lm = await _wait_new(client, link_bot,
                                     await _last_id(client, link_bot),
                                     WAIT_BOT_REPLY, need_text="http")
                short_link = first_url(lm.text)
            if not short_link:
                raise RuntimeError("could not capture short link")
            wait_start = time.time()  # v59: LINK_BOT just gave the short link
        else:
            short_link = cap_url
            wait_start = time.time()  # v59: the caption itself held the short link
            log.info("post %s: caption link is the short link itself (no LINK_BOT hop)",
                     msg.id)
        await asyncio.sleep(STEP_DELAY)
    else:
        # LINK_BOT is DISCOVERED from THIS post's Download button (per target).
        # The env-var FUBUKI_BOT stays only as a last-resort fallback for weird
        # posts where the button isn't a t.me deep link.
        link_bot = _peek_link_bot(msg, link_trigger) or FUBUKI_BOT
        if not link_bot:
            raise RuntimeError(
                "Download button carries no t.me/<bot>?start=... link and no "
                "FUBUKI_BOT fallback is set — cannot determine LINK_BOT for this post")
        log.info("post %s: LINK_BOT=@%s (from Download button)", msg.id, link_bot)

        # 1) click Download on the target post — WITH its start payload, so LINK_BOT
        #    serves the linked content instead of its generic welcome message
        await _stage(worker_name, f"clicking Download (LINK_BOT=@{link_bot})")
        base_f = await _last_id(client, link_bot)
        # v51: custom button text (link_trigger) or the default Download
        _, _, followed_bot = await _follow_button(msg, link_trigger or BTN_DOWNLOAD, client)
        if followed_bot and followed_bot != link_bot:
            # button URL parsed differently than the peek — trust the follow result
            link_bot = followed_bot
            base_f = await _last_id(client, link_bot)

        await asyncio.sleep(STEP_DELAY)

        # 2) LINK_BOT sends the linked message (Short link button) — or a link in
        #    text; if it answered with the generic welcome, re-send /start once
        await _stage(worker_name, f"waiting @{link_bot} short-link message")
        labels = await _link_btn_labels()
        fm = None
        for attempt in (1, 2):
            try:
                fm = await _wait_new(client, link_bot, base_f, WAIT_BOT_REPLY,
                                     need_button=labels)
            except TimeoutError:
                try:
                    fm = await _wait_new(client, link_bot, base_f, 10, need_text="http")
                except TimeoutError:
                    fm = None  # welcome-only round -> fall through to the retry nudge
            if fm:
                break
            if attempt == 1:
                await client.send_message(link_bot, "/start")  # nudge after welcome
                base_f = await _last_id(client, link_bot)
        if not fm:
            raise RuntimeError(
                f"@{link_bot} sent neither a link button nor a link "
                f"(wanted one of {labels} — add the new label with /linkbutton)")

        # 3) activate 'Short link' (or take the link straight from the text)
        await _stage(worker_name, "getting short link")
        short_link = first_url(fm.text or "")
        if not short_link:
            res, b, _ = await _follow_button(fm, labels, client)
            short_link = getattr(b, "url", None) or (res if isinstance(res, str) and "http" in res else None)
        if not short_link:
            lm = await _wait_new(client, link_bot, await _last_id(client, link_bot),
                                 WAIT_BOT_REPLY, need_text="http")
            short_link = first_url(lm.text)
        if not short_link:
            raise RuntimeError("could not capture short link")
        wait_start = time.time()  # v59: LINK_BOT just gave the short link

        await asyncio.sleep(STEP_DELAY)

    # 4) v39: bypass ROUTING + RETRY + ALERT. (v42 caption mode lands here
    #    too — link_bot may be None if the caption held the short link itself,
    #    which the bypass result resolves below.) The short link's domain picks
    #    its endpoint: a /domainbypass rule sends it ONLY to that bot; every
    #    other link tries each pool bot (/bypass + /addbypass) in order, then
    #    /altbypass as the last resort. Each endpoint gets 2 attempts; a 2nd
    #    failure fires an instant ⚠️ admin alert. If the whole chain fails,
    #    the owner gets the old tappable-post-link DM and the post raises, so
    #    the scrape loop skips it per the existing error policy.
    try:
        link_bot, base_f = await _bypass_chain(client, short_link, link_bot,
                                               msg, cfg, target, worker_name,
                                               wait_time, wait_start)
    except BypassFailed as e:
        await _alert_admin(client, target, msg, e)
        raise RuntimeError(f"all bypass endpoints failed ({e}) — admin alerted")

    await asyncio.sleep(STEP_DELAY)

    # 6) LINK_BOT replies 'Here is your link https://t.me/<MEDIA_BOT>?start=...'
    # v46.3 HYBRID: some link bots skip the MEDIA_BOT hop entirely and post the
    # video(s) themselves (e.g. @Hanimes_nation_bot). Detect that: after the
    # bypass, if the link bot has already delivered video files, collect them
    # DIRECTLY from the link bot and forward to DB — no 'final link' needed.
    await _stage(worker_name, f"waiting @{link_bot} final link")
    media = None
    fm2 = None
    try:
        # v64: any official Telegram host counts here, not just t.me.
        fm2 = await _wait_new(client, link_bot, base_f, WAIT_BOT_REPLY,
                              need_tg_link=True)
    except TimeoutError:
        fm2 = None
    if fm2 is not None and any(is_video_msg(mm) for mm in [fm2]):
        # the 'final' message itself IS a video — treat link bot as media bot
        log.info("post %s: @%s replied WITH video(s) — hybrid direct-media mode",
                 msg.id, link_bot)
        media = [fm2] + await _collect_media(client, link_bot, fm2.id)
        bot = link_bot
        payload = None
    else:
        bot, payload = parse_tg_start(fm2.text if fm2 else "")
        if not bot:
            # no deep link in the final text — maybe the link bot is uploading
            # videos right now. Collect whatever arrived since base_f; if any
            # video is in there, use it directly instead of failing.
            direct = await _collect_media(client, link_bot, base_f)
            if any(is_video_msg(mm) for mm in direct):
                log.info("post %s: @%s gave no t.me link but DID send video(s) "
                         "— hybrid direct-media mode", msg.id, link_bot)
                media = direct
                bot = link_bot
                payload = None
            else:
                # last resort: env-var MEDIA_BOT (kept for backward compat)
                bot = MEDIA_BOT
                payload = None
                if not bot:
                    raise RuntimeError(
                        f"no t.me start link in @{link_bot} final message, "
                        f"no direct videos, and no MEDIA_BOT fallback set")
    if media is None:
        log.info("post %s: MEDIA_BOT=@%s (from @%s final link)", msg.id, bot, link_bot)
        await asyncio.sleep(STEP_DELAY)
        # 7) open Rias bot -> collect video(s) + .srt
        await _stage(worker_name, f"collecting media from @{bot}")
        base = await _last_id(client, bot)
        await client.send_message(bot, f"/start {payload}" if payload else "/start")
        media = await _collect_media(client, bot, base)
    else:
        log.info("post %s: collected %d message(s) directly from @%s",
                 msg.id, len(media), bot)
    # a video message has BOTH .video and .document — exclude videos from
    # the document list or every video gets sent twice (vid1,vid1,vid2,vid2)
    vids = [m for m in media if is_video_msg(m)]
    srts = [m for m in media if is_srt_msg(m)]
    # v42: /keepimages OFF — discard EVERY image the media bot sent (photos
    # and image-mime documents, with or without caption) before building
    # `other`; nothing is forwarded to the DB. Default ON = original behavior.
    keep_images = await DB.get_keep_images()
    if not keep_images:
        dropped = [m for m in media
                   if not is_video_msg(m) and not is_srt_msg(m) and is_image_msg(m)]
        if dropped:
            media = [m for m in media if m not in dropped]
            log.info("post %s: /keepimages OFF — discarded %d image(s) from @%s",
                     msg.id, len(dropped), bot)
    # v32: skip EVERY image-with-caption the media bot sends. Target bots echo
    # the cover image (and sometimes extra image cards) with captions — the
    # real cover post is already delivered from the TARGET channel by
    # send_cover() below, which this filter never touches. An image = photo
    # OR image-mime document (spoiler images arrive as documents). Videos and
    # .srt are excluded above and are NEVER skipped; text-only notes stay;
    # caption-less images stay.
    other = []
    skipped_img = 0
    for m in media:
        if is_video_msg(m) or is_srt_msg(m):
            continue
        is_image = bool(getattr(m, "photo", None)) or (
            getattr(m, "document", None) is not None and
            (getattr(m.document, "mime_type", "") or "").lower().startswith("image/"))
        if is_image and (getattr(m, "message", "") or "").strip():
            skipped_img += 1
            continue
        other.append(m)
    if skipped_img:
        log.info("post %s: skipped %d bot image(s) with caption (cover comes from target channel)",
                 msg.id, skipped_img)
    if not media:
        raise RuntimeError("bot sent no media")
    log.info("collected %d msg(s): %d video + %d srt + %d other",
             len(media), len(vids), len(srts), len(other))

    await asyncio.sleep(STEP_DELAY)

    # 8) DB channel: cover post FIRST, then videos + srt — delivered as ONE
    #    serialized bundle (v39). With parallel userbots, the per-DB lock in
    #    forwarder.deliver_post_bundle guarantees this post's cover + all its
    #    media land together before the next post's bundle starts — no
    #    interleaving in DB, and DB2 inherits the same order via botapi's own
    #    per-DB mirror lock.
    bundle = vids + srts + other
    _del_what = f"delivering post {msg.id} (cover+{len(bundle)} media) to DB"
    if worker_name:
        state.workers[worker_name] = _del_what
    else:
        state.stage = _del_what
    logboard.stage(worker_name, _del_what)  # v65: board detail
    await forwarder.deliver_post_bundle(client, target, msg, bot, bundle, dbc)

    await DB.incr("posts_done"); await DB.incr("videos_sent", len(vids)); await DB.incr("srt_sent", len(srts))
    if other:
        await DB.incr("other_sent", len(other))
    await DB.set_last_post(target, msg.id)
    # v65: cache the target's title + latest post link for /waittime (free —
    # the post is already in hand, so listing never needs a userbot)
    try:
        await DB.set_target_meta(target, title=getattr(getattr(msg, "chat", None), "title", None),
                                 link=logboard.post_link(target, msg.id))
    except Exception:
        pass
    if worker_name:
        state.workers[worker_name] = "idle"
    else:
        state.stage = "idle"
    logboard.idle(worker_name)
