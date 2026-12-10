================================================================================
v65 - LIVE LOG-CHANNEL BOARD · /generatesession · /waittime TITLES + BATCH SET
================================================================================
Files changed: bot.py, botapi.py, db.py, flow.py (README.md, README_PATCH.txt
updated). NEW files: logboard.py, sessionwizard.py. Upload all six Python files
to the repo root and redeploy Render. No Mongo migration and no environment
change: the new per-target cache fields (title / link / link_ts) appear by
themselves on old targets, and the log channel is switched on at runtime.

1) LIVE LOG BOARD — /addlogchannel · /removelogchannel
- /addlogchannel <channel id | @username | any message link from it> verifies
  the BOT can actually post there, posts ONE board message and remembers it.
  Bare /addlogchannel shows the current state (set / not set, channel, board
  message id, whether work is running, last post error).
- The board shows what EVERY userbot is doing right now, one row each:
  "Userbot 1: scraping" + the post link + its target title, "Userbot 2:
  waiting 102s" (the live /waittime countdown), "Userbot 3: idle".
- ONE message, EDITED in place, every 15 s, and ONLY while at least one userbot
  is working. When the last one stops it is edited once to a "finished <time>
  UTC — nothing is running" line (with the last post link) and then stays
  silent; the same message starts updating again when the next post starts.
  New messages are never produced while work runs — if the message is deleted
  by hand, one new one is created and that becomes the board.
- It is posted through the Bot API with BOT_TOKEN: the bot account, never a
  userbot. The workers only WRITE state (a dict write); the board reads it.
  No userbot call is spent on the board and a dead channel can never slow or
  block the scraper.
- A userbot that stops publishing (crash / killed post) stops counting as busy
  after 5 minutes, so the board can never claim work that is not happening.
- If the bot loses posting rights the failure is retried after 5 minutes and
  the admin gets ONE DM per hour saying the board cannot post there.
- /removelogchannel deletes the board message (best effort), unsets the
  channel and confirms; the scraper keeps running.
- Both commands are admin-only (owner + /addadmin).

2) /generatesession — Telethon StringSession wizard (private chat only)
- Steps, one message each: API ID -> API HASH -> phone (+country code) -> OTP
  -> 2FA password ONLY when Telegram raises SessionPasswordNeededError -> the
  session string. Exactly Telethon's own sequence: a FRESH
  TelegramClient(StringSession(), api_id, api_hash), connect,
  send_code_request(phone), sign_in(phone=…, code=…, phone_code_hash=sent.
  phone_code_hash), and sign_in(password=…) for 2FA. The running userbot
  sessions in the env are never touched or reused.
- The string arrives in a <pre> block so it copies in one tap; if it would
  exceed one message it is sent as plain text instead (still one tap).
- Every value is validated (API id numeric, hash 32 hex, phone international,
  code digits) and a bad answer keeps the same step with a hint instead of
  failing the wizard.
- api_id, api_hash, phone, OTP and password live only in memory, are never
  echoed back and never logged. After the string is shown the wizard schedules
  deletion of its prompts AND of your messages carrying those values after
  2 minutes (best effort). If Telegram refuses to delete one of your messages
  the bot says so plainly, in a message that is not itself deleted.
- 5 minutes of inactivity times the wizard out and purges it at once; /cancel
  purges immediately. The state is cleared on every exit path.
- Refused in a group: the bot can only delete messages in the private chat.

3) /waittime
- The list now reads "1 — <title linked to the channel's latest post> — 102s"
  and it is built from MongoDB only: no userbot call, no Bot API call. The
  title + post link are cached while a userbot is already working — every
  scraped post, and every scan pass (the pass already reads the newest message
  to check channel access, so the link is free).
- A target with nothing cached yet shows its id plus "(no title/link cached
  yet)"; /waittime refresh re-reads the TITLES through the Bot API getChat (a
  bot call, never a userbot) and leaves the post links alone (only the scraper
  writes those).
- Setting keeps the old single form /waittime <n> <secs> and adds batch:
  /waittime 30 29 34 - 100s sets 100 s on targets 30, 29 and 34 ("=", ":" and
  "to" work as the separator too; a trailing "s" is fine; 0 = instant).
  Ambiguous input (/waittime 30 29 34 100, a lone number, two values after the
  separator, an unknown target number) is refused with a usage line instead of
  guessing. Duplicate numbers collapse; nothing is written unless the whole
  line is valid.

4) BUG / QUALITY PASS
- A pending wizard prompt survived a different command: the next plain message
  was silently eaten (an abandoned /target wizard could swallow a /waittime
  value). Any new command now ends the old prompt.
- In multi-userbot mode process_post wrote the GLOBAL stage in several places,
  so /status and /progress showed whichever worker wrote last. Every stage now
  goes through the per-worker recorder.
- db.set_target_wait_time returns None for a target that no longer exists and
  /waittime ignored it ("set" for nothing). It now checks and reports.
- The new title/link cache is written with a targeted update (arrayFilters on
  the target id), not by rewriting the targets list, so a cache refresh can
  never drop a pause flag or wait time saved at the same moment. Old target
  shapes are migrated on the first write.
- HTML safety: titles are escaped in the board and in /waittime (a channel
  title with < or & could break the message).
- state.current_post is no longer left stale by parallel workers (only the
  single-account path writes it).

KNOWN, NOT REWRITTEN (reported, not changed)
- The board is process memory: after a Render restart it starts empty and says
  "nothing is running" until the first post of the new process.
- Pause / wait time / link-mode changes still read-modify-write the targets
  document; two admin commands fired in the same instant can still drop one
  (pre-existing behaviour, out of scope for this pass).
- A target the bot is not a member of keeps the title cached from the scrape;
  /waittime refresh cannot read it from the Bot API.

