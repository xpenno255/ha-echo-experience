# ha-echo-experience

Private source: https://github.com/xpenno255/ha-echo-experience

One Home Assistant entry serves the whole house. Each area can have one or more Assist satellites and an optional shared display. A voice-capable screen or the assistant that heard the request can speak and ring timers. Music has a separate room speaker. The Kitchen uses this same setup with its Show and Sonos group.

Dashboard: <https://homeassistant.xpennohome.uk/echo-home/echo_show_8>

## Source and setup

The private repository contains the integration, installed dashboard definition and frontend, device profiles, agent settings, design history, tests and retired automation reference. Credentials, screenshots, audit logs and backups stay outside Git.

Versioned GitHub releases start at **v0.4.1**. After checks pass on main, a new manifest version is tagged and released automatically using its changelog notes. See [RELEASING.md](RELEASING.md) for the release and deployment process. Feature requests and bugs are tracked in the repository's GitHub Issues.

### Install (0.6.0 and later)

Since 0.6.0 the integration is self-contained: it serves its own card, registers the Lovelace resource, fills the Echo Home dashboard and owns the fast voice stop route. There is no deployment script.

1. Add this repository to HACS as a custom repository of type **Integration** and install it. HACS does not support private repositories, so the repository must be public, or install manually by copying `custom_components/echo_experience` from a release archive into `/config/custom_components/`.
2. Restart Core (not during an active timer).
3. Create `/config/echo_experience.json` from `profiles.json` (see “Add another Echo”).
4. Create an empty storage dashboard at **Settings → Dashboards → Add dashboard → New dashboard from scratch**, title “Echo Home”, URL `echo-home`, shown in the sidebar. Home Assistant only lets its own UI create dashboards; the integration fills it.
5. Add **Echo Experience** in Settings → Devices & services. Setup adds the card resource `/echo_experience/echo-experience.js?v=<version>`, fills the dashboard and registers the voice stop phrases.
6. Repairs lists anything that needs a hand: a legacy stop automation still enabled, a dashboard that looks hand-edited, YAML-mode resources. Each message says what to do.

Profile changes: edit `echo_experience.json`, then call `echo_experience.reload` (admin only) or reload the integration. Reload resets selected speakers to their defaults and forgets ringing alarms. Integration updates through HACS need a Core restart, and a Core restart never swaps a custom element a browser has already loaded: reload the Kiosk browser (Kiosk Satellite remote admin → reload page, or power-cycle the Echo) after every update so it fetches the new versioned card.

### Music background (0.8.0 and later)

Settings → Devices & services → Echo Experience → **Configure**: keep or change *Manage the Echo Home dashboard*, pick an **Echo**, then choose its music background. Each Echo keeps its own choice; saving one Echo leaves the others and the dashboard setting as they were.

- **Artwork wash** (default): blurred artwork behind a dark layer for readable text.
- **Colour atmosphere**: colours sampled from the artwork; falls back to the theme palette when the image cannot be read.
- **Full-bleed**: the artwork fills the background under a directional shade.

Only the background changes. Every style keeps the same foreground: cover on the left, track details and controls on the right. Radio shows the station artwork the player supplies (Sonos with Absolute Radio provides a branded station picture in `entity_picture`); there is no separate logo lookup, so a player without artwork shows the usual fallback. A missing or unrecognised stored choice reads as Artwork wash. Choices live in the integration options, so `echo_experience.json` needs no edits. Saving reloads the integration; reload the Kiosk browser if the card does not pick up the change.

### Upgrading from 0.5.1 (SMB deployment)

1. Install 0.6.0 through HACS or by copying the release's `custom_components/echo_experience` over the existing folder, and restart Core while idle.
2. Setup replaces the `/local/echo-experience/echo-experience.js` resource with the integration-served one, adopts the existing `echo-home` dashboard (it matches the 0.5.1 generator output exactly, so it is recognised) and stamps it with a generated marker after saving a backup to `.storage/echo_experience.dashboard_backups`.
3. A repair issue asks you to disable automation **Stop Sonos in Voice Assistant Area** (id `1757961047860`). Disable it, then reload Echo Experience. The built-in route registers and the issue clears. Reload the Kiosk browser so it loads the integration-served card. Test bare “stop” and “stop music” from the Echo and the kitchen HA Voice.
4. Behaviour change: music stop now targets the Echo's *selected* speaker (the same one playback uses), not always the configured default. Selection resets to the default on reload or restart.
5. After a few days, delete the disabled automation and `www/echo-experience/` on the config share. `automations/legacy_voice_music_stop.json` keeps the last generated automation for reference.

**Rollback to 0.5.1.** An integration reload does not unload Python: Home Assistant keeps the imported 0.6 module until Core restarts, so the route would still be registered. Order matters:

1. While idle, disable the Echo Experience config entry (Settings → Devices & services → Echo Experience → ⋮ → Disable). Leave the legacy automation disabled for now.
2. Put the 0.5.1 files in place: HACS → Echo Experience → Redownload → 0.5.1, or copy `custom_components/echo_experience` from the 0.5.1 archive. Restore `www/echo-experience/echo-experience.js` on the config share from that archive.
3. Recreate the Lovelace resource `/local/echo-experience/echo-experience.js?v=<any new key>` (type module) and delete `/echo_experience/echo-experience.js?v=0.6.0`. If the dashboard changed, restore the newest entry from `.storage/echo_experience.dashboard_backups` through the raw configuration editor (drop the `echo_experience_generated` key).
4. **Restart Core** while idle. Only now is the 0.6 route gone.
5. Re-enable the Echo Experience entry, then re-enable automation `1757961047860`. Reload the Kiosk browser.

## Everyday use

