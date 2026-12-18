# Kitchen voice pilot

Echo Home calls the existing lighting hold hook before preparing the LLM. Lighting holds still take priority. The pilot checks the device and the effective area of the registered satellite for the kitchen `echo_show_8` profile. This includes the kitchen Show after a relay handoff and its registered input when Echo Home is the fallback agent. A mention of the kitchen from another room does not enable the pilot.

An administrator can enable the pilot in Developer Tools under Actions. Set `enabled` to false to disable it. The setting and counters reset on integration reload or Core restart. The service requires the lighting holds configuration and the Echo Home conversation fork with the pre-model hook.

```yaml
action: echo_experience.set_kitchen_nlu
data:
  enabled: true
```

Try "What time is it?", "What is five miles in kilometres?" and "Are the kitchen lights on?". Temperature, house load and solar questions require available Assist-exposed readings in the expected units. "Why is the sky blue?" should reach the usual model. Both routes use the normal conversation log and speech path.

"Turn on the kitchen lights" uses the existing room controller and its permissions. "Set a timer for five minutes" requires a connected timer owner and no existing or ringing timers. "How long is left on the timer?" requires one active timer. Leave edits, named timers, complex requests, other rooms and unsupported questions to the normal agent. The pilot only handles whole requests. If a write fails after dispatch starts, Echo Home reports that it could not confirm the action and does not retry it through the LLM.

Check `kitchen_nlu` in the kitchen `echo_experience/state` response. It reports enabled state, direct, fallback and failed counts, and the last decision with intent and elapsed milliseconds. The time covers local handling only, including action dispatch where applicable. It excludes transcription, model time and speech. No transcript or sensor reading is stored in these counters. The separate shadow observer can still simulate routes but its predictions do not establish which handler answered.