TESTED
- 127 sandbox tests pass on this tree (80 of them new for v65): the board
  lifecycle (1 send + N edits, silence when idle, finished line, recreated
  message, attach/detach/status), escaping, staleness, every /waittime parse
  form, the linked-title listing, the full /generatesession happy path + 2FA +
  wrong OTP + timeout + cancel + undeletable messages + "values never logged",
  and the flow publishing the post link and a decreasing waittime countdown.
- The 47 v64 tests still pass (all four Telegram link hosts, the /targets
  keyboard, the full mocked post chain), so the v64 fixes are intact.
- The new tests fail on a pristine v64 checkout (34 assertion failures plus
the two new modules missing), so they do reproduce the new behaviour.
- Telegram I/O (both MTProto and the Bot API), Render and MongoDB were mocked,
  not exercised live: no real userbot, no real bot token, no real Mongo.

================================================================================
v64 - EVERY OFFICIAL TELEGRAM LINK DOMAIN + 3-WIDE /targets KEYBOARD
================================================================================
Files changed: scraper.py, flow.py, richboard.py (README.md, README_PATCH.txt
updated). Replace all three Python files in the repo root and redeploy Render.
No Mongo migration, environment change, laptop update or bridge reinstall.

BYPASS LINKS (t.me / telegram.me / telegram.dog / telegram.org)
- The bypass bot's reply may serve the same deep link on any official Telegram
  host. It now parses on all of them, with or without https://, with or without
  a leading www., with the payload in the ?start= query or in the
  /start/<payload> path, and as the tg://resolve?domain=...&start=... app link.
- Every form is normalised to ONE canonical pair (bot username, payload) inside
  scraper.parse_tg_start / iter_tg_starts before the flow uses it. The payload
  keeps its exact case and bytes and is never logged.
- The same normalisation is used for the Download button, caption-mode links,
  the group's Open-link button, the bypass reply harvest, and LINK_BOT's final
  media-bot link. The final-link wait no longer looks for the literal "t.me/".
- Nothing else is loosened: the username/payload character rules, rejection of
  developer/credit links without a payload, /domainbypass routing, the 2-attempt
  retry + admin alert policy and the existing log stages are unchanged.

/targets KEYBOARD
- 3 Pause/Resume buttons per row instead of 2. The last row keeps only the
  buttons that are left: two targets stay a 2-wide row, a single one stays one
  full-width button, then the Refresh row. Same texts, styles, callbacks,
  numbering and order; the first board and every Refresh/toggle edit share the
  single keyboard builder, so they always agree.

TESTED
- 47 sandbox tests pass on this tree: every accepted/rejected URL form, the
  keyboard layout for 1..34 targets, and a full mocked process_post run in which
  both the bypass bot and the media bot answer on telegram.dog.
- The flow and keyboard tests fail on a pristine checkout of 1df2691, so they
  do reproduce the reported failures.
- Telegram I/O, Render and MongoDB were mocked, not exercised live.

================================================================================
v63 - PER-TARGET DUPLICATE CHECK SWITCH + CLEANER HELP
================================================================================
Files changed: bot.py, botapi.py, db.py (README.md, README_PATCH.txt updated).
Deploy together and restart Render. No migration or environment change.

/disableduplicatescan lists all targets with ON/OFF and /targets numbering.
/disableduplicatescan 9 turns off target 9; /enableduplicatescan 9 restores it.
Admin-only and saved per target. Existing and new targets default to ON.
Changes apply on the next scan pass, not to already checked/queued posts.
OFF skips exact-match and possible-duplicate checks in both worker modes.
DB2 indexing and manual scans still work; toggling does not move the cursor,
erase fingerprints, change other targets, or replay previously skipped posts.
/help now starts with a quick guide and groups commands by task, without
splitting a section between messages. The command menu includes both switches.

================================================================================
v62 - BYPASS REPLIES: TELEGRAM.ME ALIAS + VALID START-LINK MATCHING
================================================================================
Files changed: flow.py, scraper.py (README.md, README_PATCH.txt updated).
Deploy both Python files together to the server repository and redeploy Render.
No Mongo migration, environment change, laptop update or bridge reinstall.

Alex's result uses telegram.me/<bot>?start=... while older harvesting accepted
only t.me. A t.me developer credit then made a successful reply look invalid.
Both domains now work in text, quote/rich blocks, hidden entities and URL/copy
buttons. Payload case is preserved. Developer credits and update links without
start payloads cannot qualify as a completed bypass reply. Pending messages are
re-read so edits can supply the final result; old/outgoing replies are ignored.
Diagnostics report message IDs/counts/shapes, without logging start payloads.
Small-cap labels need not be normalized because detection uses URLs, not labels.
Group Open-link handling, waittime, media delivery and DB2 cleaning unchanged.
Existing same-account, same-endpoint reply correlation remains history-based;
this is not a new queue or a concurrency redesign.
Previously failed posts are not automatically replayed: use /goto for the
correct target and earliest failed source post, after stopping current work.
Sandbox tests use real Telethon message/entity/button types and mocked I/O;
no live Telegram, Render or Mongo operations were performed.

================================================================================
v61 - DB2 CAPTIONS: REPLACE TOKEN-LEADING MENTIONS ONLY
================================================================================
Files changed: botapi.py (README.md, README_PATCH.txt updated).
Replace botapi.py in the server repo root and redeploy/restart the bot.
No database migration, environment change, laptop update or bridge reinstall.

