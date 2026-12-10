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
Files changed: forwarder.py. Targets with Telegram content protection
('Restrict saving content') refuse server-side copies with
ChatForwardsRestrictedError — exactly what killed posts 11/12/21/22 in the
render log. The cover (photo or whole album) is now downloaded by the userbot
and re-uploaded to the DB channel as a brand-new post (same caption, buttons,
spoiler), temp files always deleted. Detected from msg.noforwards AND from the
error itself (protection switched on after a post was published leaves the
per-message flag unset); the target is remembered so later posts skip the
failed by-reference attempt. The DB2 clean mirror is unaffected.

================================================================================
v59 - PER-TARGET WAIT TIME (/waittime)
================================================================================
Files changed: flow.py, bot.py, botapi.py, db.py. New /waittime command sets a
per-target wait: the clock starts when the LINK_BOT gives its short link; the
bypassed link is followed instantly once that link is >= N seconds old, else
after the remaining seconds (a slow bypass is never delayed further). The
/target wizard asks for the wait time on new targets; existing targets default
to 0 (instant — old behavior). /help updated; /status shows the countdown.

================================================================================
v58 - BYPASS RICH-MESSAGE HARVEST (the REAL fix) + /help chunking
================================================================================
Files changed: flow.py, botapi.py. Tobi Bypass Bot replies are Bot API rich
messages — message/entities/reply_markup are empty; everything lives in
rich_message.blocks (collapsed blockquote holds the t.me deep link; caption
buttons are PageButton rows). flow.py now flattens and harvests that block tree
(detector + parser both use it). /help is chunked (it exceeded the 4096-char cap
and crashed). Re-auth is NOT needed — the layer was a red herring.

================================================================================
v57.1 - DIAGNOSTIC FIX (stringify dump + correct LAYER path) + RE-AUTH ACTION
================================================================================
Files changed: bot.py, botapi.py. Telethon 1.45.0 = TL layer 229, but Tobi's
reply carries layer-230+ caption copy_text buttons -> the whole message decodes
empty. THE FIX IS RE-AUTH: regenerate the StringSession with gen_session.py and
update the env var so a fresh auth negotiates layer 230+. This build also fixes
the diagnostic: startup logs the real layer and /probebypass dumps fields via
.stringify().

================================================================================
v57 - BYPASS DIAGNOSTIC (startup version log + /probebypass raw dump)
================================================================================
Files changed: bot.py, botapi.py, requirements.txt. Diagnostic-only build — no
scraping behavior changes. Startup now logs the exact Telethon version + TL
layer; /probebypass dumps the raw repr() of the bypass bot's newest reply so we
see the real entity/button constructors Telethon decodes (the reply currently
comes back empty). telethon floor raised to >=1.45.0. Run /probebypass after
deploy and share the dump.

================================================================================
v56 - BYPASS: READ 'COPY LINK' CAPTION BUTTONS (copy_text) + TIMEOUT DEBUG LOG
================================================================================
Files changed: flow.py, requirements.txt. Tobi Bypass Bot's reply hides the
bypassed deep link in a collapsed quote + a caption COPY LINK button (Bot API
copy_text -> MTProto keyboardButtonCopy) — no .url, so nothing harvested it.
_msg_urls now reads the copy-button payload (plus a raw reply_markup fallback),
and a bypass timeout logs the exact entity/button type names Telethon saw.
telethon pinned >= 1.39 for the new caption-button TL types.

================================================================================
v55 - BYPASS REPLY RACE FIX (fast bots scrolled past the poll window)
================================================================================
Files changed: flow.py, config.py. Tobi Bypass Bot answers in ~1s, but the
worker was often still in the config/paused wait, so the reply landed and
scrolled past the tiny min_id poll window before the next fetch — the 60s
waiter then timed out twice per post. _bypass_once now CATCHES UP to the newest
matching reply immediately (bot: t.me deep link in text/entity/button; group:
Open link button) and _wait_new polls a wider slice (limit 8 -> 30).
WAIT_BYPASS_REPLY default raised 60 -> 90 (env-tunable).

