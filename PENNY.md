# Penny View Assist

The Grana family's copy of [View Assist](https://github.com/dinki/view_assist_integration)
by dinki and contributors, used for the Penny wall screen (see jgrana/penny-ai).

## Pull requests

For whoever makes a change on a branch, the change-request task included. Where the task's own instructions differ on these points, this
is newer.

- **Leave the version numbers alone** (`penny_beacon/config.yaml`, `manifest.json`). GitHub numbers each merged change, and two open
  changes would clash over it. Only `PENNY_VERSION` in `penny_cards.js` and its entry in `const.py` go up when that file changes. Write notes
  in a new file `docs/penny/<request id>.md` instead of at the end of `PENNY.md`, for the same reason.
- **Show what it looks like.** Changes are approved on the wall, which shows the pictures of a pull request. If the change can be seen,
  open the changed screen with made-up data (fake `hass`, fake names) in a browser of 1080 x 1920, take a PNG of what is new, and look at
  it yourself first. For movement, a GIF of a few seconds: at most 540 pixels wide, 12 frames a second, 4 MB. Three pictures at most.
- Push the pictures, and nothing else, to a branch without history (`git checkout --orphan`) named `claude/preview-<request id>`, and link each
  one right under the first paragraph, on its own line:
  `![What to look at](https://raw.githubusercontent.com/jgrana/<repository>/refs/heads/claude/preview-<request id>/<file>)`.
  The wall shows only addresses like this. File names: letters, digits and dashes. Keep the preview code out of the commit.
- They are public: only made-up data, never a photo of the house, a camera or a real calendar.
- Nothing to see (her voice, something in the background)? Leave pictures out and say in one line how to try it.
- The first paragraph says in one to three sentences what will be different. Open it ready for review, not as a draft.
- Merging installs it: nobody has to update anything by hand after that.
- `penny/changes.py`, `penny/deploy.py`, `src/penny/Approve.tsx`, `.github/` and their tests decide what gets approved. A change request never touches them.

## Changes from upstream

- Marketplace name changed to "Penny View Assist" so it is easy to tell apart.
- No code changes yet. The integration domain stays `view_assist` so upstream updates merge
  cleanly and existing settings keep working.

## Installing in Home Assistant

Settings > Marketplace > Add from link > `jgrana/penny-view-assist` (needs the Marketplace
GitHub sign-in). Remove the upstream "View Assist" first, since both use the same domain.

## Pulling upstream updates

```
git remote add upstream https://github.com/dinki/view_assist_integration
git fetch upstream
git merge upstream/main
```

Then bump `version` in `custom_components/view_assist/manifest.json` (for example
`2026.7.0-penny.1`) and publish a GitHub release so the Marketplace offers the update.

## Sounds (2026.7.0-penny.10)

`custom_components/view_assist/penny/sounds/` is copied to `/media/penny/` at startup, so the files
show up in Media > My media and play on any speaker as `media-source://media_source/local/penny/<file>`.
`white_noise.mp3` is one hour of soft white noise (low-passed at 9 kHz, mono, 40 kbps), made with:
`ffmpeg -f lavfi -i "anoisesrc=color=white:amplitude=0.35:sample_rate=22050:duration=3600" -af "lowpass=f=9000,afade=t=in:d=3" -ac 1 -c:a libmp3lame -b:a 40k white_noise.mp3`.
Home Assistant restarts it when it ends (see penny-ai `ha/nursery_white_noise.yaml`).

## Cameras on the wall (2026.7.0-penny.11)

The wall's browser has no WebRTC, and Nest cameras only stream over WebRTC. The go2rtc app
(AlexxIT, slug `a889bffc_go2rtc`) relays them as MSE video: its config (`/config/go2rtc.yaml`,
copy in penny-ai `ha/go2rtc.yaml`) has `hass://supervisor?entity_id=camera.x` streams and only
listens on 127.0.0.1, so only the Pi (the wall) can watch.

go2rtc asks Home Assistant for the WebRTC answer with the old `camera/web_rtc_offer` websocket
command, which Home Assistant removed. `penny/camera_relay.py` registers it again on top of the
current camera API (`async_handle_async_webrtc_offer`).