@codeReo becomes @NSFW_Universe; code@Reo and d@rkturn remain unchanged.
Mentions at the start of a caption, after whitespace or punctuation still
replace; word characters (Unicode letters, digits, underscores) before @
prevent replacement. Matching Markdown-wrapped handles remain supported.
A bare @ is not a username and is left alone. URL stripping, /avoid,
/replaceword, media delivery, ordering and deduplication are unchanged.
Explicit /avoid and /replaceword rules still apply independently.
Existing DB2 messages are not retroactively edited.

================================================================================
v60 - CONTENT-PROTECTED TARGETS: DOWNLOAD + RE-UPLOAD THE COVER
================================================================================
Files changed: forwarder.py  (README.md, README_PATCH.txt updated). Deploy:
replace forwarder.py in the repo root and redeploy Render. No DB migration, no
env change, no re-auth.

WHY: the render log shows posts 11, 12, 21 and 22 dying with
telethon.errors.rpcerrorlist.ChatForwardsRestrictedError: "You can't forward
messages from a protected chat (caused by SendMediaRequest)" — raised from
forwarder._send_one -> client.send_file while re-sending the COVER BY
REFERENCE. The v42 guard only checked msg.noforwards, which is MISSING when the
channel's 'Restrict saving content' flag was switched ON AFTER the post was
published, so the copy was attempted and Telegram refused it. Each post burned
3 retries x 5s, then failed the whole post — cover AND its media were lost.

WHAT CHANGED (forwarder.py only):
  * download_and_reupload() — the protected path: download the cover media with
    the userbot -> send_file it to the DB channel as a NEW post (same caption,
    same buttons, same spoiler flag; a single document keeps its attributes +
    mime type) -> delete the temp file(s) in `finally`, on success AND failure.
  * _album_group() — if the cover post is an ALBUM (grouped_id), its media
    siblings are fetched and re-uploaded together as one album, so no image of
    the cover post is lost.
  * _send_one() — ChatForwardsRestrictedError is raised IMMEDIATELY (no 3x
    retry, no 15s of pointless 5s sleeps) so the caller can switch paths.
  * send_cover() — protected when msg.noforwards OR the target already refused
    once; a refusal from the by-reference send is caught and re-routed.
  * send_media() — the same fallback per message, so a protected MEDIA chat can
    never kill a post either.
  * _PROTECTED memo — the first refusal marks that target; every later post on
    it goes straight to download + re-upload, with no wasted failed attempt.

NOTE: the DB2 clean mirror keeps working unchanged — the re-uploaded cover is a
normal fresh post in the DB channel, so botapi mirrors it like any other.

================================================================================
v59 - PER-TARGET WAIT TIME (/waittime) — hold the bypassed link until the
      LINK_BOT's link is N seconds old
================================================================================
Files changed: flow.py, bot.py, botapi.py, db.py  (README.md, README_PATCH.txt
updated). Deploy: replace all four files in the repo root and redeploy Render.
No data migration — existing targets default to 0 (instant = old behavior).