================================================================================
v54 - BYPASS LINK HARVEST FROM COLLAPSIBLE QUOTES / BUTTONS + dedup DM fix
================================================================================
Files changed: flow.py, dedup.py. Bypass replies that hide the t.me deep link
in a collapsible quote / inline hyperlink entity or an OPEN LINK button (Tobi
Bypass Bot style) are now detected and parsed — previously they timed out at
'no matching reply in chat ... within 60s'. Also fixes the dedup
'_send_admin_dm is not defined' NameError so POSSIBLE DUPLICATE alerts send.

================================================================================
v53 - TRUE PARALLEL SCRAPING (free-slot dispatcher) + COMPACT /stats GLYPHS
================================================================================
Files changed: bot.py, botapi.py. The parallel dispatcher no longer waits for a
whole wave — the moment any userbot finishes a post it grabs the next pending
one, so acc1 does post 1 while acc2 does post 2, continuously. Cover+media still
cannot mix (forwarder's per-DB lock serializes each post's full bundle). /stats
now uses compact text glyphs (A admin · :) member · ×× no access · -- offline)
instead of oversized emoji cells.

================================================================================
v52.2 - /stats: TIGHTER ROWS + TAPPABLE CHANNEL LINKS
================================================================================
Files changed: richboard.py, botapi.py. /stats rows are tightened (heading block
dropped, striping off, compact on — no blank padding per row; title + page number
moved to the footer). Every channel title is now a tappable link: DB/DB2 use their
cached invite links, private targets use their cached invite / t.me/c member link.

================================================================================
v52.1 - /stats RICH TABLE REDESIGN (channels as ROWS, workers as COLUMNS)
================================================================================
Files changed: botapi.py. /stats now transposes the matrix — each target emits
T/DB/D2 one-line rows with the channel title inline; each worker is a column of
single emojis (👑 admin · ✅ member · ❌ none · · n/a). Control bot gets its own
column. Footer shrank to a worker-number map; long lists chunk into paged tables.

================================================================================
v52 - LIVE WORKER SESSIONS (/addworker) + RICH-TABLE /stats
================================================================================
Files changed: db.py, session_manager.py, bot.py, botapi.py, richboard.py.

/addworker <session string> adds a scraping worker LIVE — validated, stored in
Mongo (config.extra_sessions), attached to the rotation with no redeploy. Bare
/addworker lists all workers ([env] / [bot#k]); /removeworker <bot#> removes a
bot-added one. /stats now renders a compact Bot API rich table (one row per
worker, emoji membership matrix) with a chunked plain-text fallback.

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

# Telegram MTProto Userbot — Post/File Scraper

Scrapes a target channel post-by-post: clicks **Download** → @Fubuki_xRobot
**Short link** → sends link to a **bypass group** → clicks the tagged **Open link**
→ Fubuki final link → @Rias_Gremory_Robot → forwards **cover post + video(s) + .srt**
to your database channel. Progress/config/stats live in MongoDB.

## Deploy (Render free web service)
1. Push this repo to GitHub.
2. Render → New → Web Service → connect repo (or use render.yaml blueprint).
3. Env vars: `API_ID`, `API_HASH`, `STRING_SESSION`, `MONGO_URI`, plus
   `BOT_TOKEN` (from @BotFather) and `ADMIN_USER_ID` (your numeric id from
   @userinfobot) to enable the **control bot with a tappable / command menu**.
4. Free instances sleep — ping `https://<app>.onrender.com/health` every ~10 min
   with an uptime monitor (UptimeRobot etc.).

## Two ways to control it

**A) Control bot (recommended):** open a chat with YOUR bot (the BOT_TOKEN one).
Tap `/` — a menu lists every command. Tap `/target`, `/bypass` or `/adddb`
with NO argument: the bot asks for the id, you send it, it validates and
saves it. Add all three one by one, then tap `/start`.

**B) Userbot commands:** type these in any chat (Saved Messages recommended):

| Command | Action |
|---|---|
| `/target <id>` | set target channel |
| `/bypass <id-or-@bot>` | set bypass bot **#1** (the pool's first entry) — group id OR bot @username (e.g. `@dex_fekkyeww_bot`) |
| `/addbypass` | **v39** add another bypass bot to the pool (wizard or `/addbypass @bot`) |
| `/removebypass <n>` | **v39** remove pool bot #n (see `/bypasslist`) |
| `/bypasslist` | **v39** show the bypass pool + domain rules |
| `/domainbypass` | **v39** map a short-link domain to ONE bypass bot (wizard, or `/domainbypass babylinks.in @BypassBot_A`) — those links go ONLY to that bot; `aerolinks.*` wildcards work |
| `/deldomain <n>` | **v39** remove domain rule #n |
| `/altbypass <id-or-@bot>` | last-resort fallback — tried after every pool bot fails; both failing DMs the admin the post link |

