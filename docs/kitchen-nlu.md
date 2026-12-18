# Kitchen voice pilot

Echo Home checks the pilot before preparing the language model. The existing stop and lighting hold handlers have priority. Only the registered kitchen Show profile (`echo_show_8`) with an effective kitchen satellite area qualifies. This includes the Show after a relay handoff. Mentioning the kitchen from another room does not enable the pilot. Other rooms keep their usual routing.

## Enable or stop the pilot

After installation, restart Core. An administrator can run this action in Developer Tools. The service requires the configured lighting holds and the Echo Home conversation fork with its pre-model hook.

```yaml
action: echo_experience.set_kitchen_nlu
data:
  enabled: true
  household_readings: false
```

Set `enabled` to false to stop local handling and pending timing observations. The settings, counters and history reset when the integration reloads or Core restarts. Toggling the pilot off and on keeps the counters and history in memory.

## Voice commands

| Try saying | Local behaviour |
| --- | --- |
| "Set a timer for one minute and thirty seconds" | Starts one timer on the connected kitchen voice device, with a limit of 24 hours. |
| "How long is left on the timer?" | Reports remaining time and whether the timer is paused. |
| "Pause the timer" or "Resume my timer" | Checks the current state before changing it. |
| "Add 30 seconds to the timer" or "Extend the timer by a minute" | Extends a running timer within the 24-hour limit. |
| "Cancel the timer" | Cancels the single running or paused timer by ID. |
| "Give me another five minutes" or "Add ten minutes to the timer" after dismissal | Starts a fresh timer for the requested extra time. |
| "Restart the timer" or "Set it again" | Reuses the recently finished duration once. |
| "What's the weather tomorrow?" or "Will it rain today?" | Uses the local daily forecast or precipitation probability. |
| "What's the living room temperature?" | Reads one matching Assist-exposed thermostat. |
| "What's the temperature in here?" | Reads the kitchen temperature. |
| "How cold is it outside?" or "What does it feel like outside?" | Reads the outdoor or apparent temperature in Celsius. |
| "How much power are we using?" or "How much solar are we generating?" | Reports current watts. Solar requires all four inputs. |
| "Are we importing or exporting?" | Reports grid direction and watts. |
| "How full is the home battery?" or "Is the battery charging?" | Reports percentage or power flow. The pilot describes up to 100 W in either direction as idle. |
| "What time is it?", "What is five miles in kilometres?" or "Are the kitchen lights on?" | Uses the existing local answers. |
| "Turn on the kitchen lights" | Uses the existing room controller and permission checks. |
| "Why is the sky blue?" | Continues to the usual language model. |

For two minutes from a single finish event, the pilot remembers the owning voice device and duration in memory. Dismiss the alarm first. A new timer, cancellation or disabling the pilot clears that context. A follow-up requires the same device with no other timer running or ringing. Model calls still need a spoken duration for a new timer.

Timer starts require an empty timer list. Status and edits require one timer owned by the requesting voice device. Named requests, multiple timers, ringing alarms, invalid durations and unsupported commands stay with the existing handlers or Echo Home. The pilot never retries a dispatched action through the model. It reports uncertainty if it cannot confirm a write.

The kitchen can answer questions about the living room, bedroom, bedroom 2, study, hall, studio and utility if exactly one readable Assist-exposed thermostat matches the room name. The household option never bypasses exposure for those thermostats. Forecasts use the Show profile's existing weather provider and require a matching daily record for today or tomorrow in Home Assistant local time.

## Household access

By default, readings require Assist exposure. The kitchen temperature then comes from `climate.kitchen`. Set `household_readings` to true only to allow kitchen voice answers from these sensors even when they are hidden from Assist. Omitting the field turns this extra access off.

- `sensor.kitchen_current_temperature`, `sensor.met_office_weoley_castle_temperature` and `sensor.accuweather_home_realfeel_temperature`
- `sensor.alphaess_house_load_local`, `sensor.alphaess_power_grid`, `sensor.alphaess_power_battery` and `sensor.alphaess_soc_battery`
- `sensor.alphaess_pv1_power` through `sensor.alphaess_pv4_power`

This option gives the pilot read access only. Global Assist exposure stays unchanged. Home Assistant user permissions still apply when the request carries a user ID. Anyone able to ask the kitchen speaker may hear the answer. Normal conversation history can contain spoken answers. Missing, invalid or incorrectly measured readings cause fallback. The grid sensor uses positive values for import and the battery sensor uses negative values for charging.

## Live timings

From the checkout, use the existing local Home Assistant client credentials with administrator access. Run `python kitchen_nlu_report.py` for the latest snapshot or `python kitchen_nlu_report.py --after 10` to exclude turns through sequence 10 in the current run. The counts cover the whole run. Medians and maxima use only the selected rows with observed values.

The admin WebSocket command `{"type":"echo_experience/kitchen_nlu","limit":50}` returns settings, counts and recent rows in chronological order. The default is 50 and the maximum is 256. The ordinary kitchen `echo_experience/state` response keeps its short `kitchen_nlu` status. Only turns reaching the enabled pilot count. Shadow predictions, stops and holds handled earlier are excluded.

- `seq` counts turns since load. `timestamp` is the approximate start in Unix seconds. `route`, `intent` and `reason` distinguish direct answers and actions, fallback decisions and unconfirmed writes.
- `ms` measures local handling from pilot entry. For actions it includes `dispatch_ms`, the time spent executing and checking the write.
- On fallback, `reply_ms` measures from the same start until an assistant answer appears in the conversation log. It includes the local decision. `first_tool_ms` and `last_tool_result_ms` are offsets from that start. With multiple calls, the interval may include additional model work. `tool_calls` counts requested tools. `failed_tool_calls` counts reported errors and unsuccessful results. `repeated_tool_calls` counts additional calls to the same tool within a turn. Repetition can be intentional and does not establish a retry of identical arguments.
- A fallback may be pending, observed, superseded by a new turn, stopped, expired after 30 seconds, or unobserved when the chat log is unavailable. A missing timing does not establish that the model failed.

These timings exclude speech recognition, synthesis and audio playback. The in-memory rows contain no transcripts, names, sensor values or device or conversation IDs. A temporary conversation ID links pending replies and is discarded when observation ends.