WHY: the owner wants the bypassed link followed only after a minimum link age,
not instantly. The clock starts when the LINK_BOT hands over its short link
(e.g. https://arolinks.com/SP8BXP); when the bypass bot answers, the bypassed
link is followed IMMEDIATELY if the link is already >= N seconds old, otherwise
after the remaining seconds. A slow bypass is never delayed further.

WHAT CHANGED:
  * db.py — targets carry wait_time (seconds, default 0) and a new
    set_target_wait_time() setter; all legacy target shapes migrate to 0.
  * bot.py — the per-target cfg picks up wait_time next to link_mode/db2_id.
  * flow.py — wait_start is stamped at short-link capture (button mode + both
    caption paths); _bypass_once holds before following the bypassed link (the
    bot-DM /start AND the group Open-link click), sleeping in 2s slices so
    /skip and /pause stay responsive; /status shows the countdown.
  * botapi.py — /waittime (bare = list every target's wait time;
    /waittime <n> <s> sets one, '120' and '120s' both ok), the /target wizard
    gained a final wait-time step ('0'/'skip' = instant), and /help lists it.

================================================================================
v58 - BYPASS RICH-MESSAGE HARVEST (the REAL fix) + /help chunking
================================================================================
Files changed: flow.py, botapi.py  (README.md, README_PATCH.txt updated).
Deploy: replace both files in the repo root and redeploy Render.

ROOT CAUSE (proven by the /probebypass stringify dump): Tobi Bypass Bot's reply
is a Bot API RICH MESSAGE — message='', entities=[], reply_markup=None, and ALL
content lives in m.rich_message.blocks (PageBlockParagraph / collapsed
PageBlockBlockquote holding the t.me deep link / PageBlockButtonRow with
PageButton.type.url). Every prior fix read the classic (empty) fields. NOT a
font issue, NOT a layer issue (re-auth NOT needed), NOT a clipboard button.

WHAT CHANGED:
  * flow.py _rich_strings()/_harvest_block() — recursively flatten the
    rich_message block tree and harvest every URL/string, including collapsed
    blockquotes and caption-button URLs / copy payloads. Both the reply
    DETECTOR and the link PARSER call _msg_urls(), so both pick this up.
  * botapi.py /help — command list outgrew the 4096-char cap and crashed
    (Unhandled exception on help_cmd); now chunked at 3800 chars.

================================================================================
v57.1 - DIAGNOSTIC FIX (stringify dump + correct LAYER path) + RE-AUTH ACTION
================================================================================
Files changed: bot.py, botapi.py  (README.md, README_PATCH.txt updated).
Deploy: replace both files in the repo root and redeploy Render. Diagnostic-only.

ROOT CAUSE (confirmed): Telethon 1.45.0 runs TL layer 229; Tobi Bypass Bot's
reply carries layer-230+ caption copy_text buttons, so Telegram drops the ENTIRE
message -> text='' entities=[] buttons=[]. THE REAL FIX IS RE-AUTH: regenerate
the StringSession with gen_session.py and update the env var so a fresh auth
negotiates layer 230+.

WHAT CHANGED: startup logs the real layer (correct telethon.tl.alltlobjects
path instead of 'unknown'); /probebypass now dumps every decoded field via
.stringify() instead of a useless repr().

================================================================================
v57 - BYPASS DIAGNOSTIC (startup version log + /probebypass raw dump)
================================================================================
Files changed: bot.py, botapi.py, requirements.txt  (README.md, README_PATCH.txt
updated). Deploy: replace all three in the repo root and redeploy Render. No
data migration. This is a DIAGNOSTIC build — it changes no scraping behavior.

WHY: the build log proves telethon 1.45.0 IS freshly installed, yet the bypass
reply still decodes empty (text='' entities=[] buttons=[]). That rules out an
old-version cache and points at a TL-layer/session decode issue on the userbot
account. We need REAL data on what Telethon decodes, not more guessing.

WHAT CHANGED:
  * bot.py — logs the EXACT running Telethon version + TL layer at startup
    ('TELETHON VERSION x.y · TL layer N'), so the Render log proves what is
    actually loaded.
  * botapi.py — /probebypass command: fetches the bypass bot's newest message
    and replies with its raw repr() (every field Telethon decoded: entity/
    button constructor names, text, reply_markup) + the version/layer line.
  * requirements.txt — telethon floor raised to >=1.45.0 (matches what Render
    installed) so it can never silently fall back to an older wheel.

AFTER DEPLOY: run /probebypass once and paste the dump. The constructor names
in it tell exactly how to extract the bypassed link — the next fix is written
against that real data.

================================================================================
v56 - BYPASS: READ 'COPY LINK' CAPTION BUTTONS (copy_text) + TIMEOUT DEBUG LOG
================================================================================
Files changed: flow.py, requirements.txt  (README.md, README_PATCH.txt
updated). Deploy: replace both files in the repo root and redeploy Render.

WHY: v54 (entities/buttons) + v55 (race/catch-up) were in and it STILL timed
out. The screenshot showed why: Tobi Bypass Bot's reply hides the bypassed
deep link in a COLLAPSED quote block plus a caption 'COPY LINK' button built
with the new Bot API copy_text field. A copy_text button has NO .url — the
link lives in the button's copy payload — so text/entity/url-button
harvesting all came up empty.

WHAT CHANGED:
  * flow.py _msg_urls — also harvests keyboardButtonCopy .text (the COPY LINK
    payload — the bypassed t.me deep link itself), with a raw reply_markup
    fallback in case a brand-new button type empties Telethon's .buttons.
  * flow.py _bypass_once — on timeout it now logs what the endpoint ACTUALLY
    showed: message ids, first 120 chars of text, and entity/button TYPE
    names, so any future failure log pinpoints the shape instead of a bare
    'no matching reply'.
  * requirements.txt — telethon pinned >= 1.39 so Render always builds with a
    version that knows the new caption-button TL types.

================================================================================
v55 - BYPASS REPLY RACE FIX (fast bots scrolled past the poll window)
================================================================================
Files changed: flow.py, config.py  (README.md, README_PATCH.txt updated).
Deploy: replace both files in the repo root and redeploy Render. Optional:
WAIT_BYPASS_REPLY can now be tuned via env (default raised 60 -> 90).

WHY: v54 fixed the PARSING (collapsible-quote / button links) but the bypass
STILL timed out with 'no matching reply in chat ... within 60s'. Root cause
was a RACE, not the font and not the parsing: Tobi Bypass Bot answers in ~1s,
but the caller was often still in the config-wait / all-targets-paused loop,
so the send's baseline id was already stale. The reply landed and scrolled
past the tiny min_id window before the next poll, so the 60s waiter never saw
it — twice per post.

WHAT CHANGED:
  * flow.py _bypass_once — CATCH-UP step: after sending the link, it reads the
    newest recent replies (limit 30) and matches one IMMEDIATELY (bot: a t.me
    deep link in text OR entity/button via _msg_urls; group: the Open link
    button) before falling back to the live 60s poll. An already-arrived reply
    is used on the spot instead of timing out.
  * flow.py _wait_new — polls a wider recent slice (limit 8 -> 30) so a reply
    that arrived mid-gap is still in the window on the next fetch.
  * config.py — WAIT_BYPASS_REPLY default 60 -> 90 (env-tunable), giving slow
    bypass bots a little more room.

================================================================================
v54 - BYPASS LINK HARVEST FROM COLLAPSIBLE QUOTES / BUTTONS + dedup DM fix
================================================================================
Files changed: flow.py, dedup.py  (README.md, README_PATCH.txt updated).
Deploy: replace both files in the repo root and redeploy Render.

WHY: bypass bots like Tobi Bypass Bot reply with the bypassed link inside a
COLLAPSIBLE quote block (inline hyperlink entity) plus an 'OPEN LINK' URL
button — the plain message text contains NO literal 't.me/'. The old harvester
searched text only, so _wait_new(need_text="t.me/") never matched the reply
and every post failed with 'no matching reply in chat ... within 60s' on BOTH
attempts. It was NOT the fancy font (norm() already folds Unicode fonts).

WHAT CHANGED:
  * flow.py _msg_urls() — new duck-typed helper that collects every URL a
    message carries: MessageEntityTextUrl (collapsible quote / inline links)
    and URL buttons (OPEN LINK).
  * _wait_new need_text matcher now ALSO checks entity/button URLs, so the
    reply is detected the moment it arrives instead of timing out.
  * _bypass_once harvests t.me deep links from text + entities + buttons
    (deduped, order kept; raw strings so the case-sensitive ?start= payload
    is preserved). Preference is still the ?start= deep link.
  * dedup.py: 'name _send_admin_dm is not defined' NameError (seen in the
    Render log) fixed — falls back to the log stub when botapi's DM sender
    isn't wired, instead of silently eating POSSIBLE DUPLICATE alerts.

================================================================================
v53 - TRUE PARALLEL SCRAPING (free-slot dispatcher) + COMPACT /stats GLYPHS
================================================================================
Files changed: bot.py, botapi.py  (README.md, README_PATCH.txt updated).
Deploy: replace both files in the repo root and redeploy Render.

WHY: with 2 userbots the log still read "acc1 scraping, acc2 resting" — v39's
dispatcher awaited a WHOLE wave (gather) before starting the next, so the wave
moved at the slowest account's speed and a small backlog never used account 2.
And /stats emoji cells rendered oversized/tall on several clients.

WHAT CHANGED:
  * bot.py _parallel_pass — FREE-SLOT dispatch. The moment any account finishes
    a post it immediately takes the next pending one: acc1 does post 1 WHILE
    acc2 does post 2, continuously, no wave barrier. Flood-parked accounts are
    skipped and rejoin automatically when their cooldown ends; /pause lets
    in-flight posts finish; any break (abort/reset/pause-target) DRAINS
    in-flight posts so the progress watermark never skips one.
  * Cover/video mixing — unchanged and still impossible: forwarder's per-DB
    delivery lock serializes each post's complete bundle (cover FIRST, then
    all media) even while several posts are processed in parallel.
  * /stats — emoji replaced by compact text glyphs: A = admin, :) = member,
    ×× = no access, -- = offline, · = n/a (legend in the footer).

