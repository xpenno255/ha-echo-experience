# Echo Home local voice handling

Echo Home checks for local answers before preparing the language model. Stop and lighting hold handlers keep priority. A registered Echo needs a matching effective area. The kitchen uses its Show profile (`echo_show_8`), including relay handoffs. Other rooms use the configured `assist_areas`. Unassigned devices skip local NLU. A spoken room name can choose which room's lights to switch, but it never changes the requesting device's permissions.

## Enable or stop local handling

After installation, restart Core. An administrator can run this action in Developer Tools. It requires configured lighting holds and the Echo Home conversation fork with its pre-model hook.

```yaml
action: echo_experience.set_nlu
data:
  enabled: true
  kitchen_household_readings: false
  kitchen_local_music: false
```

All options default to off on first installation and persist across restarts. Set `enabled` to false to stop local handling and pending timing observations in all rooms. The older `echo_experience.set_kitchen_nlu` action with `enabled`, `household_readings` and `local_music` temporarily overrides the kitchen until the next all-room action, reload or restart. Each room's counters and history reset on reload or restart.

## Voice commands

| Try saying | Local behaviour |
| --- | --- |
| "Play Private FM" or "Tune in to Private FM radio" | Looks for one exact saved station and plays it on this room's selected speaker. |
| "What's five plus six?" or "Subtract four from ten" | Adds or subtracts in the requesting room. |
| "What's 7 times 8?" or "Divide 15 by 4" | Multiplies or divides two numbers. |
| "What is 12.5 percent of 240?" | Answers 30. |
| "Set a timer for one minute and thirty seconds" or "Okay, set a timer for five minutes" | Starts one timer on the requesting voice device, with a limit of 24 hours. A leading "okay" or "OK" is accepted only before a timer start. |
| "How long is left on the timer?" | Reports remaining time and whether the timer is paused. |
| "Pause the timer" or "Resume my timer" | Checks the current state before changing it. |
| "Add 30 seconds to the timer" or "Extend the timer by a minute" | Extends a running timer within the 24-hour limit. |
| "Cancel the timer" or "Delete the timer" | Cancels the single running or paused timer by ID. |
| "Give me another five minutes" or "Add ten minutes to the timer" after dismissal | Starts a fresh timer for the requested extra time. |
| "Restart the timer" or "Set it again" | Reuses the recently finished duration once. |
| "What's the weather tomorrow?", "Will it rain today?", "What's today's forecast?" or "Is it forecast to rain tomorrow?" | Uses the local daily forecast or precipitation probability. "Tonight's forecast" uses the night's hourly rows. |
| "Will it rain on Saturday?" or "What's the high Friday?" | Uses the daily row for that weekday's next occurrence, today included, if the forecast has one. |
| "Will it rain this afternoon?", "What's the weather tonight?" or "Is it going to rain later?" | Uses the hourly rows inside that part of the day. Also accepts "this morning", "this evening", "later today" and "tomorrow morning", "afternoon", "evening" or "night". |
| "What's the living room temperature?" | Reads one matching Assist-exposed thermostat. |
| "What's the temperature in here?" | Reads the requesting room's temperature. |
| "What's the temperature?" | Reads the requesting room's temperature, then the outdoor temperature (`sensor.met_office_weoley_castle_temperature`) when that reading is allowed and valid. A missing outdoor reading leaves only the room; a missing room reading sends the whole question to Echo Home. |
| "How cold is it outside?" or "What does it feel like outside?" | Reads the outdoor or apparent temperature in Celsius. |
| "What's the hot water temperature?" or "How hot is the hot water?" | Reads the cylinder's current temperature (`current_temperature` of `water_heater.dhw_controller`) in Celsius. Whether the hot water is on, the boost and the target temperature continue to Echo Home. |
| "How much power are we using?" or "How much solar are we generating?" | Reports current watts. Solar requires all four inputs. |
| "Are we importing or exporting?" | Reports grid direction and watts. |
| "How full is the home battery?" or "Is the battery charging?" | Reports percentage or power flow. The pilot describes up to 100 W in either direction as idle. |
| "What time is it?", "What is five miles in kilometres?" or "Are the kitchen lights on?" | Uses the existing local answers. |
| "Turn on the lights" or name the current room | Uses the local room controller and permission checks. In a room whose name ends in "room", "the room lights" means that room too. |
| "Turn off the bedroom lights" from any room | Switches the named room's lights through that room's controller, with the same permission checks. A level, several rooms or a room without a single known light continue to Echo Home. |
| "Turn off the television" | Switches the one TV in the requesting room. A room without a TV continues to Echo Home. |
| "Turn on the Christmas tree lights" | Switches the configured tree from any room. |
| "Skip song", "Skip this track" or "Next song" | Moves to the next track while music plays in the requesting room. |
| "Why is the sky blue?" | Continues to the usual language model. |