`/targets` shows each target's DB channel as a tappable invite link (minted by the userbot, which is admin there, and cached).
| `/linkbutton [text]` | list LINK_BOT button labels, or add one — matched immediately, **no restart** |

Each target's LINK_BOT is discovered per-post from the Download button's own `t.me/<bot>?start=...` URL, and MEDIA_BOT is discovered from LINK_BOT's final reply — so different target channels can use completely different bot pairs with no config.
| `/removelinkbutton <n>` | remove custom label #n (see `/linkbutton` for numbers) |
| `/adddb <id>` | set database channel |
| `/lastpost [n]` | show the newest real post in target n (default 1) |
| `/start` | start scraping |
| `/pause [n]` | pause — bare = ALL targets; `/pause 2` = only target 2, others keep scraping. Persisted in MongoDB (crash-safe) |
| `/resume [n]` | bare = resume everything; `/resume 2` = resume only target 2 from its saved message id |
| `/status` `/current` | live stage & current post |
| `/progress` | posts done, **last scraped post**, resume point, media sent, failures + reasons |
| `/ping` | check the bot is alive (works in control bot AND userbot) |
| `/checkram` |
| `/stats` | **v40** list every connected userbot: acc number + name + @username + id |
| `/invite [n] <link>` | **v40** userbot n (or ALL if no n) joins a channel (public @name or private t.me/+ link); each confirms the channel it joined |
| `/leave [n] <id|link>` | **v40** userbot n (or ALL) leaves a channel |
| `/avoid "txt"` | **v40** GLOBAL DB2 strip — removed from every target's DB2 caption (per-target /avoidtext still works on top) |
| `/replaceword "old" "new"` | **v40** GLOBAL DB2 replace — rewrites text in every DB2 caption before the avoid strip (empty "new" deletes) | **v39.1** show RAM usage — process MB + container used/limit (Render 512 MB cap) |
| `/skip` `/stop` | skip current post / stop |
| `/replace <ch> "old" "new"` | userbot edits every post containing `old` in that channel, replacing all occurrences |
| `/replace "old" "new"` | BOT edits every DB2-mirror post containing `old` (2-arg form) |
| `/deletetext <ch> "text"` | userbot removes `text` from every matching post in that channel |
| `/massdlt <chat> <start_link> <end_link>` | userbot deletes every message between the two message links (inclusive) — chunked + paced, flood-safe |
| `/massdlt_status` `/massdlt_stop` | watch / stop the mass-delete |
| `/forward <target> <source> <start_link> <end_link>` | userbot copies a message range into another channel — by reference, no "Forwarded from" tag, zero download |
| `/forward_status` `/forward_stop` `/forward_resume` | watch / stop / resume a forward (cursor saved in MongoDB, survives crashes) |
| `/add <channel> @bot1 [@bot2 …]` | userbot adds the bot(s) to the channel as ADMIN with as many rights as the userbot itself has |
| `/addadmin [user id]` | owner adds a bot admin (full control-bot access); bare = list owner + admins |
| `/removeadmin <user id>` | owner removes a bot admin |
| `/setdb2 <n> <id\|off>` | set/clear a target's DB2 clean-mirror channel |
| `/avoidtext [n] ["text"]` | DB2: list or add a credit string to strip from mirrored captions |
| `/removeavoid <n> <#>` | remove an avoid string |
| `/targatelinkmode <n> button\|caption [text]` | **v42** change how target n's download link is found — inline Download button, or a hidden hyperlink behind the exact caption trigger text |
| `/keepimages on\|off` | **v42** GLOBAL switch (default ON): OFF = every image the media bot sends is discarded; only videos/.srt/text reach the DB |
| `/waittime [n s \| n1 n2 n3 - s \| refresh]` | **v65** list every target's title (linked to its latest post) and wait time, or set one/several at once; `/waittime 30 29 34 - 100s` |
| `/addlogchannel [id \| @name \| link]` | **v65** live board in a log channel: one bot message, edited every 15 s only while work runs, showing what each userbot is doing; bare = status |
| `/removelogchannel` | **v65** remove the board and unset the log channel |
| `/generatesession` | **v65** private-chat wizard that returns a Telethon StringSession (API id, hash, phone, OTP, 2FA if enabled); values deleted after 2 minutes |
| `/scan4duplicates <channel_id>` | **v43.3** find duplicate posts in a DB2 channel — scans **cover-post (photo) captions only** (video/.srt captions ignored), compares ONLY the story description (hashtag lines like `#uncensored #recommended`, the `Episode/Subtitle/Censorship/Rating/Network:` block and the `edited` tail stripped first), first-10-words fuzzy match (≥75%, difflib), clustered report with `t.me/c/…` links, chunked output; **read by the USERBOT** (bots are blocked from channel history — the userbot must be a member, use `/invite`); runs async without blocking the scraper |