================================================================================
v52.2 - /stats: TIGHTER ROWS + TAPPABLE CHANNEL LINKS
================================================================================
Files changed: richboard.py, botapi.py  (README.md, README_PATCH.txt updated).
Deploy: replace both files in the repo root and redeploy Render.

WHY: the table was too tall (blank padding above/below every row) and you
couldn't jump into a channel from /stats.

WHAT CHANGED:
  * Tighter rows — the separate heading block is dropped (zero gap above row 1)
    and the table is no longer striped, so each row renders at text height with
    no band background / extra spacing. is_compact stays on. The "WORKERS — live
    matrix" title + worker count moved into the footer (page numbers appended
    there too).
  * Tappable channels — every channel title cell is now a LINK: DB and DB2 use
    their cached invite link (minted by the userbot, which is admin there), and
    each private target uses its cached invite / t.me/c/<id>/<last_post> member
    link — any member userbot (and you) can open it straight from the table.

================================================================================
v52.1 - /stats RICH TABLE REDESIGN (channels as ROWS, workers as COLUMNS)
================================================================================
Files changed: botapi.py  (README.md, README_PATCH.txt updated). Deploy:
replace botapi.py in the repo root and redeploy Render. No data migration.

WHY: v52's per-worker emoji matrix wrapped onto multiple lines once targets
grew, the DB/DB2 columns got squeezed off the screen, and the 16-title footer
legend was unreadable — you couldn't tell WHICH userbot was in WHICH channel
or whether it was admin/member.

WHAT CHANGED:
  * /stats is now TRANSPOSED: each target emits up to 3 one-line rows —
    T (target) / DB / D2 — with the channel title inline on the row.
  * Each worker is a fixed-width COLUMN holding exactly ONE emoji per row
    (👑 admin · ✅ member · ❌ no access · · n/a), so nothing ever wraps.
  * The control bot gets its own column (the DB/D2 rows show ITS rights, since
    it posts the clean mirror).
  * Footer shrank to just the worker-number → name(source) map — channel titles
    are inline now, not dumped in the footer.
  * Long target lists are chunked into multiple compact tables (header repeated,
    pages numbered) so Telegram's rich-message size limit can't kill it.
  * Plain-text chunked fallback kept (channel title + T/DB/D2 rows).

================================================================================
v52 - LIVE WORKER SESSIONS (/addworker) + RICH-TABLE /stats (Render bot)
================================================================================
Files changed: db.py, session_manager.py, bot.py, botapi.py, richboard.py
(README.md, README_PATCH.txt updated). Deploy: replace those five files in the
repo root and redeploy Render. No data migration — bot-added sessions live in
the existing config doc (extra_sessions), created on first /addworker.

WHY: adding a scraping account meant editing Render env vars + a redeploy; and
/stats printed one giant plain-text list that errors out once targets grow.

