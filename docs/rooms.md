# Rooms and Echo Assistant

## Use Echo Assistant

1. Settings > Voice assistants > Add assistant. Conversation agent **Echo Assistant**, with the speech-to-text and text-to-speech your rooms use. Leave "Prefer handling commands locally" off.
2. On each listening device choose that assistant. To go back, choose the previous one.

Without a language model page Echo Assistant reads its model, address, prompt and tools from the Extended OpenAI agent, which must then stay installed.

**A room with a voice-capable screen.** Leave its listening devices on **Echo Relay** and choose the new assistant on the screen. The relay hands the request to the screen, which runs it with Echo Assistant and shows and speaks the answer. Set the profile's `relay.fallback_agent` to `conversation.echo_assistant` so that the listening device uses it too when the screen is off.

The listening devices can also use Echo Assistant directly. The screen then plays the reply through the Kiosk's `announce` action: it downloads the whole reply first, and shows it as a plain card.

## Language model page

Settings > Devices & services > Echo Experience > Set up language model. There is one, for all rooms.

| Setting | Meaning |
|---|---|
| Server address, key, model | An OpenAI-compatible server. Saving checks that it answers and knows the model |
| Prompt | A Home Assistant template, as in the Extended OpenAI agent |
| Web search address, search results | A SearXNG server with JSON output. Empty means no web search |
| Sound for a finished action | Off, quiet, normal or loud. Played instead of "OK." |
| Temperature, longest answer, extra request settings | Sent with each request; the extra settings are JSON |

The form starts with the settings of the Extended OpenAI agent and Tools for Assist when they are installed. It is a copy: after that, change the prompt here. Removing the page goes back to the Extended OpenAI agent.

With the page Echo Assistant has its own `search_web`, `calculate` and `calendar_day_info` tools, converts units with `echo_convert`, and asks the same model to correct misheard music names. A profile's `music_resolver_agent` is then not used by the music search.

## Room pages

Settings > Devices & services > Echo Experience > Add room.

| Setting | Meaning |
|---|---|
| Listening devices | The satellites that belong to the room, whatever area Home Assistant has for them |
| Music player | A Music Assistant player or group |
| Volume step, loudest level | For volume by voice |
| Answers, timers | Shown when the room has more than one device that could |

A room without a page works from what is found in its area. Setting one up with nothing changed changes nothing. Lights, TVs and screens are found by area and only shown.

`echo_experience.export_rooms` writes all rooms to `echo_experience_rooms.json` in the configuration folder. `echo_experience.import_rooms` checks everything first and changes nothing if one room is wrong.