## v65 updates — live log board, session wizard, linked wait times
- **Log channel board (`/addlogchannel`)** — one Bot API message in the channel
  you name, edited in place every 15 s and only while a userbot is working:
  `Userbot 1: scraping` + the post link, `Userbot 2: waiting 102s`,
  `Userbot 3: idle`. When work stops it is edited once to a *finished* line and
  goes silent; the next post starts it again. The board is the BOT's own
  message: userbots only publish state, so no userbot call is ever spent on it.
  `/removelogchannel` removes the message and the setting. Admin-only.
- **`/generatesession`** — a five-step wizard (API id → hash → phone → OTP →
  2FA password only if the account has one) that logs in with a FRESH Telethon
  client and returns the `StringSession` in a one-tap copy block. The env
  userbot sessions are never reused. Everything you send, and every prompt, is
  deleted after 2 minutes (best effort — you are told if Telegram refuses);
  5 minutes of silence or `/cancel` purges it immediately; nothing is logged.
- **`/waittime`** — the list now reads `1 — <title linked to its latest post> —
  102s` from cached data (no userbot call). The cache fills while the scraper
  already has the post in hand; `/waittime refresh` re-reads titles through the
  Bot API. Batch setting: `/waittime 30 29 34 - 100s`. Single-target setting is
  unchanged; ambiguous input is refused with a usage line.

## v42 updates
- **Caption download links:** the `/target` wizard now asks (after DB/DB2) "Is the download link in a Button or in the Caption?". Caption mode asks for the EXACT text holding the hidden hyperlink and stores mode + trigger per target in MongoDB. Scraping that target extracts the embedded URL (`MessageEntityTextUrl`, exact Unicode-folded match — 𝗗𝗼𝘄𝗻𝗹𝗼𝗮𝗱 𝗛𝗲𝗿𝗲 == "Download Here") instead of looking for a Download button: a `t.me/<bot>?start=…` caption link continues through the normal LINK_BOT → Short-link → bypass chain, while any other URL is treated as the short link itself and goes straight to bypass. Change the mode later with `/targatelinkmode` (progress is kept).
- **Restricted targets** ("Restrict saving content" / `noforwards`): the cover post can't be copied by reference, so the userbot downloads the cover image, re-uploads it to the DB channel as a NEW message with the exact original caption/buttons, and deletes the temp file immediately after (on success AND on failure). Videos/.srt collected from the media bot are unaffected, and the fresh DB cover mirrors to DB2 normally.
- **`/targets` board:** button TTL raised from 150s to 30 minutes, and sending a NEW board instantly expires the chat's previous board — buttons on older scrolled-up boards show the "board expired" popup and change nothing.

## DB2 clean mirror (bot-powered)
Each target can have a second **DB2** channel (set in the `/target` wizard — it
now asks for it after the DB channel — or later with `/setdb2 <n> <id>`). When
the userbot posts new content into a target's DB channel, the **control BOT**
automatically re-posts it into DB2 with a **cleaned caption**: every
`/avoidtext` string is removed, plus ALL links (`t.me/…`, `http(s)://…`) and
`@username` mentions are auto-stripped, and embedded-link formatting is
dropped (captions are re-sent as plain text). Media, spoiler flags and
buttons are preserved; posts arrive as fresh bot posts with no forward tag.
**Requirement:** the BOT must be admin in both the DB channel (to see its
posts) and DB2 (to post). Because DB2 posts are the bot's own, they can be
re-edited flood-free with `/replace "old" "new"` (2 args = every DB2 channel,
edited by the BOT; the 3-arg `/replace <ch> "old" "new"` form still uses the
userbot on any channel).