WHAT CHANGED:
  * /addworker <session string> — validates the StringSession (logs it in),
    stores it in Mongo (config.extra_sessions — survives redeploys) and
    attaches it to the live rotation INSTANTLY, no restart. Duplicate strings
    and duplicate accounts are refused; a bad string never touches the pool.
    The checkdm DM watcher is registered on the new worker too.
  * Bare /addworker — lists EVERY worker (profile, id) tagged [env] / [bot#k],
    plus stored-vs-live counts.
  * /removeworker <bot#> — detaches a bot-added worker from the live pool and
    deletes it from Mongo. env workers are still managed on Render.
  * bot.py startup re-attaches stored bot-added sessions after the env ones; a
    stored session that fails login is SKIPPED loudly, never fatal.
  * /stats — now a compact Bot API rich table (InputRichBlockTable via
    richboard.py): one row per worker, emoji matrix (# | Worker | Src |
    Targets | DB | DB2), control-bot row first, numbered target titles in the
    footer. Falls back to a chunked plain-text grid if rich messages are
    rejected. ✅ member · 👑 admin · ❌ no access.

================================================================================
v51 - CUSTOM LINK-BUTTON TEXT PER TARGET (Render bot)
================================================================================
Files changed: scraper.py, flow.py, db.py, botapi.py. Deploy: replace all four
in the repo root and redeploy Render. No data migration — targets without a
custom text behave exactly as before (Download button).

WHY: button mode hard-assumed the post's link button says "Download". Channels
whose button says "Join" / "Watch Now" were never detected as posts at all.

WHAT CHANGED:
  * /target wizard: after you pick Button mode, the bot now asks for the button
    TEXT (e.g. Download / Join / Watch Now). Send `skip` to keep the default
    Download. Unicode-styled labels are folded, plain text works.
  * /targatelinkmode <n> button <text> — set/change it any time without
    re-adding the target. Caption mode unchanged.
  * The custom text is stored in the target's existing link_trigger field
    (db.py), used by post detection (scraper.is_post / why_not_post) AND by the
    actual click + link-bot peek (flow._follow_button / _peek_link_bot), so the
    whole chain follows the button the channel really uses.

================================================================================
v50 - DUPLICATE-SKIP LINK FIX + ALERT CLEANUP (Render bot)
================================================================================
Files changed: dedup.py, bot.py  (README_PATCH.txt updated). Deploy: replace
both files in the repo root and redeploy Render.
AFTER DEPLOY: run /dupescan once per DB2 channel (5 total). 342 of 477 stored
fingerprints are still the OLD v46 format, which v49's exact-match gate can
never hit — this is why real duplicates were being processed again. One
/dupescan per DB2 rewrites them in v49 format and restores the correct DB2
message ids. It only touches the fingerprint index, never your channels.

FIX 1 - skip alerts now link to the REAL DB2 post (dedup.py)
  WHY IT WAS WRONG: note_scraped() fed the TARGET channel's message id into
  the fingerprint->message-id map, and remember() blindly overwrote whatever
  DB2 id was already stored (by the DB2 mirror hook / DB2 scan). A later
  scrape of the same cover on any sibling target stamped e.g. "389" (a target
  msg id); the alert glued it onto the DB2 channel id -> t.me/c/<db2>/389,
  pointing at an UNRELATED DB2 post. Detection itself was correct (exact
  fingerprint match); only the reported link was wrong.
  * note_scraped() no longer passes a message id (target ids are not DB2 ids).
  * remember() is first-wins for the msg id and never stores a 0.
  * "(not recorded)" alerts now tell you to run /dupescan to rebuild.

FIX 2 - no more double DM on skipped dupes (bot.py, parallel path)
  find_possible_dup ran even when the exact gate had already skipped the post,
  so every "DUPLICATE SKIPPED" DM was followed by a confusing "POSSIBLE
  DUPLICATE" DM for the same post. The check now lives inside the else-branch:
  it only fires when the post was NOT an exact duplicate.

FIX 3 - possible-dup noise floor raised 60% -> 80% (dedup.py)
  Unrelated captions share generic words and were tripping the 60% floor.

================================================================================
v48 - CAPTION REWRITE + WORKING /avoid (Render bot)
================================================================================
Files changed: botapi.py  (README.md, README_PATCH.txt updated). No other file
touched. Deploy: replace botapi.py in the repo root and redeploy Render.

FIX 1 - every @username in a DB->DB2 caption becomes @NSFW_Universe
  * _clean_caption no longer DELETES handles; _swap_mentions rewrites them.
  * Catches plain "@user", markdown-wrapped **@user** / __@user__ / `@user`,
    unicode-styled handles (math-sans-bold @𝘼𝘿... "adult",
    small caps, circled letters), fullwidth "＠user" and "@user_bot".
  * Styling is folded away first (NFKD + combining-mark strip), so a styled
    handle folds to its ASCII letters before the swap.
  * A caption already containing @NSFW_Universe is left untouched (no doubling).
  * URLs (t.me / telegram.me / http) are still stripped exactly as before.

FIX 2 - /avoid and /avoidtext now actually strip text out of captions
  WHY IT FAILED: the old code did `t.replace(a, "")` - a byte-exact match. Your
  entries ("Bagairat 1 And 2 Full Movie...", "You😂 naughty 😈 And
  Something", "💗Channel -@AdultX_Horizon", "Due TO COPYRIGHT ISSUES..")
  never matched the live caption because the CAPTION differed in SPACING, LETTER
  CASE, ".." vs "...", or used a unicode-STYLED handle instead of ASCII.
  NOTE: text sent as its OWN message was already dropped; only caption text
  survived - exactly the symptom reported.

  NEW MATCHING (two passes per avoid string):
   1) whole-line pass - line key = NFKD-fold, lowercase, strip leading list
      number, drop all punctuation/emoji; an entry matches a line when the key
      equals the line key OR covers >=50% of it. So "12. text" also matches a
      bare "text" line, ANY list number matches, and "Due TO COPYRIGHT ISSUES.."
      matches "...ISSUES..." in the caption.
   2) inline pass - whitespace- and dot-flexible regex (re.I) over the line,
      using the folded entry, so embedded occurrences are removed too.
  LEFT-OVER DEBRIS: after the strip, any line with no LETTER left at all is
  removed - bare "1." / "8." list numbers, "┏━━━" rule lines
  and emoji-only residue can no longer reappear in DB2. Normal lines such as
  "1080p Sub MKV | Episode 3" are never touched.

TESTS RUN IN SANDBOX (real _clean_caption extracted from the patched file):
  20/20 checks pass - 6 mention cases (plain, styled, bold, mono, fullwidth,
  styled+underscore), 8 /avoid cases (exact, case+dots, multiline, numbered
  paste, styled-vs-ASCII, dash+renumbered, rule dust, handle-only), 6 end-to-end
  checks (realistic DB2 caption, idempotency, no over-strip, all-avoided -> empty,
  long caption preserved). All 14 repo modules compile.
================================================================================