Since `penny_cards.js` 0.15.0 (penny.41) the popup has its own player (`SteadyPlayer`): normal speed, two seconds behind,
through Home Assistant's app proxy. go2rtc's player changes the playback speed all the time, which the wall's browser shows as
stutter (22 s of the nursery on the wall: 235 speed changes and freezes up to 2 s, against none and one of 0.5 s). It is still
the fallback. Older notes: `custom:penny-camera` (config `stream`, `name`) shows the stream in a popup via an iframe of
go2rtc's `stream.html?mode=mse`.

## Front door card (2026.7.0-penny.13)

`custom:penny-door` (config `camera`, `lock`, `status`, optional `title`) is the popup for the building
intercom: live picture, call status and one unlock button that calls `lock.unlock`. The wall's browser
can't play MJPEG (`multipart/x-mixed-replace`), in an `<img>` or through `fetch`, so since penny.14 the card
fetches stills back to back (about 4 a second) and hides them if they stop changing. `demo: true`
never sends the unlock; use it for previews. Opened by penny-ai's "Penny: front door" automation.

## Night clock and wall brightness (2026.7.0-penny.16)

- `penny_cards.js` 0.9.0 adds a night clock to the wall tweaks: while `schedule.penny_night`
  is on, after a minute without a touch the wall shows a dim clock (time, date, outside
  temperature) over everything. A tap hides it for a minute. It stays hidden while the
  satellite (`assist_satellite.penny_assist_satellite`) is busy or a Penny card is up in a popup.
- `number.py` adds `number.wall_brightness` ("Wall brightness", 0-100) on the master entry. It
  reads and sets the monitor backlight through the Penny Kiosk REST server on
  127.0.0.1:8080 (`GET /brightness`, `POST /set_brightness`, Penny Kiosk 1.3.2-penny.5), and
  is unavailable until the monitor answers over DDC/CI. Polled every 5 minutes.
- Home Assistant side: penny-ai `ha/penny_night.yaml` and `docs/screen.md` ("Night mode").

## Recipe card (2026.7.0-penny.20)