## MTProto bulk jobs (mass delete / forward / add-bot)
All three run as paced background jobs, exactly like the bulk editor: one
action every few seconds (`MASS_DELETE_DELAY` / `FORWARD_DELAY`, ~3s default,
tunable via Render env), deletions go out in chunks of `MASS_DELETE_CHUNK`
(default 100 ids per call) so even a 2000-message range is deleted
piece-by-piece with rests — Telegram never sees a burst. FloodWait errors
are slept through in place and the same work retried (up to
`BULK_MAX_FLOOD`, default 900s). While any job runs, the scraper
auto-pauses (Telegram's flood bucket is account-wide) and auto-resumes
after; a summary is DM'd to the admin when a run finishes. `/forward`
persists its cursor in MongoDB after every message, so `/forward_stop`, a
crash, or a redeploy can be picked up with `/forward_resume`. `/add` needs
the userbot to already be an admin with add-admins permission in that
channel; it grants each bot as many admin rights as the userbot itself has there (group-only rights are skipped in channels).

`/targets` and `/progress` show each channel's **title as a tappable link** instead of a bare id: private targets link to their last scraped post (`t.me/c/…` — works for any member, no invite link needed), DB channels use their cached invite link (falling back to the plain title).

Extra admins: `/addadmin <user id>` (owner only) gives another Telegram user FULL control-bot access — every command, like the owner. Bare `/addadmin` lists owner + admins; `/removeadmin <user id>` revokes one. The list lives in MongoDB, so it survives restarts/redeploys.

Bulk edits are **Telegram-safe paced**: after scanning, a background worker edits ONE message every `BULK_EDIT_DELAY` seconds (default 2.5s — tune via Render env), sleeps through FloodWait errors in place and retries the same message (up to `BULK_MAX_FLOOD`, default 900s), and posts live progress into the status message every 10 edits. The control bot stays responsive during long runs. 500-message run at default pacing ≈ 21 min. During a bulk edit the scraper auto-pauses (the flood bucket is account-wide — scraper sends share the same limit as edits) and auto-resumes when the run finishes; pacing is jittered (+0–1.5s random).

`/help` and the tappable menu are generated from the same command list, so every command above appears in both. Telegram caches the "/" menu — if it looks stale after a redeploy, close/reopen the bot chat.

## Flood-wait protection (v3)
If Telegram returns FloodWaitError at login or mid-scrape, the process now
SLEEPS in place for the required seconds instead of crashing — so Render never
enters a crash-restart loop and Telegram's flood timer is never refreshed.

## Crash resilience
Progress (last processed message id) is written to MongoDB after EVERY post.
If Render crashes or restarts, the bot resumes from that exact point —
nothing is scraped twice.

## Copy-mode delivery (v17)
The cover post and all media arrive in the DB channel as FRESH posts with NO
"Forwarded from" tag — the userbot re-sends each message's media by its
Telegram file reference (send_file with msg.media), so Telegram copies the
file server-to-server. Nothing is downloaded to disk or RAM (no temp files,
stays flat on the 512MB free tier even for 700MB+ videos), and every file
keeps its original format: playable video with thumbnail/duration/filename,
spoiler flag, caption and buttons all preserved. Every send is VERIFIED:
Telegram can silently accept a send whose file reference is dead (message
created with no media — nothing appears in the channel); the bot detects
this, deletes the empty message, refetches the source for a fresh
reference and retries. Everything the media bot sends is mirrored —
videos, stickers, photos AND text notes (like its deletion warnings).
Media collection waits for the actual VIDEO to arrive before its
quiet-timer can end collection — the media bot posts stickers instantly
but uploads videos slowly, and a post with ZERO videos is failed +
retried, never archived as sticker-only.

IDs: use the numeric id (e.g. `-1001234567890`) or @username.
The account must be a member of the target channel, bypass group (with
post permission), and admin (post rights) in the DB channel.

## Parallel multi-userbot scraping (v39)
With 2+ sessions (`STRING_SESSION`, `STRING_SESSION2`, …) the scraper no longer rotates sequentially — it runs all available accounts **in parallel on the current target's pending posts** (account 1 → post #1, account 2 → post #2, …). A single remaining post goes to any one free account. Delivery into the DB channel is **serialized per DB channel**: one post's complete bundle (cover FIRST, then all its media) always lands before the next bundle starts, so posts never interleave (DB2 inherits the same order). Progress advances only past **contiguously finished** posts, so an out-of-order finish or a flood-parked account never makes the scraper skip a post. When a target is fully caught up the scraper moves to the next resumed target and fans its posts across all accounts the same way. A single account still uses the original sequential path. `/pause` lets in-flight posts finish; `/skip` aborts all in-flight posts.

## Bypass routing (v39)
Each captured short link's **domain** picks its bypass bot: a `/domainbypass` rule sends it ONLY to that bot, while any other link tries each pool bot (`/bypass` + `/addbypass`) in order, then `/altbypass` as the last resort. Every bot gets **2 attempts**; a 2nd failure fires an instant ⚠️ **Bypass Failure Alert** to the owner + all `/addadmin` admins (failed link, bypass bot, userbot, target channel, post msg id), and the post is skipped per the normal error policy — no crash, no stuck loop.

**Link hosts (v64):** a bypassed deep link is accepted on every official Telegram host — `t.me`, `telegram.me`, `telegram.dog`, `telegram.org` — with or without `https://` and `www.`, with the payload in `?start=` or in the `/start/<payload>` path, or as `tg://resolve?domain=…&start=…`. All forms normalise to one `(bot username, payload)` pair before the flow uses them; the Download button, caption links, group Open-link button, bypass reply and LINK_BOT's final media link all go through the same parser.

## Multi-session later
`session_manager.py` already round-robins — add more StringSessions to scale.

## Duplicate protection (v45)

Before a post's download chain even starts, the scraper checks its COVER caption against a fingerprint index built from the target's **DB2** channel (DB2 captions are the clean, credit-stripped copies):

* **Fingerprint** — the story paragraph only (everything before the first `➪ Episode:-` metadata bullet; metadata-keyword lines also cut when the bullet is absent), NFKD-folded so 𝗯𝗼𝗹𝗱/𝘪𝘵𝘢𝘭𝘪𝘤/mono/fancy fonts collapse to plain text, URLs and @mentions stripped, tokens <3 chars and pure numbers dropped.
* **Match** — exact fingerprint hit, else rapidfuzz `token_set_ratio >= 90`. A match SKIPS the whole post (no Download click, no bypass, no DB/DB2 bundle) and advances progress like a normal skip.
* **One scan, ever** — built automatically in the background when you /target (or /setdb2) a channel with DB2, cached in MongoDB + RAM. /pause, /resume and restarts NEVER re-scan. `/dupescan <n>` forces a rebuild (e.g. after mass-editing DB2 captions). Bare `/dupescan` lists per-target index sizes.
* **Auto-grows** — every successfully scraped cover is added to the index, so a repost of a NEW post is caught later with zero DB2 re-scanning.
* **Per-target** — targets sharing one DB2 each load their own copy of the same fingerprints, so a cover already in the shared DB2 is skipped for BOTH targets.
* **Notifications** — skips are DM'd in batches of 10 per target, plus a mandatory flush when that target is paused (bare /pause flushes all); /status shows the per-target dupe counter.

### Duplicate protection — v45.1 updates

* **Shared DB2 = shared index** — targets pointing at the SAME DB2 channel share one fingerprint set: scanning once indexes every sibling, every auto-added fingerprint propagates to all of them, and `/dupescan 7` when target 8 shares the DB2 answers "shares the existing index — no rescan". A forced `/dupescan <n>` rebuild refreshes the whole DB2 group.
* **Pause/resume reporting** — `/pause <n>` appends that target's pending skip details (post ids + % match) to its reply; `/resume <n>` reports the target's session dupe total and clears any pending batch; bare `/pause` still DMs every target's batch.
* **Build note** — requirements pins `rapidfuzz>=3.14.6,<4`, which publishes cp314 wheels: Render's default Python 3.14 builds natively (remove the `PYTHON_VERSION=3.11.9` override).