================================================================================
v46 — DUPLICATE-DETECTION HARDENING (Render bot)
================================================================================
Files changed: dedup.py, botapi.py (README.md, README_PATCH.txt updated).

WHY: identical DB2 cover captions sometimes skipped, sometimes not. Root cause
was index FRESHNESS, not the fuzzy matcher:
  1) _FPS loaded from Mongo once per process and never refreshed — a fingerprint
     pushed by the LAPTOP script was invisible to the long-running Render bot
     until its next restart.
  2) note_scraped()'s Mongo push failed silently -> RAM-only fingerprint, lost
     on restart.
  3) note_scraped() fingerprinted the RAW target caption, not the CLEANED
     caption that actually lands in DB2 (/avoid, /replaceword, link strip).

NEW IN v46
  * Mongo->RAM refresh (REFRESH_TTL = 300s): ensure_index() re-merges Mongo every
    5 min WITHOUT dropping what RAM already holds, so laptop-script fingerprints
    are honoured live. Fixes the intermittent skip.
  * DB2 AUTO-INDEX — no more /dupescan needed:
      - db2_mirror hook: every cover the bot mirrors into DB2 is fingerprinted
        from its CLEANED caption the instant it lands (stored fp == DB2 fp).
      - tail_scan_db2(): incremental, cursor-based scan (db2_cover_index
        .last_indexed_msg_id) that indexes ONLY new DB2 covers — idempotent, so
        covers posted into DB2 BY HAND get auto-indexed within 30 min.
      - startup tail-scan + every 30 min (DEDUP_TAIL_INTERVAL, sibling-aware:
        one scan per unique DB2 per cycle).
  * ADMIN ALERTS: an instant DM on EVERY duplicate skip (flood-wait-guarded,
    serialized), PLUS a per-batch summary every 10 (empty batch = no DM, so
    /pause won't send "0 skipped").
  * remember() retries its Mongo push and logs a loud warning on failure.
  * All new background work is wrapped in try/except so one error never kills
    the bot; single-process / Render-safe.

ALL PREVIOUS BEHAVIOUR IS UNCHANGED (exact-or->=90 fuzzy match, per-DB2 sibling
sharing, cover-only scanning, auto-grow, /dupescan, /pause|/resume skip detail).
TESTING: py_compile PASS on all 14 files; 20-assertion mocked suite PASS
(tail-scan add + idempotent + cursor, external-push refresh, sibling propagation,
instant alert x10 + single batch summary + empty-batch no-op, no-double-index).
================================================================================


================================================================================
README_PATCH — v42: caption download links + /keepimages + restricted-content
cover workaround + /targets board TTL/invalidation
================================================================================

DRAG onto the repo root: bot.py, flow.py, scraper.py, db.py, botapi.py,
richboard.py, forwarder.py, README.md, README_PATCH.txt
(everything else unchanged — forwarder.py IS in this zip because the
restricted-cover workaround lives in send_cover).

1) EMBEDDED CAPTION LINK SUPPORT. The /target wizard now asks (after DB and
   DB2): "Is the download link in a 'Button' or in the 'Caption'?" Caption
   mode asks for the EXACT text holding the hidden hyperlink (e.g. "Download
   Here") and stores link_mode + link_trigger per target in MongoDB
   (db.get_targets auto-migrates old docs to mode 'button'). Detection and
   scraping are mode-aware:
   - scraper.is_post(msg, link_mode, link_trigger) — caption mode = media +
     caption + the trigger text carrying a MessageEntityTextUrl (no buttons
     needed); button mode is byte-identical behavior to before.
   - scraper.find_caption_url() matches the entity's covered text EXACTLY
     after the same NFKD Unicode fold the button matcher uses, so
     '𝗗𝗼𝘄𝗻𝗹𝗼𝗮𝗱 𝗛𝗲𝗿𝗲' == 'Download Here'.
   - flow.process_post caption path: a t.me/<bot>?start=… caption link runs
     the SAME deep-link -> Short-link -> bypass chain as a Download button;
     any other URL is treated as the short link itself and jumps straight
     into _bypass_chain (link_bot may be None there — the bypass result
     resolves it; the group path's base_f moved AFTER the Open-link click
     for exactly this reason).
   - NEW COMMAND /targatelinkmode <n> button | caption <trigger text> —
     change an existing target's mode without re-adding it (progress kept).

2) /keepimages on|off — GLOBAL Mongo-backed switch (default ON = old
   behavior). OFF: flow's classification discards EVERY image the media bot
   sends (photos AND image-mime documents, with or without caption) before
   the DB bundle is built. Videos, .srt and text notes are never touched;
   the video-armed quiet timer in _collect_media is unchanged.

3) RESTRICTED TARGETS ("Restrict saving content" / msg.noforwards).
   forwarder.send_cover detects the flag and, instead of a by-reference
   copy (which Telegram rejects), downloads the cover to a temp file,
   uploads it to the DB channel as a NEW message with the exact original
   caption/buttons/spoiler, then DELETES the temp file in a finally block —
   success or failure — so Render's disk never fills. Media from the bypass
   bot is unaffected (it isn't restricted), and the fresh DB cover post
   mirrors to DB2 normally.

4) /targets BOARD LIFECYCLE. BOARD_TTL 150s -> 1800s (30 min). mark_board
   now ZEROES the previous board's timestamp when a new board is sent for
   the same chat (deleting it would fall through to the live-board check
   and wrongly allow stale taps), so buttons on an older scrolled-up board
   answer "This board has expired" and change nothing. In-place edits
   (Refresh/toggle) pass the same message id and are never invalidated.