Local arithmetic accepts a single operation on unitless numbers. Use figures with up to 12 integer digits or English number words through 999, with up to six decimal places. Rounded results start with "About". Multi-step expressions, division by zero and values outside the supported range continue to Echo Home.

For two minutes after a single finish, the Show remembers the device and duration in memory. A screenless Dot uses its own timer list and requires a single recent finish since enabling NLU. A Dot must report its alarm off for local timer handling. Dismiss the alarm first. A new timer, cancellation or disabling the pilot clears that context. A follow-up requires the same device with no other timer running or ringing. Model calls still need a spoken duration for a new timer.

Timer starts require an empty timer list. Status and edits require one timer owned by the requesting voice device. Named requests, multiple timers, ringing alarms, invalid durations and unsupported commands stay with the existing handlers or Echo Home. The pilot never retries a dispatched action through the model. It reports uncertainty if it cannot confirm a write.

All rooms can answer questions about the kitchen, living room, bedroom, bedroom 2, study, hall, studio and utility if exactly one readable Assist-exposed thermostat matches the room name. The household option never bypasses exposure for those thermostats. Forecasts use the requesting profile's existing weather provider and require a matching daily record for today, tomorrow or the named weekday in Home Assistant local time.

Parts of the day use hourly rows from the same cached forecast, in Home Assistant local time: morning 06:00 to 12:00, afternoon 12:00 to 18:00, evening 18:00 to 22:00, and night ("tonight", "tomorrow night") 18:00 to 06:00 the next day. "Later" runs from the current hour to midnight. Only the remainder of a period still to come counts, so a row must start in or after the current hour. A period that has ended goes to Echo Home. So does "tonight" asked before 06:00, which could mean either night. Fewer than two hourly rows in the window, an unparseable row time or any missing or out-of-range value in the window also defer. Rain answers give the highest hourly chance ("There's up to a 40 percent chance of rain this afternoon."). Forecast answers give the most frequent hourly condition, with ties going to the earliest hour, and the highest temperature. A night's clear sky is spoken as "clear". Other periods, such as weekends, clock times, "next Saturday" or a weekday with a day part, continue to Echo Home.

## Local music (off by default)

With `kitchen_local_music` (or `local_music` on `set_kitchen_nlu`) set to true, the kitchen pilot also handles explicit requests for an artist, album or track. Other rooms have no switch and stay off. Status and `kitchen_nlu_report.py` report the setting as `local_playback`, because the status check keeps the word "music" out of status.

| Try saying | Tool arguments |
| --- | --- |
| "Play songs by X", "Play some music by X" or "Play something by X" | `media_type: artist`, `query: X` |
| "Play the album T" or "Play the album T by X" | `media_type: album`, `query: T`, optional `artist: X` |
| "Play the song T", "Play the track T by X" or "Play T by X" | `media_type: track`, `query: T`, optional `artist: X` |

A bare "play X", a genre ("play some jazz"), a playlist, a station, shuffle, the latest album and anything with a second clause, a room, a qualifier or a second "by" are not recognized here. Saved stations keep their own route first. The request runs the same `music` action as the model's tool call. Resolution, the Music Assistant search and shuffle rules are therefore identical. The radio route's room, speaker and permission checks run before the search and again just before the first write.

A miss, an ambiguity, a match of a different kind (such as a saved station for an album name) or a resolution slower than 10 seconds goes to Echo Home before anything is written. The answer view is left for the model's own call. Once a write starts, the pilot answers "OK." after the same 150 ms acknowledgement as saved radio. An immediate failure gets "I couldn't confirm that. Please check before trying again.", and a late one announces "I couldn't confirm that music." The pilot never hands an attempted write to the model. While local music or a station is starting, another such request gets a busy reply. Telemetry records the intent `music.play` with the usual music stage timings, `dispatch_ms` and `outcome`, and never the names.

## Household access

By default, readings require Assist exposure. The kitchen temperature then comes from `climate.kitchen`. Set `kitchen_household_readings` to true only to allow kitchen voice answers from these sensors even when they are hidden from Assist. Omitting the field turns this extra access off.