`penny_cards.js` 0.10.0 adds `custom:penny-recipe` (config `recipe`: a Mealie recipe id/slug): the photo,
the family's notes (yellow box), ingredients in two columns with section headers, and numbered steps, in a
scrolling card with a close button. It reads the text through penny-ai's `script.penny_recipe_read`
(returns `image_id`, the recipe's Mealie UUID) and loads the photo from the Mealie app
(`a0d7b954_mealie`) through Home Assistant's ingress proxy, opening an ingress session the way the
frontend does. That needs an admin user, which the wall's `kiosk` user is. penny-ai's
`script.penny_show_recipe` (field `recipe`) opens it on the wall for 15 minutes; Penny uses it by voice,
and anything on the wall can call it to open a recipe on tap.

## Door card defaults (2026.7.0-penny.21)

`penny_cards.js` 0.10.1: `custom:penny-door` fills in our front door's camera, lock and call status sensor
(`307_third_st_front_door_*`) when its config leaves them out. The Penny Beacon home opens the card as a bare
`{type: custom:penny-door}`, so before this its picture never loaded and the unlock button failed (no lock).

## Answer bubble (2026.7.0-penny.22)

Penny's spoken answers no longer open a popup. `penny/answers.py` fires the Home Assistant event
`penny_answer` (`answer`, `question`, `seconds`) and `penny_cards.js` 0.11.0 shows it on the wall as a
small speech bubble under Penny's corner pill, with a progress line; tap to close. The pill itself moved
to the top left (over Penny Beacon's whale menu button) and is dark to match the Penny theme. The
`custom:penny-answer` card is still there for anyone who calls `script.penny_popup` with it.

## Unlock confirmation (2026.7.0-penny.23)

- `penny_cards.js` 0.11.1: after a successful unlock the door card turns its button bright green with a check
  ("Front door unlocked"), changes the headline to "Door unlocked", and closes after 6 s.
- `penny/sounds/door_unlocked.wav`: a one-second two-note chime (E5 then A5), made with Python's `wave` module.
  penny-ai's automation "Penny: front door unlocked" plays it on the wall before saying "Front door unlocked."


## Conversation log and feedback (2026.7.0-penny.24)

`penny/conversation_log.py` writes every chat log event (questions, answers, tool calls and results,
agent) to `/config/penny/conversations/YYYY-MM-DD.jsonl` and keeps 90 days. Feedback comes in as the
event `penny_feedback` (`rating` up/down, `note`, `conversation_id`): the answer bubble's thumbs fire it,
and so can a voice automation. Service `view_assist.penny_conversations` (`days`, `problems_only`,
`limit`; returns a response) groups the log into conversations and flags likely problems:
`apology_or_error`, `not_understood`, `tool_error`, `user_corrected`, `asked_again`, `thumbs_down`,
`no_answer`, `slow`. penny-ai's `script.penny_conversation_review` wraps it for the weekly review task.
The custom overlay files are fetched with `no-cache` (view_assist.js 1.0.29-penny.1) so overlay changes
reach the wall after an update.

## Centered popups (2026.7.0-penny.25)

Browser Mod pins popups 40px from the top. On the wall, `penny_cards.js` 0.12.1 adds a style to the
`browser-mod-popup` shadow root that sets `--dialog-surface-margin-top: auto`, so popups (cameras,
weather, agenda, door) sit in the middle of the screen.

## Voice feedback (2026.7.0-penny.26)

"That was wrong" / "good answer" (automation `penny_feedback_by_voice` in penny-ai `ha/penny_review.yaml`)
fires `penny_feedback` with no conversation id. The log credits it to the newest conversation whose
last thing said is not the feedback sentence itself, since the feedback is its own conversation.

## Pantry (2026.7.0-penny.27)

`penny/pantry.py`: the family's staples in Grocy (the Grocy app on the Pi, connected through the
Grocy integration; this module reuses that entry's URL and key). Publishes `sensor.penny_pantry`
(state = staples running low, attribute `items`) every 5 minutes and after changes, and the service
`view_assist.penny_pantry` (action list | update with items [{name, action used|bought|set|out, amount}]).
Names are matched loosely and refused when ambiguous. Staples that drop below their minimum go on
`todo.shopping_list`; bought ones are ticked off. The HA scripts in penny-ai `ha/penny_pantry.yaml` wrap it
for voice and for the Claude app's Home Assistant connector. The wall's Pantry screen is in penny-beacon.

## Camera popups (2026.7.0-penny.28, penny_cards.js 0.12.2)

- Front door: each new still is decoded off screen before it replaces the picture, and the "Connecting…" note
  hides once pictures arrive. Swapping src on the visible image made WebKitGTK paint it blank between frames,
  so the note flickered through about four times a second.
- Camera and front door cards use light text: they sit on the dark popup, where the light-theme greys were unreadable.

## Timer alarm (2026.7.0-penny.29, penny_cards.js 0.12.3)

- `core/timers.py`: a finished timer on the ESPHome satellite also fires `va_timer_expired` (before, only the satellite
  was told, and it didn't ring), so penny-ai's "timer done" automation can ring the wall.
- `penny/sounds/timer_chime.wav` (installed to /media/penny): three-note chime with a pause, looped by
  `script.penny_timer_ring` until stopped.
- Card `custom:penny-alarm` (title, timer_id): Stop, +1 / +5 / +10 min (scripts `penny_timer_stop` /
  `penny_timer_snooze`); a tap outside counts as Stop.

## Change requests (2026.7.0-penny.30)

`penny/changes.py`, service `view_assist.penny_change` (action draft | send | status): a spoken request to change the
wall becomes a pull request. `draft` saves the request and returns an id. `send` starts a saved Claude Code cloud task,
and is refused until the person has said something after the draft (read from Home Assistant's chat log), so Penny
has to read the request back first. Both only work inside a conversation. The task's address and token are read from
`/config/view_assist/penny_changes.yaml` (created empty). While a request is open, GitHub's public API is checked
every 5 minutes for a pull request with the line `Penny-Request: <id>`. Event `penny_change` (`status` started | ready |
merged | closed | no_pr, `request`, `title`, `url`, `session`) drives the notifications in penny-ai `ha/penny_changes.yaml`.
Tests: `penny/tests/test_changes.py` (how to run them is at the top of the file).

## Cuter Penny and more moods (2026.7.0-penny.31, penny_cards.js 0.12.4)

- Penny redrawn in `penny/whale/build_whale.py` (rounder, bigger eyes, heart tail). The water is no longer always there:
  a small spurt now and then when idle, a burst on each hop (then every 5 s) when happy, steady when alert.
- New moods: is-sorry, is-sleepy, is-sunny, is-rainy, is-chilly, is-cooking. `weatherMood()` and `quietMood()` in
  `penny_cards.js` pick them (weather card; asleep on timer and camera cards while `schedule.penny_night` is on).
- She sleeps, dim and still, under the night clock. Ticking a list item makes her happy; a failed unlock or recipe, sorry.
- Fixed: on the timer card Penny lay on her side (the ring's `svg` rotation also hit her).

## Navy popups (2026.7.0-penny.32, penny_cards.js 0.13.0)

- Every `custom:penny-*` card uses Penny Beacon's dark navy colors (they were cream and white, from the old light Beacon).
- `dressPopup()` in `PennyBase` colors the Browser Mod popup around the card (`POPUP_VARS`), so it matches whether
  `script.penny_popup` or a tap on the wall opened it. penny-ai's `script.penny_popup` sets the same colors.

## Who is speaking (2026.7.0-penny.33)

- `penny/voice.py`, `stt.py` (`stt.penny`) and `conversation.py` (`conversation.penny`): the Penny pipeline uses these two
  in place of Home Assistant Cloud speech-to-text and Claude. They pass everything on to those, and also send the audio
  to the **Penny Voice ID** app (penny-kiosk `penny_voice_id`), so Claude is told "The person speaking now is John".
  If the app is missing or slow (over 1 s after the words are known), requests work as before, without a name.
- `sensor.penny_speaker` holds the name for 30 s (attributes `person`, `tasks`, `calendar`), for automations that answer
  without Claude ("what's on my task list" in penny-ai `ha/penny_screen.yaml`).
- "Hey Penny, learn my voice" records ten sentences. While it runs, what is said is only a sample ("Voice sample" in the
  chat log), never a command. A voice that is already known can't be recorded over by voice.
- "Hey Penny, practice your name" (penny.39, `penny/wake_samples.py`) records the wake word twenty times, said in different
  ways, through the wall's microphone, to train the wake word on real voices. They wait in `/share/penny_wake/` (not backed up)
  until fetched (service actions `wake_samples`, `wake_delete`) and never go into a repository. `penny/wakeword/`:
  `receive_recordings.py` (Mac takes them in), `prepare_recordings.py` (cut, and keep a quarter apart),
  `score_recordings.py` (how many a model hears), then `train_on_mac.sh`.
- Service `view_assist.penny_voice` (status | calibrate | forget | wake_samples | wake_delete). People: `/config/view_assist/penny_voice.yaml`.
- Not a lock: a recording can fool it. Nothing may be unlocked or approved because of who seems to be speaking.
- Fixed: the first question of every conversation was missing from the conversation log and the answer bubble, because
  Home Assistant sends it with the "created" event. The log now also has who asked (`speaker`).
- Tests: `penny/tests/test_voice.py` runs Home Assistant's real voice pipeline.

## Recipes service and dinner ideas (2026.7.0-penny.34-35, penny_cards.js 0.14.0)

- `penny/recipes.py` + `penny/recipe_logic.py`: service `view_assist.penny_recipes` (returns a response). It talks to
  Mealie with the Mealie integration's own URL and token (no token of ours), like `pantry.py` does for Grocy.
  Actions: `book` (every recipe with ingredients, family notes, times made / last made / next planned),
  `read` (one recipe, notes numbered, each ingredient checked against the pantry), `note` (add, change or remove a
  family note), `check` / `shop` (what to buy for recipes or the planned meals between two dates; `shop` puts it on
  `todo.shopping_list`, skipping staples Grocy has in stock and items already on the list), and the Sunday dinner
  ideas: `ideas`, `ideas_status`, `swap_idea`, `drop_idea`, `plan_ideas`, `dismiss_ideas`.
- Water, salt and pepper count as always in the kitchen (penny.35): never put on Grocery for a recipe.
- Times made: each different day up to today a recipe was on the meal plan counts once (same rule as Penny Beacon).
- Dinner ideas: free dinner nights in the coming 7 days (no dinner planned, no "dinner/restaurant/party" event);
  an event between 4 and 8 PM makes a busy night, which gets a quick recipe (One pot, Sheet pan, or 35 minutes or
  less). Never a recipe planned soon or made in the last 14 days; longest-not-made first; one per kind (one soup).
  Kept in `sensor.penny_dinner_ideas` (attribute `ideas`) until planned or dismissed; nothing is planned without a yes.
- Card `custom:penny-dinner-ideas`: the ideas with photos, Swap and Skip per night, "Plan these". The recipe card now
  also reads the new `penny_recipe_read` shape and marks ingredients that are in the pantry or already on Grocery.
- Notes and plan changes fire `penny_open` (`refresh_recipe` / `refresh_meals`) so Penny Beacon reloads at once.
- Tests: `python3 -m pytest penny/tests/test_recipe_logic.py` (the pure logic, no Home Assistant needed).

## Pantry: new staples (2026.7.0-penny.36)

- `view_assist.penny_pantry` update items take a fifth action, `add`: makes a new staple in Grocy (fields `unit`,
  `location`, `group`, `keep` = minimum, default 1; `amount` = how many there are now). Units, locations and groups are
  found by name; a unit that doesn't exist yet is made. A staple whose name already exists is just set to `amount`, and
  `add` only matches names exactly (so "Oat milk" never lands on Milk). The response lists them in `new_staples`.

## Web answers, research and the changelog (2026.7.0-penny.37)

- `penny/research.py` + `research_logic.py`: service `view_assist.penny_research` (search, start, list, read, opened, retry,
  delete), `sensor.penny_research` (running and unread, for the dashboard) and event `penny_research` when one is done.
  Firecrawl searches and reads the pages; an AI Task without any tools plans the searches and writes the report
  (`ai_task.penny_research` if it exists, else `ai_task.claude_ai_task`). The key is only in
  `/config/view_assist/penny_research.yaml` on the Pi. The last 200 are kept; a run cut off by a restart starts again once.
  Quick answers (`search`, penny.38) also open the top three pages and return the parts that match the question; a page
  that takes over 7 seconds is left out.
- `penny/changes.py`: action `log` (every request, plus John's commits on the public Penny repositories from GitHub, cached
  for 10 minutes) and `sensor.penny_changes` (requests still open). 200 requests are kept instead of 30.
- Tests: `penny/tests/test_research.py`, same setup as `test_changes.py`.

## Stop talking, and dog walks (2026.7.0-penny.42, penny_cards.js 0.16.0)

- `penny/hush.py`: service `view_assist.penny_hush` cuts Penny off in any phase through the satellite app's local control
  channel (`ws://127.0.0.1:6055/v2`, command `listening_stop`). The media player's stop only stops music. Tapping the corner
  pill ("Tap to stop") or the answer bubble calls it. Saying "Stop" while she talks is built into the satellite.
- `penny/walks.py` + `calendar.py`: read-only `calendar.dog_walks` from the dog walker's app, Sniffr. No public feed exists, so
  it signs in as the customer and applies the same rules as Sniffr's Schedule page (weekly windows, moved, skipped and one-off
  walks). Sign-in: `config/view_assist/penny_sniffr.yaml` (made on first start). Reads every 20 minutes. Attribute `status`:
  not set up / file has a typo / ok / sign-in refused (stops until the file changes) / not answering / answer not understood.
- Tests: `penny/tests/test_walks.py`.

## Dog walks on phones too (2026.7.0-penny.44)

`penny/walks_copy.py`: after each read of Sniffr, the walks that aren't over are also written to the calendar named in
`config/view_assist/penny_walks.yaml` (`copy_to`, empty = off). Copies carry a mark in their description; only marked events
are changed or deleted. Penny Beacon hides marked events, since the wall already shows the walks themselves.
`calendar.dog_walks` attribute `copy`: off / ok / not updated / not found.


## Changing calendar events (2026-12-22)

`penny/calendar_edit.py`, service `view_assist.penny_calendar`: move an event to another calendar, change its title, time or
place, delete it (only after the person has answered), and undo. The new event is added and seen on the calendar before the old
one is deleted. Repeating events and dog walks are refused. Removed events are kept 30 days. Tests: `penny/tests/test_calendar_edit.py`.

Saying "Stop" also closes the speech bubble: `pennyCutOff` in `penny_cards.js` notices that she stopped too soon to have finished.

## Replies the house gave itself (2026-12-22)

`penny/house_replies.py`: quick commands and voice lessons are answered without Claude but stay in the same conversation, so
Claude used to "correct" them ("I don't have a way to save a voice profile"). Before each request goes to Claude they are
taken out of its history, and one note says what was asked, what the house answered and that it really happened. The
conversation log keeps every line. Tests: `test_claude_does_not_doubt_*` in `penny/tests/test_voice.py`.

Also in `conversation.py`: Penny listens on after a reply with a question anywhere in it (Home Assistant only does when the
last character is a question mark), and Claude is told that nothing happens after a reply, so it acts now or asks last (`TALK`).

## Family memory (2026.7.0-penny.45)

`penny/memory.py`: a list of lasting facts in Home Assistant's storage (`.storage/view_assist.penny_memory`), never in a repo.
`conversation.py` adds the whole list, with the rules for keeping it, to every question. Service `view_assist.penny_memory`
(list, add, change, remove, undo, review), sensor `sensor.penny_memory`. Voice: `script.penny_remember` and `penny_forget`
(penny-ai `ha/penny_memory.yaml`). Every night at 3:40 Claude reads what recognized voices said since the last review and adds
or corrects lasting facts: at most six, each needs words that were really said, never deletes, skips unknown voices. Codes,
passwords and card numbers are refused. Changes can be undone for 30 days. Tests: `penny/tests/test_memory.py`.

## 2026.7.0-penny.51 and .52 (2026-12-22)

- `penny/house_replies.py` `forget_thinking`: Claude's saved thinking from earlier requests is dropped before each new one.
  Anthropic ties it to the system prompt it was written under, and ours changes between requests; sent back, the whole
  request was refused ("Invalid signature in thinking block"). `penny/tests/test_house_replies.py`.
- `conversation.py`: an error from the agent is logged and answered with one plain sentence, not read out.
- `custom:penny-weather`: `dates` (one or two YYYY-MM-DD) shows those days instead of right now; `title`.
- `custom:penny-agenda`: `date` (YYYY-MM-DD), `days` and `title`, so any day or a weekend; the same event on two calendars shows once.
- `core/timers.py` `cancel_timer`: cancels every timer of an entity (or all). It returned after the first one.

## 2026.7.0-penny.54 (2026-12-22)

- `penny/silence.py`: Claude replies `(silence)` when what she heard clearly wasn't meant for her; `conversation.py` turns it into
  an empty reply, `penny/answers.py` shows no bubble, and the log flags it `stayed_silent` for the weekly review.
  Only for what a microphone heard, never for typed requests.
- `penny/selftest.py`: `view_assist.penny_selftest` and `sensor.penny_selftest`. Cases in `/config/view_assist/penny_tests.yaml`.

## 2026.7.0-penny.56 and .57 (2026-12-24)

- `penny/own_timers.py`: Home Assistant's own timer commands from the wall ("7 minute timer for the chicken") use
  `script.penny_timers`. Its timers live in the satellite only, so the wall couldn't show them. `penny/tests/test_own_timers.py`.
- `penny/plex.py`, `plex_logic.py`: `view_assist.penny_plex` and `sensor.penny_plex` for the wall's Plex screen: browse, bookmarks
  (kept here), and playing on the living room TV: a wake packet, Plex opened on the TV, then Plex's own remote control. Uses the
  connection of Home Assistant's Plex integration. `penny/tests/test_plex.py`.

## 2026.7.0-penny.58 and .59 (2026-12-24)

- `penny/plex.py` turns the living room TV (QN90C) on with its power button over the network (`remote.send_command` KEY_POWER). In
  standby it stays on Wi-Fi and ignores wake packets, even with "Power On with Mobile" on. This only works once Home Assistant
  has been allowed on the TV; before that the connection hangs for 30 seconds. KEY_POWER toggles, so Penny asks the TV itself
  (`http://<tv>:8001/api/v2/`, PowerState) right before pressing, gives up after 6 seconds and waits 12 before trying again. A TV
  that doesn't answer at all gets the wake packet.

## 2026.7.0-penny.60 to .64 (2026-12-24)

- `penny/plex.py` plays by sending the video to the TV itself (DLNA, Home Assistant's `dlna_dmr` entry for the TV, found by its address).
  Plex's app on the TV lists itself nowhere and has no "Advertise as player" setting, so it can't be told to play anything.
  The TV plays only plain http (tried on 2026-12-24: http plays, https stops after 3 seconds, a redirect is refused), and Plex over
  plain http would send its key across the internet. So the Pi fetches the video and passes it on at a steady pace, at
  `/api/penny/plex_stream/<random>/video.mkv`, to the TV's address only. **Always the file itself** (penny.64):
  the family's Plex server is too slow to convert, so Penny never asks for it. Of several versions she takes one the TV can play, and
  the wall says beforehand when a file may not play or have no sound (DTS, TrueHD, avi: `tv_note`).
  If the Pi's Wi-Fi gets stuck during films, this is the first suspect.
  Jumping is sent to the TV directly: it refuses the way Home Assistant writes the time.
  Quick taps on 30 seconds back or forward are one jump: several at once made the TV stop. From off to playing took 17 seconds.
  Progress goes back to Plex every 20 seconds. Not there: subtitles, and the next episode by itself.

## Asking for movies and series (Seerr)

`penny/seerr.py`, service `view_assist.penny_seerr` (find | request | list). Home Assistant's own Seerr integration (domain `overseerr`) has the
address and the key and does the talking; this makes its answers small, turns Seerr's status numbers into words ("On its way", "On Plex"),
and never requests a series without being told which seasons. Until that integration is added it answers "Seerr isn't connected to Home
Assistant yet." Voice: `script.penny_media` (penny-ai `ha/penny_seerr.yaml`). Wall: the tab Requests in penny-beacon's Plex screen.
Tests: `penny/tests/test_seerr.py`.

## Passing a request on to the owner's assistant (2026.7.0-penny.65)

`penny/assistant.py`, service `view_assist.penny_assistant` (draft | send): "ask my assistant to email the plumber" starts a
Claude Code cloud task of the owner's, which has the mail and other connections. Penny herself gets none of them. Only the
owner's recognized voice can ask (typed requests can't), Penny reads the request back, and then the owner's phone shows the exact
words with Approve and Don't send. **The tap is the lock, not the voice**: nothing leaves the house without it. Requests wait
15 minutes, in memory only; at most 10 a day. Off until `/config/view_assist/penny_assistant.yaml` (created empty) has the task's
address and token, the owner's id from `penny_voice.yaml` and the phone. Tests: `penny/tests/test_assistant.py`.

## What is merged installs itself, and merging from the wall (2026.7.0-penny.66)

`penny/deploy.py`. Every five minutes the versions on `main` (this repository and penny-beacon) are compared with the ones running, and a
newer one is installed when it is ready and nothing is going on (no timer, nobody talking, no film, nobody at the wall, everything in
`wait_for` off). `sensor.penny_deploy` says what it is doing; event `penny_deploy` says how it ended.

- The wall screen is ready when its image is on ghcr.io. This integration is ready when the branch `released` is at the same commit as
  `main`: `.github/workflows/penny-tests.yml` moves it, only after the tests passed. **Never push to `released` by hand.**
- A change that has no version number of its own gets one from the same workflow, so two pull requests never clash over it.
- After installing, every Python file is read and the disk is flushed before Home Assistant restarts.
- Pull requests are merged from the wall with the websocket command `view_assist/penny_deploy`, never a service: services show their data
  to everything that listens, and this one carries the PIN. Five wrong PINs close it for 15 minutes. Only the commit that was shown is merged.
- Key and PIN: `/config/view_assist/penny_deploy.yaml`, typed in by the owner. `auto: false` there turns self-installing off.
- **Install now** (2026-12-31): `latest` looks at once and says what is new and what an ordinary install would wait for; `install` skips that
  waiting for 20 minutes, also over the restart between the two apps, and tries a version that failed once more. No PIN: only what is
  merged and tested can be installed. A running timer survives the restart, but rings late when it ends during it.
- Tests: `penny/tests/test_deploy.py`.