- “Set a pasta timer for twelve minutes.” / “How long is left?” / “Pause the pasta timer.” / “Cancel the pasta timer.” / “Stop” or “Stop the timer” while its alarm sounds.
- “Set an alarm for 7 AM.” / “Wake me up at half past six tomorrow.” / “What alarms do I have?” / “Cancel my alarm.” / “Stop” while it sounds.
- “Set an alarm for 7 AM every weekday.” / “Skip tomorrow’s alarm.” / “Move my alarm to 7:30.” / “Set an alarm for 7 AM in the bedroom.” / “Snooze” when it has just rung.
- “Put YouTube on.” / “Switch the TV to HDMI 4.” / “Put iPlayer on the living room TV.” / “Pause the TV.” / “Turn the TV down.”
- “Set the bedroom heating to 18 degrees.” / “Turn the heating up.” / “Boost the hot water.” / “Cancel the hot water boost.”
- “Open my chilli recipe.” / “Next step.” / “Read this step out.” / “Show me the ingredients.” / “How much cumin?” / “Make it for six.” / “Set a timer for this step.” / “Close the recipe.” (see [Cooking from a recipe](#cooking-from-a-recipe-0350))
- Two or three in one: “Turn off the lights and stop the music.” / “Turn off the hall and landing lights.”
- “Play Absolute Radio.” / “Play Mammoth.” / “Pause the music.” / “Set the music volume to thirty percent.” / “Turn it up.” / “Turn the volume down.” / “Louder.”
- “Will it rain tomorrow?” / “What is the weather this week?”
- “How do I defrost 400 grams of mince in my microwave?”
- “What is 350 Fahrenheit in Celsius?” / “Convert 250 grams to ounces.”
- Existing home commands such as “Turn on the kitchen lights.”

The home screen uses the approved muted gradient, with a large clock and current weather beside the date. The cloud button opens the blue/slate weather view. The overflow menu holds touch shortcuts for Home, Timers, Music, Weather, HomeGuide, Controls and Conversions. The answer view is voice-first: a muted question above a large answer (long answers scroll in their own panel), and conversions show the original amount small with the converted value large; no manual conversion form is shown. Timers state Running, Paused or Finished in words; one timer is shown large, several in a balanced grid, and a finished alarm is silenced through Voice Satellite (“stop” or tap the alert), not a card button. HomeGuide has a **Keep open** pin using Kiosk Hold mode; **Done** releases a pin set by that page. A pin intentionally enabled by the user survives normal idle time; if the page reloads while pinned, use **Pinned** to release it. Idle views return on their own: answers, weather, controls, an empty music view and a timers view with nothing running or ringing go back after two minutes, a guide after five unless it is pinned with **Keep open** (then it stays until **Done**). They go to the music view while music plays, otherwise home. The Kitchen Echo's screensaver dims this dashboard rather than covering it with a separate page, so this is what brings it home.

Playback on the profile's selected speaker switches an idle home screen to large artwork and available song/artist/album or station metadata. Pause retains the artwork, stop/idle returns an automatically opened player to home, and unrelated room playback cannot take over this Echo. Playback controls and speaker selection are behind the overflow menu. Guide/timer/weather views take precedence over an automatic music transition. `screensaver.md` documents the matching dim ambient view and Kiosk setup.

The Kitchen Echo routes music exclusively to Kitchen Sonos Group (`media_player.kitchen_sonos_group_ma`). The Echo itself remains the speech and timer-alarm output and displays Sonos artwork and playback metadata. The group contains the two Play:5s bonded as Kitchen Sonos, Dining Room Sonos (Play:1), and Move Sonos (Move 2). Other Echo profiles can have their own configured music targets; a configured default is restored on integration/Core restart. Voice requests naming a configured speaker override the current selection. Generic device controls use Home Assistant's existing entity permissions and more-info dialogs.

See [CONVERSIONS.md](CONVERSIONS.md) for supported units, the distance-conversion fix, upstream release review and HACS findings.

## Cooking from a recipe (0.35.0)

Recipes are saved in HomeGuide (by link or by pasting them) and read from there through its Home Assistant integration; nothing has to be set up here.

- **One recipe per room.** Any Echo in the room can go on with the open recipe. It ends with “close the recipe”, when another is opened, or four hours after it was last used. A restart of Home Assistant forgets it.
- **Linked recipes.** HomeGuide knows which recipes use another one. Opening the other one keeps the first at its step and servings; “back to …” and “close the recipe” return to it.
- **Appliance guides.** For a cooking question such as “How do you cook burgers in the air fryer?”, Echo Assistant looks up the named appliance in HomeGuide and answers from the manual. It uses appliance names, aliases and model numbers from your catalogue. Ask for a recipe explicitly to search your saved dishes.
- **By rule.** Opening, listing, steps, ingredients, amounts, oven and hob settings, servings and the step's timer do not use the language model. “Next” and “go back” alone are for the recipe only while no music plays. “Next step” always is.
- **By the model.** Echo Assistant offers the saved recipe tool when you ask for a recipe or have one open in the room. For a question about the open dish it reads the recipe first.
- **Read aloud.** Measures are spoken in full (“1½ tsp” is “1 and a half teaspoons of”). Where a line gives both, grams are read and cups or pounds are left out.
- **Quiet with a screen.** Moving through a recipe changes the page and gives the action sound at most. It is read out when the request has “read”, “say”, “tell” or “repeat” in it; direct questions are answered in words. A room without a screen gets the steps spoken.
- **On the screen.** The view `recipe`, with the pages Overview, Ingredients, Method and Notes, turned by voice or touch. A timer that starts or rings does not cover it. The screen is kept on for 90 minutes after the last use when the profile has a `kiosk_hold`.

## Louder and quieter

“Turn it up”, “turn the volume down”, “louder”, “a bit quieter” and the like move the room's speakers one step. The step is the profile's `volume_step`, a share of full volume from 0.01 to 0.5; the default is 0.05, five points on a Sonos. Set it per Echo in `echo_experience.json`, for example `"volume_step": 0.08`, and reload the integration.

- **Which speakers.** Each of the profile's `native_players` that is playing, else all of them; a profile without native players, or a request that names a speaker, moves that one player. Every speaker moves by the same step, so the balance between them stays as it was.
- **While the music is ducked.** The request is itself a voice turn, so the speakers are at a tenth of their level when it arrives. The step is applied to the level each one goes back to, and the music returns there when the turn ends.
- **Without the model, in every room.** A phrase made only of the plain words (turn, volume, music, sound, radio, up, down, louder, quieter, a bit, please and similar) is carried out directly: no model, and nothing is said while music plays, since hearing it change is the answer. With nothing playing the Echo says “Volume up.” or “Volume down.” “Turn it up” and “turn down”, which do not name the sound, count only while music is playing. At the end of the scale the Echo says so.
- **Levels and amounts (0.28.0, every room since 0.30.0).** “Set the volume to 30”, “volume 50 percent”, “set to 30%” and “half volume” set every one of those speakers to that level. A number is a percentage as the Sonos app shows it: “volume 5” is 5 percent. “Turn it up by 10” moves 10 points, “a lot louder” and “much quieter” move three steps, “turn the music right down” sets 0. “Mute” pauses the music while it plays and “unmute” plays it again while it is paused. A request that names a room, a speaker, the TV or anything else goes to the model. One that does not name the sound (“set it to 30 percent”, “turn it right down”, “max”) counts only while music plays. A number needs the word volume, a percentage or a direction (“turn the music down to 20”), so “put the radio on 2” stays a station request. With nothing playing, the Echo says the new level, for example “Volume 30.”
- **The limit.** Nothing spoken sets a speaker above the profile's `volume_max`, 0.7 by default (0.05 to 1, whole percentages). “Full volume” sets 70, “set the volume to 90” sets 70 and the Echo says so, and “turn it up” stops at 70. A speaker set higher from the Sonos app keeps its level and can still be turned down. The model's actions follow the same limit.
- **Everything else** goes to the model, which has `volume_up` and `volume_down` on `echo_music` for a request with no number (“it's too loud”), with `steps` 3 for “a lot”, and `volume` for one with a number. That sets all the room's speakers in the same way.

## Sonos ducking

The integration lowers playing kitchen Sonos speakers during voice activity on either the Echo or kitchen Voice device, then restores each speaker’s original volume. Shared speakers stay ducked until all active voice devices finish. See [DUCKING.md](DUCKING.md) for configuration, recovery and tests. The old YAML ducking automation remains disabled.

## Design and routing

`custom_components/echo_experience` provides authenticated WebSocket actions, per-device display events and an Assist LLM API named **Echo Experience**. It wraps the existing HomeGuide lookup so manual evidence can be displayed, and adds deterministic conversions, weather forecasts, music controls and native voice timer actions.

The **Echo Home** conversation agent is a separate subentry of the existing local model provider. The **Echo Home** pipeline copies Whisper, Kokoro and the Emma voice from `spark-vllm-8001`. Existing conversation agents and pipeline definitions remain available.

`custom_components/echo_experience/www/echo-experience.js` is a dependency-free custom Lovelace card. There is no assistant conversation state in a global dashboard helper. A profile is chosen explicitly by each dashboard view. Unknown device IDs receive no Echo-specific control tools; unknown profiles fail closed. Timer changes verify the timer belongs to the profile's device. Music targets are restricted to its configured speaker list. Tracks, artists and albums are resolved before playback; see [music matching](MUSIC_MATCHING.md) for supported aliases, ambiguity handling and validation.

The integration reacts to `voice_satellite_chat` and `voice_satellite_timer` (browser runtime) and to `esphome.kiosk_satellite_timer` plus the conversation chat log (native runtime, see below). It does not infer control actions from spoken replies. Source lookups and tools publish structured results, while conversation events add the actual spoken answer. Namespaced tool names are normalised. Native Voice Satellite owns timer alarms and dismissal; this integration never creates a second alarm.

Home Assistant removes a finished timer from its timer manager before Voice Satellite fires the `finished` event, so a ringing alarm is not a timer any more. The integration records finished timers per Echo as *ringing* until dismissed. Voice Satellite offers no service or WebSocket command to dismiss its alert; only its browser session can (on-screen double tap, Escape, stop word, or, on 2026.9.10+, the native Kiosk alert). The Echo's own dashboard card therefore asks that session directly (`window.__vsSession.timer.dismissAlert()`) when asked and reports whether its `alertActive` flag actually cleared, falling back to the Escape/double-tap gesture on older builds. Only the browser that hosts the profile's Voice Satellite session may do this: the card checks that Voice Satellite's global `#voice-satellite-ui` element is mounted in its document and that the browser's satellite equals the profile's `satellite`. Voice Satellite identifies its satellite per browser: it hydrates `voice_satellite/get_panel_settings` into localStorage `vs-panel-config` (which carries `satellite_entity`) and, once validated against `hass.entities`, stores it in localStorage `vs-satellite-entity`; `window.__vsExternalSettings.get().satellite` exposes the same value. The card reads those in that order. Other dashboards (a phone or laptop) subscribed to the same profile never act on or report about its alarms. Mini-card layouts render their alert inside a shadow root and are not supported. Reports are bound to the requesting profile and to the timer ids in the request, so a foreign or stale report is ignored and a timer that finishes after the request keeps ringing. `echo_timer` operations `cancel`/`dismiss` and the `echo_experience.dismiss_timer` service both wait up to four seconds for that report and never claim success without it; the service also requires a calling user to be allowed to control the target satellite, and resolves companion satellites to their Echo through the entity registry. The fast sentence automation (see [VOICE_STOP.md](VOICE_STOP.md)) gives bare “stop” to a ringing alarm on the originating Echo first and to music otherwise; explicit music phrases skip timers, and “stop the timer”-style phrases go through the LLM tool. Alarms silenced on the device by tap or stop word are reported by the hosting card so the server's ringing list stays honest; unreported entries expire after an hour.

Weather uses the profile's weather entity for both speech and display. Forecasts are cached for ten minutes, with the retrieval time shown. Conversions use decimal arithmetic and defined units. Unspecified cup/pint/fluid-ounce standards and conversions between volume and mass are rejected for clarification.

## Kiosk Satellite native runtime (0.8.0)

Kiosk Satellite can run Voice Satellite natively, as a plain ESPHome Assist satellite, instead of inside the dashboard through the Voice Satellite integration. One Echo then has two voice identities: the browser satellite (`satellite`, `device_id`) and the Kiosk's ESPHome satellite. The same build serves both, so switching runtimes needs no reinstall. Design and evidence: [docs/native-satellite-design.md](docs/native-satellite-design.md).

- **Identity.** The native identity is derived at load from the ESPHome device that owns the profile's `kiosk_*` entities (its single ESPHome `assist_satellite`); nothing in `echo_experience.json` has to change. An explicit `"native": {"satellite": "assist_satellite.…", "device_id": "…", "node": "ks_…"}` wins. Ambiguity (no or several satellites, or a clash with another profile) leaves the Echo dashboard-only and is logged. Echo tools, the stop route, ducking, timer ownership and the dashboard accept either identity; nothing else is ever matched.
- **Runtime selection.** `runtime` is `auto` (default), `dashboard` or `native`. Requests and events already say where they came from, so only timers without an origin (the card's form, the dismiss service) need a choice. `auto` uses the native identity while its satellite is connected and holds Home Assistant's timer handler, otherwise the browser one, and a voice request starts its timer on the satellite that heard it. A pin in **Settings → Devices & services → Echo Experience → Configure** (`runtime_<profile>`; stored in `.storage`, no file access needed) overrides both the profile file and auto, including the origin rule. Saving reloads the integration, which forgets ringing alarms: change it only with no timer running.
- **Timers.** Native timers start through Home Assistant's timer manager on the Kiosk's ESPHome device, follow `esphome.kiosk_satellite_timer` (same fields as `voice_satellite_timer`, plus `dismissed`), and ring on the Kiosk's own alert. “Stop” (stop route, `echo_timer` cancel/dismiss, `echo_experience.dismiss_timer`) asks the Kiosk what rings (`esphome.<node>_vs_list_timers`), silences it with `esphome.<node>_vs_cancel` and only claims success after the Kiosk's `dismissed` events (or its list) confirm it. For a stop the Echo hears itself, `vs_cancel` is never called when nothing rings, because it would end the turn asking to stop; a stop from a relay input does use it to end an answer the Echo is speaking (see [VOICE_STOP.md](VOICE_STOP.md)). **The Kiosk silences every ringing timer at once**: “stop the pasta timer” while two ring silences both, and the reply says which others went quiet. A tap on the alert pill clears the dashboard's Finished card through the same event. The Kiosk stop word is not needed and was left off.
- **Answers.** No `voice_satellite_chat` exists in native mode. The answer is read from the conversation's chat log, tied to the asking Echo when its Echo tools are built, and shown in the answer view (or added to the tool's view) exactly as before. Turns that never reach the LLM APIs show nothing on the dashboard; the Kiosk overlay still shows them. The dashboard sits paused under the Kiosk overlay during a turn and shows the answer when the overlay closes.
- **Fail-soft.** Missing registries, an unloaded ESPHome device, the native services only existing while native runs, or a moved private Home Assistant API (chat log context, timer manager) disable only the native path with one log line. The browser path keeps its 0.7.0 behaviour.

**Switch to native.** Install 0.8.0 (HACS, then a Core restart while idle, then reload the Kiosk page, e.g. `button.amzn_echo_show_8_reload_page`). On the Kiosk remote admin run the app's own migration with nothing carried over: `POST http://<kiosk>:2324/api/commands/vsMigrate` with `{"satellite": "assist_satellite.echo_show_8", "groups": []}` (it rolls back by itself on failure). If the Kiosk's ESPHome selects (Assistant, Wake word, Finished speaking detection) stay `unavailable` afterwards, reload the Kiosk's ESPHome config entry (Settings → Devices & services → ESPHome → the Kiosk → Reload, or `homeassistant.reload_config_entry` with its entry id; here `01M2KD1HY0ZR19EPPN026M24B0`). Echo Experience follows on its own with `auto`; pin `native` in the options only if needed. `scripts/live_native_check.py --phase B` checks it; `--runbook` prints the full sequence.

**Switch back.** `POST http://<kiosk>:2324/api/commands/vsRollback` with `{}`, set any options pin back to `auto`, then `scripts/live_native_check.py --phase A`. To remove 0.8.0 entirely, run the switch back first, then reinstall `v0.7.0` through HACS and restart Core; 0.7.0 ignores the new options.

## Echo Relay (listen on a Voice PE, answer on the Echo)

For an Echo with poor microphones. A Voice PE does wake word and speech-to-text only; the Echo runs the turn, speaks and shows the answer.

1. Profile: add `"input_satellites": ["assist_satellite.<voice_pe>"]` to the Echo's profile (optional `relay`: `pipeline` Kiosk Assistant slot, default 1; `duration`, default 15; `wake_cue`, default true; `fallback_agent`, default `conversation.home_assistant`; `wake_words`, default `["alexa"]`). Reload Echo Experience.
2. Create an Assist pipeline "Echo Relay": same speech-to-text as the Echo's own pipeline, conversation agent "Echo Relay" (`conversation.echo_relay`), with TTS enabled for local answers and fallback.
3. Select that pipeline on the Voice PE and turn off its wake sound (the Echo gives the cue). Set the Echo's wake word to `no_wake_word`.
4. Say stop to the Voice PE: the stop route answers it directly. A sounding alarm is silenced first, otherwise the answer the Echo is speaking is ended, otherwise the music stops. Any short phrase that is only "stop" counts ("Stop, stop!", "stop it please"), and while an alarm sounds so does every "stop ..." phrase and any other short phrase with "stop" in it ("The next stop." is how speech-to-text once heard "Alexa, stop."), unless it is plainly another request ("Play Don't Stop"). A running timer is only cancelled by "stop timer" or "stop <name> timer".

A wake word at the front of the transcript (`relay.wake_words`) is taken off first, so an echo-dot-assist input can run with **Wake word in the request** on (its settings page, Voice). Speech-to-text then hears "Alexa, set a timer" whole; without it the Dot has to guess where "Alexa" ends and the first word of a request said in one breath often comes out wrong ("Let's set a timer").

While the Echo has a running or ringing timer, a misheard "stop timer" (a short "stop ..." phrase close to it, such as "Stop time, Matt.", "Stop Tone Up." or "Stop, tie them up.") is sent on as "Stop the timer."; phrases that name the music or a household device are never rewritten.

If the Echo's Kiosk satellite is unavailable the relay hands the turn to `fallback_agent` and the Voice PE answers itself. If the satellite looks available but does not acknowledge the request within four seconds (a Wi-Fi drop), the Voice PE says "Sorry, I couldn't reach the <Echo name>. Please try again."; this needs a text-to-speech engine on the relay pipeline. A request made while the Echo is still speaking interrupts that answer. Empty relay speech makes Home Assistant skip text-to-speech, so the Voice PE stays silent and goes idle. Answers ending in a question may still make the Echo listen for a follow-up.

## Add a standalone Dot (0.14.0)

One Echo Experience entry serves the house. The `area_routing` section of `profiles.json` enables automatic discovery. Its Music Assistant entry and weather entity are shared defaults. Existing standalone profiles and legacy relay inputs keep their assignments. For a display with an area, the registry determines which room an assistant joins. Leave the Kitchen microphones on **Echo Relay**.

1. Add an echo-dot-assist Dot 5 to ESPHome and assign its device to the correct Home Assistant area. Select **Echo Home** as its assistant and enable the desired wake word. This integration leaves those device settings under your control.
2. Expose the room light group to Assist and assign it to the same area. The `echo_lights` tool picks a single exposed group, or a single exposed light if no group exists. Multiple groups, unknown rooms and missing permissions stop that tool. The shared agent still has general home controls for named devices. The room prompt is guidance for those tools, not a permission boundary.
3. Assign the native Sonos speaker to the area. The integration matches its hardware ID to the direct Music Assistant player, even if that player has no area. Without a Sonos it checks for a single matching Dot player by factory name and model. Ambiguous outputs leave music unavailable. Use an explicit `screenless: true` profile with the actual satellite, ESPHome device ID, weather, music player and optional `room_light` for exceptions. Such a profile pins its music target.
4. Verify “What room am I in?”, “Are the lights on?”, “Play Absolute Radio” and “Stop the music” from the Dot. Test at a suitable volume. Dots do not need dashboard views. Their firmware handles finished timer alerts. Kiosk alarm dismissal is specific to the Show.

After the initial install, Home Assistant registry changes refresh discovered profiles, stop ownership and volume ducking without reloading the integration. A Dot's identity follows its device ID when it moves. Keep its satellite on the device's inherited area so the agent and the room tools agree. The `agent.json` prompt uses the device area. For screens without one it reads the configured area via the `display_areas` attribute of `conversation.echo_relay`. If you renamed that entity, update the template in the agent. Both Echo Home and Echo Relay need TTS for local answers.

**Upgrade from the Study trial.** The 0.13.4 live profile pins the Study speaker and generates two unused Study views. Install the new integration and replace that trial profile with the top-level `area_routing` settings in `profiles.json` together. Keeping the explicit Study profile would override discovery. Preserve any later Kitchen edits. Restart Core when idle, then reload the Show's browser. Verify the Kitchen views and relay before adding rooms. Changes to `agent.json` are applied separately in Echo Home.

## Assist names and albums (0.17.0)

`assist_areas` opts in the **listening** area. The supplied profiles enable the Study, Living Room, Studio, Bedroom and Kitchen. Keep the area IDs in the Echo Home prompt in sync with this list. On 0.17.0, reload Echo Experience after editing profiles and update the prompt separately. Changes to exposed entity or area names and aliases are read on the next request. Only TVs and lights accept power commands through this resolver. A configured room group keeps its motion override even by alias. Individual lights have no override.

An administrator can preview a power command over Home Assistant's authenticated WebSocket. Use the profile slug for the listening room. With `lookup: true`, supply a bare name to check any exposed registry entity with a state. This inspects the route only. It never changes a helper, calls a service or checks whether a physical device responds.

```json
{"id": 1, "type": "echo_experience/resolve", "device": "dot_<device_id>", "text": "Turn off the lights"}
```

Try "Play the latest album by Royal Blood" or "Play Royal Blood's most recent album". The resolver compares dated, available studio albums returned by Music Assistant, skipping singles, EPs, special editions and future dates. A missing artist or unresolved date tie leaves playback alone. The catalogue is cached for up to five minutes. The existing music WebSocket action with `action: search`, `media_type: album`, `artist` and `query: latest` previews the selection without playing it.

## TV power and Christmas lights (0.16.1)

`profiles.json` lists native TV media players in `televisions`, with additional spoken names for each one. Assign each TV to its Home Assistant area, expose it to Assist and verify that it supports both turn-on and turn-off actions. Use the matching Echo Home prompt in `agent.json`.

- "Turn off the TV" uses the listening Echo's area. A missing or ambiguous local TV requires a name. A paired screen uses its configured area.
- Conversational requests work for both TVs and Christmas lights. Try "I'd like to turn on Christmas lights", "Can we put the TV on?" or "Would you mind switching off the Study TV?"
- "Turn on the Study TV", "switch the LG TV off" and "turn on the television in the Living Room" use the named TV from any registered Echo. The tool checks the original request, current area assignments, Assist exposure and control permission.
- "Xmas lights", "Xmas tree lights", "Christmas lights" and "Christmas tree lights" share the single `christmas_light` entity from the Govee local integration. Add these names as Assist aliases as well. The tree bypasses room motion overrides. Existing automations that follow its state still control their festive plugs.

An accepted power request only confirms that Home Assistant accepted the service call. Check wake from standby separately. For this setup the Samsung needs a turn-on automation and the LG blueprint needs a configured Wake-on-LAN button or custom action. Keep hardware addresses in Home Assistant.

## Voice overrides for motion lighting (0.15.0)

Add `lighting_overrides` alongside `devices` in `echo_experience.json`. Each key is a Home Assistant area ID. This example enables one room.

```json
{
  "lighting_overrides": {
    "study": {"light": "light.study"}
  }
}
```

The full `profiles.json` delegates the Study, Studio, Living Room, Bedroom and Kitchen to their lighting automations. The Living Room needs no pause: a voice request replaces its delayed scene. Install the [Kitchen v2 controller and helpers](https://github.com/xpenno255/ha-room-lighting/blob/main/automations/README.md#room-lighting-controller-v2) before enabling the Kitchen profile. It handles the sunrise and sunset schedule, wall dimmer, holiday replay and five-second vacancy timer without scene resends.

- The helper defaults to `input_boolean.<area_id>_lights_override`. Set `helper` for a different ID. Each room needs its own helper. An assigned helper must belong to the target area. Omit `light` to use the usual single exposed room group or light.
- Voice off (including 0%) sets the boolean on, even if the light is already off. On or positive brightness clears it. Motion, vacancy, status questions and dashboard actions do not write this helper through Echo Experience.
- A mode-based room can use e.g. `{"helper":"input_select.bedroom_lights_mode","off_mode":"off","on_mode":"on"}`. On only replaces the off mode. Existing automations can still change a selector, so a scheduled mode change can end an override. Use a dedicated boolean in the room automation if off must persist across schedules.
- When an on request releases a helper, `settle_seconds` (default 0.2, range 0-10) gives the room automation time to apply its scene before the final light command. Allow for delayed scene resends. If a later light command fails, check the helper as it may already have changed.
- Restart Core for the Python update. Subsequent profile changes need an Echo Experience reload when timers are idle. Apply the matching `agent.json` prompt separately. For named rooms, say the HA area name as in “turn off the Study lights” or “turn on the lights in the Study”. Both `echo_lights` and `echo_power` honour the override for a configured room group. Individual lamps, general service calls and other agents bypass it.

Check a new area by saying “turn off the lights”, confirming its helper, letting occupancy clear and walking back in. The room should stay dark. Say “turn on the lights” and check that motion control resumes. Also test a percentage with the override active.

### Automation-controlled lighting (0.18.0)

Set `automation` alongside a pinned `light` in a room's override rule to delegate group commands. Update the existing automation first. The supplied Bedroom example is in [`automations/bedroom_lights.yaml`](https://github.com/xpenno255/ha-room-lighting/blob/main/automations/bedroom_lights.yaml). Keep its existing Home Assistant ID and do not install a duplicate. Each room needs its own enabled automation. A disabled or unavailable controller blocks the request before the mode changes.

- For the Study and Studio, install [`automations/room_lighting.yaml`](https://github.com/xpenno255/ha-room-lighting/blob/main/automations/room_lighting.yaml) as `blueprints/automation/xpenno255/room_lighting.yaml` first. Update the existing automations from [`automations/study_lights.yaml`](https://github.com/xpenno255/ha-room-lighting/blob/main/automations/study_lights.yaml) and [`automations/studio_lights.yaml`](https://github.com/xpenno255/ha-room-lighting/blob/main/automations/studio_lights.yaml). The optional `voice_light` input matches the pinned light. The Study keeps its 60-second delay and holiday replay. The Studio uses 15 seconds and its off scene.
- In the Living Room, update [`automations/living_room_lights_vacancy_off.yaml`](https://github.com/xpenno255/ha-room-lighting/blob/main/automations/living_room_lights_vacancy_off.yaml) and [`automations/living_room_lights_apply_mode.yaml`](https://github.com/xpenno255/ha-room-lighting/blob/main/automations/living_room_lights_apply_mode.yaml) together. Voice commands send the `echo_experience_living_room_lights` event to restart or cancel the same 60-second countdown used for occupancy. The controller preserves TV and movie scenes. Dimming affects the main and Govee lights. Explicit off also includes the cabinet strip.

After applying the helper, Echo Experience calls `automation.trigger` with conditions enabled and an `echo_lights` variable containing `entity_id`, `action` and optional `brightness_pct`. It returns once the request is dispatched. The automation owns the lights and timeout. A normal Bedroom request activates the same scene as motion. A percentage sets brightness directly within the automation. In normal mode, vacancy or a voice-on request while vacant starts a 30-second delay. Occupancy or a new request restarts the automation, cancelling any previous delay. Reading mode stays on and manual off still blocks motion. Individual lamps keep their normal direct controls.

Keep the `automated_lights` area list in the Echo Home prompt aligned with the delegated rooms. This removes direct light service examples for those assistants. Check both “turn on the lights” and “turn on the Bedroom lights” through the actual Assist pipeline. Confirm a new automation trace with `echo_lights` in the variables for each command. A voice reply or a successful light change alone cannot confirm the automation ran.

## Share a screen in any area (0.14.0)

Leave the display out for voice-only use. With `area_routing` enabled, all eligible assistants in an area share its configured screen, timer list, results and music selection. The screen keeps one dashboard path and one screensaver path as Dots join and leave. Each timer runs on the device selected at creation. Moving a Dot does not transfer an existing timer to another speaker.

- **Tablet or browser** — In Settings → Devices & services → Echo Experience → Configure, select the area under **Areas with a dashboard-only screen**. For Study, open `/echo-home/area_study` on the tablet. The equivalent file default is `"tablet_areas": ["study"]` inside `area_routing`. Saved options override that list. The tablet needs a signed-in user with access to every listening satellite. With no assistant assigned, the view remains reserved and access is disabled.
- **Voice-capable screen** — Add a Kiosk profile under `devices` with its HA `area_id` and `voice_output` as shown below. In Configure, pick that display and choose **Room screen** (`screen`) or **Assistant that heard the request** (`listener`). The saved choice overrides the file. Remove any tablet entry for that area first. Save while timers are idle.
- **Assistants** — Dot 5 devices join by area automatically. For other assistants, list their entity IDs under `area_routing.assistants`, for example `["assist_satellite.office_voice"]`. A configured display's `input_satellites` also opts those devices in, with the display area used only when unassigned. Check that each device supports Assist timers and speech. An explicit standalone profile reserves its device outside discovery.
- **Audio** — Use the **Echo Relay** pipeline with TTS on the room microphones to switch outputs through Configure. Screen mode uses the Kiosk's native `vs_show` service and its Echo Home pipeline. Listener mode passes the request to `conversation.echo_home` with the original device ID. Direct **Echo Home** also works for a listener or tablet. Switch that Dot to Echo Relay before selecting screen audio. The integration never changes device pipelines. A plain tablet has no Kiosk voice service and always uses listener audio.
- **Timers** — When several assistants share a display in listener mode, voice timers ring where the request was heard. For touch timers the card asks which assistant should ring. Use the ringing device to silence its firmware alarm. The runtime pin only applies to the Kiosk voice identities.
- **Room defaults** — A configured music player takes priority. Automatic music requires one common target for the display. If the room has multiple Dot players and no shared Sonos, specify a player. For a tablet with overrides use a profile such as `{"id":"study_panel","area_id":"study","display_only":true,"music_player":"media_player.study_sonos_2","controls":["light.study"]}` in `devices` instead of selecting the area in the tablet list. Open `/echo-home/study_panel`. Optional `room_light` is still checked for area, Assist exposure and control permission.

## Add another Echo with a display

1. Set up Kiosk Satellite and create a **distinct** Voice Satellite entry for the new physical device. Never assign two Echos to the same satellite or clone the existing Kiosk device identity.
2. Add a record to `profiles.json`, using the actual IDs from HA. `id`, `satellite` and `device_id` must be unique. Obtain `device_id` from the new Voice Satellite device, not the ESPHome device. Set its Music Assistant player, weather entity, room controls and optional Kiosk entities.
3. Copy the profile file to `/config/echo_experience.json` and call `echo_experience.reload` (or reload the integration). The dashboard views and the voice stop routes are rebuilt from the profiles; a voice device claimed by two profiles stops the route from registering and raises a repair issue. Profile changes do not need a Core restart. Restarting Core is required after changing Python source code.
4. Set that Echo's start/default dashboard to `/echo-home/<id>` and its voice pipeline to **Echo Home**. Reload its page to load the registered card resource.
5. In Kiosk Media Player → Now Playing, disable the Floating Player, automatic Now Playing launch and “Now Playing instead of the screensaver” so it cannot cover timer or guide content. Leave Sendspin and music ducking enabled. Keep Voice Satellite active only on the primary HA dashboard session.
6. In the Voice Satellite panel’s timer options, enable **Hide on-screen countdown**. The dashboard supplies countdown cards/chips; native completion alerts remain enabled.
   For the matching screensaver, select Kiosk Website mode with `https://<your-ha-host>/echo-home/<id>-screensaver`; set scheduled modes to Website too, with duplicate native widgets and At a Glance off. Each generated ambient view has its own explicit profile ID.
7. Verify a timer and a conversion on each device, then check that the other Echo's screen and timer list stay unchanged. Test music on the intended output at a suitable volume.

Example profile (replace all IDs with actual entities):

```json
{
  "id": "bedroom_echo",
  "area_id": "bedroom",
  "voice_output": "screen",
  "name": "Bedroom Echo",
  "satellite": "assist_satellite.bedroom_echo",
  "device_id": "VOICE_SATELLITE_DEVICE_ID",
  "music_player": "media_player.bedroom_echo",
  "music_assistant_entry": "MUSIC_ASSISTANT_CONFIG_ENTRY_ID",
  "music_resolver_agent": "conversation.echo_music_resolver",
  "weather": "weather.met_office_weoley_castle",
  "dashboard": "echo-home/bedroom_echo",
  "kiosk_navigation": "select.bedroom_echo_dashboard_view",
  "kiosk_screensaver": "switch.bedroom_echo_screensaver_active",
  "kiosk_now_playing": "switch.bedroom_echo_now_playing",
  "kiosk_hold": "switch.bedroom_echo_hold_mode",
  "speakers": [{"entity_id": "media_player.bedroom_echo", "name": "This Echo"}],
  "controls": []
}
```

Ducking lowers `ducking.players` while any of the Echo's voice devices is busy: its own satellites, its `input_satellites` and `additional_satellites`, and, for a native Kiosk Echo, the Kiosk's own turn state, so music stays down while the Echo answers a request that an input satellite relayed.

`native_players` (optional) lists the native speaker entities behind the Music Assistant player, e.g. the Sonos members of the group; it defaults to `ducking.players`. When the Music Assistant player is idle but one of these is playing (Sonos app, Spotify Connect, AirPlay), the music view shows it and pause/next/stop, voice stop and shuffle act on that speaker's group coordinator. Music Assistant wins when both play.

**Timers and restarts.** Home Assistant does not keep voice timers across a restart. The integration journals each Echo's timers in `.storage/echo_experience.timers` and starts them again with the time left once the Echo is back after a restart; one that ran out meanwhile is announced on the Echo. The same happens when the voice device's ESPHome entry is reloaded, which empties its timer list from Home Assistant 2026.12. Ringing alarms are not carried over.

**Alarms.** An alarm belongs to the voice device that was asked and is kept in `.storage/echo_experience.alarms`. At its time the integration starts a one second timer named after it ("7 AM alarm") on that device, so the sound, the display and “stop” are those of a finished timer. A device that is away is tried every five seconds for an hour, also after a restart; then a persistent notification reports the missed alarm. Alarms ring once.

`kiosk_hold` (optional) is Kiosk's Hold mode switch. Besides pinning a guide, the integration turns it on while the Echo has a running timer or a ringing alarm, or while music plays on its speaker (the selected speaker, or one of its `native_players` playing from another app), so the screen stays at full brightness instead of the screensaver, and turns it off once no timer runs, no alarm rings and the music has been stopped or paused for 20 seconds (track changes do not flicker it). Paused timers do not hold the screen. Set `"hold_while_music": false` in a profile to let the screen dim during music as before. It only releases a hold it set itself (a pinned guide keeps its own), takes the hold back if someone else releases it while a timer still runs, and records ownership in `.storage/echo_experience.screen_hold` so a hold left on across a restart is released.

The verification tools read credentials from the untracked `.env` file or environment variables; credentials are not included in this project. `tooling.py` resolves the private audit directory (`.audit_path` or `echo_backup_dir`). Dashboard writes are tracked in `.storage/echo_experience.dashboard` (last generated config) and `.storage/echo_experience.dashboard_backups` (previous five configs).

## Recovery and practical limits

- To return the current Echo to the previous experience, select pipeline **spark-vllm-8001** and default dashboard **section-test/0**. The previous active page was **section-test/heating**. Re-enable Kiosk’s Floating Player and two automatic Now Playing settings if desired, and turn off Voice Satellite’s “Hide on-screen countdown” setting when returning to an older dashboard. Existing dashboards and old View Assist configuration are preserved.
- Removing/disabling Echo Experience does not remove native timers or Music Assistant. Select the old pipeline first so it does not depend on the removed LLM API.
- Voice timers follow Home Assistant's native lifecycle: browser navigation/reload preserves them while HA keeps running; Core restart does not promise to restore them. Do not restart Core during an active timer.
- Current screen results and the selected speaker are in memory and reset on integration/Core restart. Manual follow-up context is retained by the conversation agent per voice session, not globally across Echos.
- The source uses the installed HA 2026.10.1 TimerManager API to read paused timers accurately and enforce ownership, `conversation.get_agent_manager().register_trigger` for the stop phrases, and Lovelace's `dashboards`/`resources` storage objects. None of these is a public API; `hacs.json` states a minimum HA version only. Each feature is isolated so a failure becomes a repair issue or log line, not a failed setup. Recheck these interfaces when upgrading HA.
- In the native runtime, dismissal goes through the Kiosk's `vs_list_timers`/`vs_cancel` actions and its `dismissed` events instead; the answer view depends on the private `conversation.chat_log.current_chat_log` context variable. Both are checked at use and fail soft.
- Voice dismissal talks to Voice Satellite's browser session (`window.__vsSession.timer`, 2026.9.10+), which covers both native Kiosk alerts and the older DOM alert. Without that session the card falls back to the DOM gesture, and with neither it reports the state as unknown rather than silenced.
- Only one physical Kiosk Echo was installed during development. Automated two-profile tests verify routing and ownership; end-to-end multi-device audio/display validation requires the additional physical Echo.

## Validation

For the kitchen hold tests, clone [ha-room-lighting](https://github.com/xpenno255/ha-room-lighting) into `../room_lighting` next to this checkout. CI uses the revision pinned in `.github/workflows/checks.yml`. Update that pin when adopting changes to the controller interface.

```sh
python -m unittest discover -s tests -v
node tests/test_card.cjs custom_components/echo_experience/www/echo-experience.js
```

`verify_live.py` runs text-only requests through the dedicated pipeline using the Echo's device context. It deliberately does not claim microphone or acoustic verification. Focused deployment snapshots and live results are in the audit directory.

[TOP20_TESTS.md](TOP20_TESTS.md) documents the 386-case favourite-artist corpus, fresh music-advisor benchmark, offline CI replay and read-only live-library checks.

## Fast voice stop

[VOICE_STOP.md](VOICE_STOP.md) documents the built-in sentence route that handles “stop” and the explicit music phrases before the conversation agent. Routes come from the profiles at load time. Unknown devices never match every unassigned media player.