- `sensor.kitchen_current_temperature`, `sensor.met_office_weoley_castle_temperature` and `sensor.accuweather_home_realfeel_temperature`
- `water_heater.dhw_controller`, for its current temperature only
- `sensor.alphaess_house_load_local`, `sensor.alphaess_power_grid`, `sensor.alphaess_power_battery` and `sensor.alphaess_soc_battery`
- `sensor.alphaess_pv1_power` through `sensor.alphaess_pv4_power`

This option gives the pilot read access only. Global Assist exposure stays unchanged. Home Assistant user permissions still apply when the request carries a user ID. Anyone able to ask the kitchen speaker may hear the answer. Normal conversation history can contain spoken answers. Missing, invalid or incorrectly measured readings cause fallback. The grid sensor uses positive values for import and the battery sensor uses negative values for charging.

## Live timings

From the checkout, use the existing local Home Assistant client credentials with administrator access. Run `python kitchen_nlu_report.py` for the kitchen snapshot or `python kitchen_nlu_report.py --after 10` to exclude turns through sequence 10 in the current run. Add `--device PROFILE_ID` to select another Echo profile. The counts cover the whole run for that room. Medians and maxima use only the selected rows with observed values.

The admin WebSocket command `{"type":"echo_experience/kitchen_nlu","limit":50}` returns settings, counts and recent rows in chronological order. Add the optional `device` field with the Echo profile ID to select another room. The default limit is 50 and the maximum is 256. The ordinary `echo_experience/state` response includes a short `nlu` status for configured rooms and keeps `kitchen_nlu` for the kitchen. Only turns reaching the enabled pilot count. Shadow predictions, stops and holds handled earlier are excluded.

- `seq` counts turns since load. `timestamp` is the approximate start in Unix seconds. `route`, `intent` and `reason` distinguish direct answers and actions, fallback decisions and unconfirmed writes.
- `ms` measures local handling from pilot entry. For actions it includes `dispatch_ms`, the time spent executing and checking the write.
- On fallback, `reply_ms` measures from the same start until an assistant answer appears in the conversation log. It includes the local decision. `first_tool_ms` and `last_tool_result_ms` are offsets from that start. With multiple calls, the interval may include additional model work. `tool_calls` counts requested tools. `failed_tool_calls` counts reported errors and unsuccessful results. `repeated_tool_calls` counts additional calls to the same tool within a turn. Repetition can be intentional and does not establish a retry of identical arguments.
- A fallback may be pending, observed, superseded by a new turn, stopped, expired after 30 seconds, or unobserved when the chat log is unavailable. A missing timing does not establish that the model failed.

These timings exclude speech recognition, synthesis and audio playback. The in-memory rows contain no transcripts, names, sensor values or device or conversation IDs. A temporary conversation ID links pending replies and is discarded when observation ends.

### Music tool timings

The report lists up to eight completed or interrupted music calls per observed fallback. Each call has a wall-clock `total_ms`. Stage fields ending in `_ms` accumulate time across attempts, with `_calls` giving the count. Parallel searches can overlap. Use the total for elapsed time.

- `library_search` measures library-only searches. `provider_search` measures searches that also allow providers. `saved_radio` indicates whether an explicit radio request matched a saved station.
- `catalog` and `advisor` measure uncached catalog fetches and name advice. `catalog_hits` counts cache hits.
- `shuffle` includes checking the queue before a play. `play_media` covers the blocking Music Assistant service call. `control` tracks transport calls and `publish` measures the display update following those calls.

### Saved radio and speaker startup

A simple play or tune request gets a library-only lookup with a 350 ms budget. An optional trailing "radio" or "station" is accepted. Missing, ambiguous, truncated and timed-out matches continue to the conversation agent before any write. A match replaces the queue without changing shuffle. While a local station is starting, another local station request gets a busy reply.

Echo waits up to 150 ms for an immediate service failure before saying "OK." An early acknowledgement confirms receipt. A later service error or 25-second timeout triggers a warning on the requesting satellite if the room is still valid. The local row records the acknowledgement path in `total_ms`, with `early_ack` and a separate `outcome` that can change after the reply.

For both local radio and observed tool playback, these offsets in milliseconds share the start of the room turn. They overlap, so do not sum them.

- `request_ms` marks dispatch to Music Assistant and `accepted_ms` marks successful service return.
- `playing_ms` marks a transition to playing or a changed media ID while already playing. The source is the first configured native speaker for the default player, or the selected player when no corresponding native speaker is known.
- `restored_ms` marks a return to the saved volume during a ducking cycle. It can precede playback or be absent when no volume change was needed.

The observer stops after 30 seconds, when replaced by another measured play in that room, or when local handling stops. State changes can also come from other controllers. These timings cannot measure when audio reaches the listener.
