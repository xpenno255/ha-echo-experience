# Automation ownership

## Room lighting holds

In Controls, select a room and a duration, then choose Keep on or Keep off.
Use +30 min to extend a timed hold or Resume auto to end it early. A new
hold replaces the old one. Until cancelled has no deadline.

Echo Home accepts requests such as "Keep the kitchen lights on for two hours",
"Leave the kitchen lights off until nine thirty am", "How long are the kitchen
lights staying off?", "Extend the kitchen lighting override by thirty minutes"
and "Cancel the kitchen lighting override". Omit the room for the local lights.
Ordinary off requests keep their existing override behaviour.

Install the matching Echo Home conversation fork, the lighting_holds section
of profiles.json in echo_experience.json, both lighting blueprints and the
bedroom and living room controller changes. Guard the holiday lighting actions
in those rooms with the same sensor check. Restart Core and refresh the Show.
Each room maps its light group, controller, occupancy sensor and override helper.
The integration stores the absolute deadline and restores sensor.echo_hold_<room>
on startup. Controllers skip light changes while its state is on or off.
Expiry or cancellation clears the override and asks the controller to apply
current conditions. Direct physical changes can still change a lamp.

Echo Experience owns voice-triggered views, native timer display routing, playback
view switching, Sonos ducking and, since 0.6.0, the fast voice stop route in its
integration/frontend code. No extra YAML automation is required for those behaviours.

`legacy_voice_music_stop.json` is the last generated form of automation
`1757961047860` (Stop Sonos in Voice Assistant Area). It must be disabled or deleted
in Home Assistant while Echo Experience 0.6.0+ is loaded; the integration refuses to
register its own route while that automation is enabled. Keep the file only for
rollback to 0.5.1 (see README).

`legacy_sonos_ducking.yaml` preserves the former kitchen Voice-device automation
for reference and rollback. It is disabled in Home Assistant and must remain
disabled while integration ducking is enabled. Do not import it alongside the new
implementation: two volume-restoration controllers would conflict.

Native Kiosk idle and clock schedules are documented in `../screensaver.md`.
Voice Satellite owns the voice pipeline, timer alarms and conversation overlay;
its installed settings are documented in the project README and screensaver notes.

## Room Lighting Controller v2

Install `room_lighting_v2.yaml` under `blueprints/automation/xpenno255/`.
Keep `room_lighting.yaml` for existing v1 rooms. Use one controller and a
separate set of helpers per room. Keep the helpers out of the scenes.

### Kitchen migration

1. Back up the five Kitchen automations, current modes, Echo Home prompt and
   Echo Experience configuration. Wait for the room to be vacant and dark.
2. Keep `input_select.kitchen_diner_lights_mode` with options `normal`,
   `evening`, `mood`, `night` and `off`. Create `input_text.kitchen_lights_schedule`
   (100 characters), `input_boolean.kitchen_lights_override` and
   `timer.kitchen_lights_vacancy` (five seconds, restore enabled). Let the
   helpers restore their previous values. Seed the text with `normal` by day
   or `evening` by night and set the override if the selector is already off.
3. Disable the previous Kitchen Diner vacancy and sun automations and Holiday
   Kitchen Lights. Retain them for rollback. Update the existing
   `automation.kitchen_diner_lights_apply_mode` from `kitchen_lights.yaml`.
   Replace only the actions in Kitchen Dimmer Switch v3 with
   `kitchen_dimmer_actions.yaml`. Retain its four ZHA triggers and their IDs.
4. Validate the HA configuration, apply the Kitchen rule from `profiles.json`,
   reload Echo Experience when idle and apply the prompt from `agent.json`.
   The controller uses the 0.18.0 automation interface.
5. Verify local on, percentage, named off and named on. Check the main and
   lamp groups, override and timer. Check that leaving the room restores the
   off scene once. To roll back, restore the previous prompt and profile,
   reload Echo Experience, restore the controller and dimmer by their original
   IDs and re-enable the three previous automations.

### Scene selection

Give each mode an occupied scene and optionally a vacant scene. A blank
scene uses the off scene. The Kitchen uses bright after sunrise and dimmed
after sunset, with a 300-second fade on scheduled changes and 0.5 seconds
otherwise. Holiday replay follows the historical sensor from 06:45 to 23:00.
Motion is ignored during replay. The dimmer selects normal, evening, night
or off. Each explicit press can reapply the same scene once.

Voice off and the off button block motion and schedules until a positive
command or scene selection. Use the mode dropdown or pass `room_mode` to
`automation.trigger` for manual selections. Pass `auto` to resume the
schedule. The default manual policy releases a chosen scene at the next
change of scheduled mode. Other choices are `vacancy` (release at timer
expiry) and `cancelled` (keep until explicitly cancelled). The text helper
stores the scheduled mode with a `manual/` prefix during these longer holds.

The optional weekly Schedule helper takes priority when its active block
has a valid `mode` attribute. Next comes the first matching window, followed
by the sunrise or sunset default. Solar offsets also apply to solar window
boundaries. Keep adjusted events within the same local day. Clock windows
are evaluated to the minute, including their start and excluding their end.
Overnight windows use the starting weekday. Use `overnight: true` for mixed
boundaries that cross midnight. For example, another room could use

```yaml
sunset_offset: "-00:20:00"
windows:
  - mode: night
    start: "23:00"
    end: "06:30"
    weekdays: [sun, mon, tue, wed, thu]
    transition: 10
  - mode: mood
    start: sunset
    end: "23:00"
    weekdays: [fri, sat]
```

An explicit on or brightness request in an empty room starts the vacancy
timer. Occupancy cancels it. A schedule change during the countdown takes
effect on return or expiry without extending the deadline. Home Assistant
timers use whole seconds, so observed elapsed time can be up to a second
shorter than the configured duration.