TESTING: py_compile PASS on all 7 changed .py files. Mocked sandbox suite
(55+ assertions): caption URL extraction (exact/fancy-font/wrong-trigger/
no-entity), mode-aware is_post/why_not_post, is_image_msg, /keepimages
on/off classification, caption-mode process_post end-to-end (deep-link AND
direct-short-link forms) with a mocked client, button-mode process_post
regression, restricted cover download->upload->temp-deleted (plus deletion
on upload failure, and the normal non-restricted path never downloading),
board TTL=1800 + previous-board invalidation + in-place edit survival, db
target migration/add/set_target_link_mode/keep_images defaults, and botapi
handler registration + admin-gate + wizard-step wiring. NO live Telegram
calls were made — validate one real caption-mode post on a test target
after deploy.
================================================================================

================================================================================
README_PATCH — v41: /stats v2 + /removeavoid N + replace-wins guarantee
================================================================================

DRAG onto the repo root: botapi.py, README_PATCH.txt (everything else unchanged).

1) /stats v2 — per userbot: connection state, name/@username/id, then a full
   membership matrix: ✅ member / ❌ NOT a member / 👑 admin for EVERY target
   channel and every DB + DB2 channel, plus the CONTROL BOT's own DB/DB2
   rights. A ❌ on a target is exactly why a resume silently does nothing —
   join it with /invite.

2) /removeavoid N — N is the entry number in the /avoidtext list (per-target
   avoids numbered top to bottom). Bare /removeavoid shows the numbered list.

3) /replaceword always wins over /avoid and /avoidtext — replacement rules
   run BEFORE any strip in the DB2 mirror pipeline (order verified in code).

TESTING: py_compile PASS on botapi.py; role-check and numbering logic match
patterns already proven in v38–v40.
================================================================================

================================================================================
README_PATCH — v45: DB2 duplicate-skip gate (fingerprint index + /dupescan)
================================================================================

DRAG onto the repo root: dedup.py (NEW), bot.py, botapi.py, requirements.txt,
README.md, README_PATCH.txt (everything else unchanged).

1) NEW MODULE dedup.py — fingerprint_cover() (story-only head up to the
   first ➪ metadata bullet, NFKD font fold so bold/quote/mono/fancy captions
   match their clean DB2 twins, URL/@mention strip, >=3-char tokens), Mongo
   collections cover_fp (per-target index, $slice-capped at 20000) and
   db2_cover_index (scan watermark), rapidfuzz token_set_ratio >= 90 matching
   with an exact-equality fast path, batched skip DMs (10 per target or on
   /pause), auto-grow after every successful scrape. The gate NEVER raises —
   a fingerprint error means "scrape normally", never a blocked post.
2) GATE in bot.py — both the sequential loop and the v39 parallel dispatcher
   call dedup.already_indexed() right after is_post(); a duplicate cover
   short-circuits the ENTIRE chain (no Download click, no bypass, no DB/DB2
   bundle) and advances progress exactly like a normal non-post skip.
3) ONE-TIME AUTO SCAN — the /target wizard and /setdb2 fire
   dedup.scan_db2_bg(): DB2 history is read ONCE by the USERBOT (bot
   accounts are blocked from GetHistoryRequest), cover posts only (m.photo
   gate — same rule as /scan4duplicates), fingerprints stored in Mongo and
   cached in RAM. /pause, /resume, /goto and restarts NEVER re-scan.
   /dupescan <n> forces a rebuild.
4) requirements.txt — adds rapidfuzz (dedup falls back to difflib if the
   wheel is ever missing).

TESTING: py_compile PASS on all 6 files. Mocked sandbox suite: fingerprint
cut at ➪ / metadata-keyword fallback / fancy-font NFKD fold / URL+mention
strip / empty-caption pass-through, exact + fuzzy >=90 matching,
below-threshold pass-through, $ne-dedup push, cover-only scan filtering
(photos in, videos/.srt/empty captions out), cached rescan no-op,
batch-of-10 DM + on-pause flush, gate-never-raises. NO live Telegram calls —
validate one real duplicate post on a test target after deploy.
================================================================================

================================================================================
README_PATCH — v45.1: Python-3.14 rapidfuzz pin + shared-DB2 index sync +
pause/resume skip details
================================================================================

DRAG onto the repo root: dedup.py, bot.py, botapi.py, requirements.txt,
README.md, README_PATCH.txt (everything else unchanged).

1) BUILD FIX — rapidfuzz pinned to >=3.14.6,<4 (cp314 manylinux wheels are
   published on PyPI from 3.14.6; 3.10.1 had none, forcing a failing
   scikit-build-core source build on Python 3.14). Remove the Render
   PYTHON_VERSION=3.11.9 override after deploy.
2) SHARED DB2 — targets pointing at the same DB2 channel share ONE
   fingerprint index: dedup.share_db2() copies a sibling's index (RAM +
   Mongo, marked 'shared_from') instead of rescanning; scan_db2() syncs
   every sibling on completion; remember() propagates every auto-added
   fingerprint to all siblings. /dupescan shares when a sibling index
   exists; a forced rebuild invalidates siblings so one rebuild refreshes
   the whole DB2 group. /target and /setdb2 share first, scan second.
3) PAUSE/RESUME DETAILS — /pause <n> appends the target's pending skip
   batch (post ids + % match) inline via dedup.consume_skips()/
   format_batch(); /resume <n> reports the target's session dupe total
   and clears any pending batch. Bare /pause still DMs every target's batch.

TESTING: py_compile PASS on all 13 files; 30-assertion mocked suite
(fingerprint cut/fold/strip, exact + fuzzy >=90, below-threshold pass,
$ne dedup, cover-only scan filtering, sibling share + scan sync + remember
propagation, cached rescan no-op, batch-of-10 DM, pause consume-vs-flush,
gate-never-raises on Mongo failure). NO live Telegram calls.
================================================================================
