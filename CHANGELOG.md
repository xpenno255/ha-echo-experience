# Changes

## 0.37.2 - Use appliance guides for cooking questions

- Ask "How do you cook burgers in the air fryer?" and Echo Assistant looks up the appliance in HomeGuide before answering. It uses the manual when it recognises one appliance and reports when the lookup fails.
- Ask for a recipe by name to open it, or ask to list your recipes. "How do I make..." and "Let's cook..." no longer open saved recipes. While a recipe is open, "next step" and ingredient questions still work.
- Restart Core after installing.

## 0.37.1 - Switch the lights or TV you just asked about

- After "Alexa, are the living room lights on?", you can say "Alexa, turn them on." This also works for the Christmas tree lights and for "turn it off" after asking about a TV.
- Echo Assistant uses only the immediately preceding exchange in the same conversation, for up to 30 seconds. It checks that the words still identify the same device and that you can control it.
- Restart Core after installing.

## 0.37.0 - Songs that were not found are looked for once more

- New on the Language model page: "Ask about music not found". Choose an AI task there, and a song, album or artist that is not in the library is asked of it once: "play the Muse song from Twilight" is then found, and so are more misheard names. Left empty, nothing changes.
- It only suggests names. What is played is always in the library with exactly that title and artist, and is said: "Playing Supermassive Black Hole by Muse."
- The AI task gets the words of the request and nothing else. With a cloud service those words leave the house, only for music that was not found.
- Such a request takes a few seconds longer. Requests that are found are as quick as before.
- Restart Core after installing.

## 0.36.5 - Follow-up requests stay quick

- Requests within five minutes of each other on the same device are one conversation, and each was slower than the one before: the model read the whole conversation again every time, up to three seconds. It now gets the latest eight requests with their answers, so the wait stops growing.
- A question about something said more than seven requests ago is no longer understood. Nothing else in what the model is sent has changed.
- Restart Core after installing.

## 0.36.4 - A TV that was off shows what was asked for sooner

- Home Assistant looks for a TV that is off only once in ten seconds or more, so an app or input could wait that long after the TV was ready. A TV switched on by voice is now looked for all the time until it answers (LG and Samsung, for up to 30 seconds).
- An LG is told what to show as soon as it answers. If it misses that, or goes back to its home screen, it is told again. Before, a request missed on the home screen counted as done.
- The SHIELD and the TV are woken at the same time.
- Restart Core after installing.

## 0.36.3 - An album asked for as the artist's

- "Play the album Michael Bublé's Christmas" is now found as well. 0.36.2 only knew the artist's name without the "'s".
- Restart Core after installing.

## 0.36.2 - An album asked for with its artist in front

- "Play the album Michael Bublé Christmas" was often not found, because the language model passed on the artist and the title as one name. That is now taken apart when the artist is in the library and what is left is the exact title. Songs too.
- The model sometimes asked for the artist's latest album although nobody said "latest". The title is then taken from what was said.
- Restart Core after installing.

## 0.36.1 - The step being cooked is at the top

- "Next step" marked the step but did not bring it to the top, and any page that had been scrolled went back to its start at every update. This was so on all scrolling pages, not only recipes.
- "Start cooking" is beside the page buttons, where it is always in view.
- The recipe's Overview and Ingredients fit more on an Echo Show 8: times in one row, slightly closer lines.
- Restart Core after installing, and reload the display.

## 0.36.0 - A recipe has its own pages, and is quiet

- With a screen in the room, a recipe is no longer read out unless you ask. "Open my chilli recipe", "next step", "go to step three", "make it for six" and "show me the ingredients" change the screen, with the short action sound at most.
- "Read this step out", "read the next step", "read the ingredients", "read the notes" and "repeat that" are spoken. So are direct questions, such as "how much cumin?" and "what temperature should the oven be?", without the recipe leaving the screen.
- The recipe has four full-size pages: Overview (picture, preparation, cooking and total time, servings, every oven and hob setting with its step, and the recipes it uses), Ingredients, Method and Notes. "Show me the method" and a touch turn to them.
- Method lists every step, each with its temperature and a timer button for its times. The step being cooked is marked and kept at the top.
- "Scroll down" and "scroll up".
- Recipes is in the main bar at the bottom of the screen.
- In a room without a screen the steps are still spoken, and opening a recipe only says its name.
- Restart Core after installing, and reload the display.

## 0.35.0 - Cooking from a recipe

- "Open my chilli recipe": opens a recipe saved in HomeGuide, in any room. "What recipes do I have?" and "what recipes do we have with chicken?" list them. When two fit, both are named.
- While it is open: "next step", "go back a step", "go to step four", "repeat that", "read the ingredients", "how much cumin?", "do I need any garlic?", "how long does it take?". These are answered from the recipe as it is saved, without the language model.
- "Make it for six", "double it": the ingredients are worked out again. The amounts inside the steps stay as written, and that is said.
- "Set a timer for this step" takes the time from the step, the shorter end of "20 to 25 minutes".
- "What temperature should the oven be?", "what heat should it be on?": the oven or hob setting of the step, or the one that still holds. The screen shows it with the step.
- "Read the notes", "what does note two say?": the notes of the website. They are on the screen under the ingredients, and are used for questions such as "can I freeze it?".
- Amounts are in metric, as HomeGuide gives them.
- A recipe that uses another one: "how do I make the taco seasoning?" or a touch on the ingredient opens it, and "back to the chilli" or closing it returns to the step that was left.
- Other questions about the dish, such as "can I use turkey instead of beef?", go to the language model with the recipe.
- A room with a screen shows the ingredients beside the current step, with buttons for the steps, the servings and the step's timers. It stays on for an hour and a half after it was last used, and other pages return to it. "Close the recipe" ends it. Recipes are also under More.
- Needs a HomeGuide that has the recipe store. With an older one nothing changes, except that asking for a saved recipe says so.
- "Turn it up" with no music playing could be taken for the heating by the language model. It now asks for the thing to be named.
- A device is matched to its ESPHome entry in the way that keeps working from Home Assistant 2027.10.
- Restart Core after installing.

## 0.34.0 - TV apps and inputs, and alarms that repeat

- "Put YouTube on", "switch the TV to HDMI 4", "put iPlayer on the living room TV": opens an app or an input. A TV that is off is turned on first. The TV's own list decides what there is, and what it does not have is said. A SHIELD on the TV is woken with its input.
- "Pause the TV", "resume the film", "turn the TV up", "mute the TV". When the TV plays through speakers, the speakers of its room are turned up, down or off instead.
- An alarm can repeat: "every day", "every weekday", "at weekends", "every Monday and Friday". "Skip tomorrow's alarm" leaves out one day.
- "Snooze", with or without a length, within half an hour of an alarm ringing. Without one it is ten minutes.
- "Move my alarm to 7:30", "make my alarm half an hour later". One day of a repeating alarm can be moved by itself.
- "Set an alarm for 7 AM in the bedroom" from any room, and the same for listing, moving and cancelling.
- "Turn the heating up to 21", "set the bedroom heating to 18 degrees", "turn the heating down": set by rule in every room, and the new setting is said. It holds until the heating's own next change.
- "Boost the hot water for half an hour" and "give me thirty minutes of hot water" always start a boost, and say how long it runs when that is not what was asked.
- "Pause" and "play" alone are about the TV when it is on in the room and no music plays there.
- Two or three requests in one: "turn off the lights and stop the music", "turn off the hall and landing lights".
- "Turn off the lights and tell me a joke": the lights part is done and the rest is answered. It failed, or the rest was left out.
- Asking for more than the alarms can do says so ("every day starting on Monday"); "every day except Sunday" works.
- "Play Christmas songs by Michael Bublé" finds the album "Christmas".
- Two alarms at the same time in different rooms: the second could be left out. Both ring. Alarms that overlap on one Echo ring once.
- "Cancel the alarm" just after one rang is about that one, and no longer removes the next one. "Cancel all alarms for tomorrow" works.
- What is a question, or meant for later ("put Netflix on at 8"), is not done at once when the language model takes it for a request.
- Going back to 0.33.1: a repeating alarm then rings once and is gone.
- When the language model says that it did something and had not, it is told so and gets one more try. If it still did nothing, the Echo says that.
- Restart Core after installing.

## 0.33.2 - Says what is offline, finds albums by name, and the wind in miles per hour

- A light, TV or speaker that cannot be reached is named: "The Christmas tree lights are offline." Before, the answer was "Something went wrong.", and some requests were confirmed although Home Assistant had left the device out. The other devices of the same request are still switched.
- "Play Appetite for Destruction by Guns N' Roses" plays the album. It was taken for a song and not found unless "the album" was said. When no song has that exact name an album that has is played, and the other way round, unless the request says which it is.
- "Play the top songs by Queen" plays the artist's 25 most popular songs, most popular first, in the order Music Assistant ranks them. "Top ten", "most popular", "best" and "biggest hits" work too, as does "Queen's top songs", and "shuffle" mixes them. "Greatest hits" is still an album when there is one. When there is no list that is said, and nothing else is played.
- "Play Appetite for Destruction" plays the album even when the language model adds an artist nobody named, which could be the wrong one. What the library has by that title is looked for first.
- "Is it windy outside?" gives the wind in miles per hour, whatever unit the weather provider uses. The unit was not passed on, so 13 km/h was sometimes read out as 13 mph.
- Restart Core after installing.

## 0.33.1 - Days until a date next year

- "How many days until the 1st of March?" could be answered with the days since the last one, when the date had already gone by this year. The coming date is now given as well, and what is past is called past.
- Restart Core after installing.

## 0.33.0 - The language model on its own page

- **Language model page.** Settings > Devices & services > Echo Experience > Set up language model. It holds the server address, key, model, prompt, web search server, action sound and answer settings for Echo Assistant. The form is filled in from the Extended OpenAI agent and Tools for Assist, and the server and model are checked before it is saved. A change counts from the next request, without a reload.
- Nothing changes until the page is saved: without it Echo Assistant uses the Extended OpenAI agent's settings, as before. Removing the page goes back to that.
- With the page, web search, sums, dates and unit conversion are part of Echo Experience, and so are the correction of misheard music names and the action sound. Echo Assistant then no longer needs the Extended OpenAI agent or Tools for Assist. Other pipelines and automations that use them still do.
- Web search needs a SearXNG server that gives JSON. A search is given four seconds and its results are kept for two hours.
- Conversions also know stone, decilitres, teaspoons, tablespoons, quarts, gallons and speeds, and amounts such as "1 1/2". Spoons, quarts and gallons are British unless the American ones are asked for.
- "What's the weather in Paris?" is looked up on the web. It was answered with the forecast for the home. "Is it windy outside?" is answered from the forecast; about half the time it was searched for.
- Restart Core after installing.

## 0.32.0 - "Reset the lights"

- "Reset the lights", "put the lights back to normal", "restore the kitchen lights" and the like give a room the scene it should have at this moment, after a brightness or a mode was asked for. A lighting hold or "lights off" ends with it. The answer is "Lights back to normal."
- In the Kitchen this is the scheduled mode, also after another one was chosen. In the Bedroom reading mode ends. In the Living Room a TV or film mode stays, so its own scene comes back.
- For the room the request is made in, the lights stay on even when its occupancy sensor sees nobody. Another room that is named follows its sensor: empty, its lights go off.
- With Echo Assistant, an action the language model carried out is confirmed with the action sound again. Since 0.31.0 "OK." was spoken for those; what is handled without the model kept the sound.
- Restart Core after installing.

## 0.31.0 - One voice assistant for every room, and a page for each room

- **Echo Assistant** (`conversation.echo_assistant`) is a new conversation agent that handles a request the same way in every room: the same rules in the same order, then the language model, then the same wording. Nothing uses it until an Assist pipeline does. Echo Relay and the Extended OpenAI agent stay as they were, so going back is choosing the old pipeline again.
- It takes its model, prompt and tools from the Extended OpenAI agent's settings, which must therefore stay installed.
- The outcome that is spoken comes from what Home Assistant did. A command that failed is never answered with "OK.", a command that may have been sent is never sent a second time, and a request that is replaced before anything was sent changes nothing.
- **Rooms.** Settings > Devices & services > Echo Experience > Add room. Each room has its listening devices, music player, volume step and loudest level and, where there is a choice, the devices that answer and that keep the timers. A room without a page works from what is found in its area, as before. A saved room counts from the next request, without a reload. See `docs/rooms.md`.
- New actions `echo_experience.export_rooms` and `echo_experience.import_rooms` save all rooms to a file and put them back.
- "Dim the lights to thirty percent" works. A light level in words was refused in every room.
- Household energy and the outdoor temperature are answered without the model in every room with Echo Assistant, not only in the kitchen.
- Shutting down Home Assistant no longer logs an error about a listener that was already removed.
- Restart Core after installing.

## 0.30.0 - Volume by voice works the same in every room

- "Turn up the volume", "turn it down", "set the volume to 40", "a lot louder" and "mute" are carried out at once in every room with a music speaker. Until now only requests heard by the kitchen's speakers were; elsewhere the model handled them, which took longer and spoke over the music.
- As in the kitchen, nothing is said while music plays. With nothing playing a request that names the volume is confirmed, and "turn it up" goes to the model as before.
- Restart Core after installing.

## 0.29.1 - Speakers duck together

- A room's speakers are all turned down at the same moment when an Echo starts listening. They were done one after another, so in the kitchen the dining room and Move speakers went down about 0.08 s after the first, and a speaker slow to answer held up the rest.
- Restart Core after installing.

## 0.29.0 - Alarms at a time of day

- "Set an alarm for 7 AM", "Wake me up at half past six tomorrow", "Set an alarm for Saturday at 9". The answer says the time and day that were understood: "Alarm set for 7 AM tomorrow." At that time the Echo that was asked rings as it does for a finished timer (the Show for requests made to the kitchen Dots), and "Alexa, stop" silences it.
- "What alarms do I have?", "Cancel my alarm", "Cancel the 7 AM alarm", "Cancel tomorrow's alarm" and "Cancel all my alarms". Each Echo keeps its own alarms.
- Without AM or PM the next time the clock shows it is meant: 6:30 said in the afternoon is this evening. "Wake me up at 6:30" is always the morning, and "tomorrow at 7" is 7 AM.
- Alarms are kept in Home Assistant's storage, so they survive a restart. If the Echo is away at that moment it rings as soon as it is back, for up to an hour. After that a notification in Home Assistant says it did not ring.
- An alarm rings once. "Every weekday" is refused rather than set for one day. There is no snooze yet.
- Plain requests are handled without the language model. It has a new tool, `echo_alarm`, for other wordings. The conversation agent's prompt needs no change.
- Restart Core after installing.

## 0.28.6 - The action sound is back, and a clearer reply when unsure

- Lights, TVs, the Christmas tree, saved radio, music and "skip song" are confirmed with the short Brief Mode sound again instead of "OK.". The sound had only covered actions carried out by the language model, so it stopped as these moved to local handling. It needs the conversation fork 3.0.0 or later with `extended_openai_conversation.set_brief_mode` enabled; otherwise "OK." is spoken as before. Answers that say something, such as "The bedroom lights are already on.", are always spoken.
- A lights or TV request whose wake word was heard as "Alex" and could not be confirmed is answered with "Sorry, I didn't catch that." instead of "The action failed.". Nothing is switched, as before.
- Rooms that answer for themselves now also take a misheard wake word off a question ("Alex, what's the weather?"), as relayed rooms already did, so it no longer needs the language model.
- Restart Core after installing.

## 0.28.5 - "The bedroom lights are already on"

- Asking for a room's lights on when every lamp is already on, or off when all are off, is answered with "The bedroom lights are already on." instead of "OK.". On 22 December "turn off" was heard as "turn on" and nothing visible happened; now the answer says what was heard. The request is still sent, so scenes and overrides behave as before.
- A group counts as on only when each of its lamps is, including Zigbee groups. Lamps that cannot be reached are left out. If it is not certain, the answer stays "OK.".
- This covers this room's and another room's lights by name, handled without the language model. TVs, brightness levels and requests that go to the model are unchanged.
- Restart Core after installing.

## 0.28.4 - A misheard "Alexa, stop" silences a ringing timer

- While a timer alarm sounds, any short phrase with "stop" in it silences it. "Alexa, stop." was once heard as "The next stop.", which went to the language model as a question while the alarm rang on. Phrases that are plainly something else still go on as before: "Don't stop", "Play Don't Stop", questions, and stopping the music or a named device. Nothing changes when no alarm is sounding.
- This applies to requests relayed to an Echo with a screen, such as the kitchen Dots to the Show.
- Restart Core after installing.

## 0.28.3 - Quicker lights, TV and music answers, and other rooms' lights without the model

- "Turn on the lights" no longer waits a fixed time after clearing a room's off override. The living room waited two seconds, the study and studio 0.8. `settle_seconds` now defaults to 0.2, and the example profile sets the living room to 0. **Change needed:** `lighting_overrides` in `/config/echo_experience.json` keeps its own value, so set the living room's `settle_seconds` from 2 to 0 there.
- Turning a TV on is answered straight away instead of after its wake-up automation, which can wait up to 30 seconds for the TV. Music the model starts is acknowledged after 150 ms, as saved radio already is. If either then fails, the Echo that asked says so. Nothing is sent twice.
- Any room can switch another room's lights on or off by name ("Turn off the bedroom lights") without the language model. Levels and rooms without a single known light still go to the model.
- Also handled without the model: this room's own TV ("Turn off the television"), the Christmas tree lights, and "Skip song" or "Next track" while music plays.
- "Play music by X" works when the model names the artist but leaves out what to search for; it was refused before. A model that asks to "skip" gets the next track.
- The administrator's room report gives a fixed reason for a refused music request (`refused`). Arguments a tool does not accept are logged by name, never by value.
- The Echo Home prompt in `agent.json` now puts the text that differs between rooms last, so the model no longer re-reads almost the whole prompt when the asking room changes. Apply it separately to the conversation agent; it needs no restart and works with earlier versions.
- Restart Core after installing.

## 0.28.2 - Timers through a device reload, and faults that no longer spread

- Reloading the ESPHome entry of an Echo's voice device no longer loses its timers. From Home Assistant 2026.12 that reload empties the device's timer list. The timers that were still running or paused are now started again with the time left, usually within a minute, and one that ran out meanwhile is announced on the Echo. Cancelled and finished timers do not return.
- Echo Home keeps its music, timer, light and answer tools while HomeGuide's server is down or still starting. Only the appliance manuals are missing until it is back; previously every request that needed the language model failed.
- A Kiosk that does not respond to its now-playing or screensaver switch no longer makes a completed action, such as starting a timer, report that it failed. The failure is logged instead.
- The Echo's page keeps its scroll position when it updates in the background, and the volume slider is no longer replaced while it is being dragged.
- The forms of `echo_experience.set_nlu` and `echo_experience.set_kitchen_nlu` now show the kitchen local music option. As before, an option left out is turned off, and the forms say so.
- Restart Core after installing, while no timer is running, and refresh the Echo's page. No settings change.

## 0.28.1 - "The room lights" in a room called "... room"

- "Turn on the room lights" heard by a voice device in the living room now switches the living room lights, the same as "turn on the lights". Speech recognition can drop the first word of "living room lights" when someone else keeps talking after the request, which previously ended in "The action failed. Say which room". The same applies to any area whose name ends in "room", to "off", and to "Are the room lights on?".
- In every other room "the room lights" still names no room: nothing is switched and the answer asks for the room.
- Restart Core after installing. No settings change.

## 0.28.0 - Volume levels, amounts, a volume limit and mute

- Say a level to a relay input ("Set the volume to 30", "Volume 50 percent", "Set to 30%", "Half volume") and the room's speakers are all set to that level without the language model. A number is a percentage as the Sonos app shows it, so "volume 5" is 5 percent. "Turn it up by 10" moves 10 points, "a lot louder" or "much quieter" moves three steps, and "turn the music right down" goes to 0.
- Nothing spoken sets the speakers above the profile's new `volume_max`, 0.7 by default. "Full volume" sets 70 percent, "set the volume to 90" sets 70 and says so, and "turn it up" stops at 70. A speaker set higher from the Sonos app keeps its level and can still be turned down. The model's own volume action and its louder and quieter steps follow the same limit, and a level the model sets now applies to all the room's speakers.
- "Mute" pauses the music while it plays and "unmute" plays it again while it is paused. Otherwise the request continues to the conversation agent.
- Requests that name another room, a speaker, the TV or another device still go to the conversation agent. "Set it to 30 percent" and other requests that do not name the volume or the music are handled only while music plays. A number needs the word "volume", "percent" or a direction ("turn the music down to 20"), so "put the radio on 2" stays a station request.
- A level said while the music is lowered for the voice now becomes the level the music returns to. A speaker that reports its lowered level late is still corrected afterwards.
- Restart Core after installing. Set `volume_max` (0.05 to 1, in whole percentages) per profile in `echo_experience.json` to change the limit.

## 0.27.0 - The temperature with no place named includes outdoors

- "What's the temperature?" now gives the room's temperature followed by the outdoor temperature, for example "The kitchen is 20 degrees Celsius, and it's 3 degrees Celsius outside." The outdoor reading must be exposed to Assist or covered by the kitchen readings setting; otherwise, or if it is missing or not in Celsius, the answer gives the room alone. "What's the temperature in here?" still gives only the room. If the room's reading is unavailable, the whole question continues to the conversation agent.
- Restart Core after installing. Existing room and sensor access settings carry over.

## 0.26.0 - Local hot water temperature and two more timer phrasings

- Ask "What's the hot water temperature?" or "How hot is the hot water?" in any room with local NLU enabled. The answer is the cylinder's current temperature from `water_heater.dhw_controller`, which must be exposed to Assist or covered by the kitchen readings setting. Whether the hot water is on, the boost, the target temperature and any missing, non-Celsius or implausible reading continue to the conversation agent.
- "Delete the timer" now cancels the timer like "Cancel the timer", with the same checks. "Okay, set a timer for five minutes" starts a timer; a leading "okay" is accepted only there.
- Restart Core after installing. Existing room and sensor access settings carry over.

## 0.25.0 - Local forecasts for parts of the day, and a wake word heard one letter short

- Ask "What's today's forecast?", "Is it forecast to rain tomorrow?", "Will it rain this afternoon?", "What's the weather tonight?" or "Will it rain on Saturday?" in any room with local NLU enabled. Parts of the day use the hourly forecast for the hours still to come; a weekday uses that day's own forecast. A period that has ended, a day beyond the forecast and any missing value continue to the conversation agent.
- A request heard as "Alex, what's the weather?" on a microphone that sends the wake word along is now answered as "What's the weather?". Only a question, or the word on its own, loses the misheard word. A request to do something keeps it and is handled as before.
- Optional and off by default: the kitchen can start music by a named artist, album or track ("Play some music by X", "Play the album T by X") without the language model. A miss, an unclear match or a slow search continues to the conversation agent before anything is played. Enable it with `kitchen_local_music` on `echo_experience.set_nlu` only after checking a request by ear. See `docs/kitchen-nlu.md`.
- Restart Core after installing. Existing room and sensor access settings carry over.

## 0.24.0 - Faster saved radio requests and speaker startup timings

- Say "Play Private FM" or "Tune in to Private FM radio" using a station saved in Music Assistant. Enabled Echo rooms check for a single exact library match and acknowledge it briefly while playback starts. Unclear requests continue to the conversation agent.
- A failed playback call gets a spoken warning, including when it fails after the acknowledgement. Echo never resubmits an attempted playback command to the model.
- The administrator's room report now separates the playback request, service return, speaker state and volume restoration. It stores no media names, URLs or speaker identifiers.
- Restart Core after installation. Existing room and sensor access settings carry over. Music Assistant debug logging is optional and managed separately.

## 0.23.0 - Local arithmetic and music timings

- Ask Echo Home for addition, subtraction, multiplication, division or a percentage of a number in any room with local NLU enabled. Decimal and negative numbers work too. Longer expressions, unsupported requests and division by zero continue to the conversation agent.
- The administrator's room report now shows individual music tool timings, including library searches, provider searches, catalog and advisor calls, shuffle and playback requests. It records no titles, search text or speaker identifiers.
- Restart Core after installing. Existing all-room NLU and kitchen sensor settings carry over. No changes to music playback settings are required.

## 0.22.0 - Local voice handling and LLM fallback across Echo rooms

- Echo Home can answer directly in all configured Echo rooms. Unsupported or uncertain requests continue to the language model in the same turn. An attempted action is never retried through the model.
- Local lights, room temperature and timer commands use the requesting room. Screenless Dots check the device alarm and timer list before reusing a recent duration. Unassigned devices stay outside local NLU.
- Timing history and counts are separate for each room. Select a profile with `kitchen_nlu_report.py --device PROFILE_ID`.
- Restart Core after installing, then run `echo_experience.set_nlu` with `enabled` set to true. The optional `kitchen_household_readings` flag grants extra sensor access only in the kitchen. Both settings default to off and survive restarts. The original kitchen action remains a temporary override. See `docs/kitchen-nlu.md`.

## 0.21.0 - Kitchen timer controls, household answers and voice timings

- Pause, resume, extend and cancel a single kitchen timer by voice. Starts and extensions accept durations such as "one minute and thirty seconds". Unclear requests continue to Echo Home.
- After dismissing a finished kitchen timer, say "give me another five minutes" or "restart the timer" within two minutes on the same device.
- Ask about temperatures in other rooms using their Assist-exposed thermostats. Today's and tomorrow's local forecasts, highs and precipitation chances use the configured weather provider.
- Ask for kitchen and outdoor temperatures, solar output, house load, grid flow and battery status. The optional `household_readings` setting allows the kitchen pilot to read a fixed set of sensors without changing global Assist exposure.
- Administrators can inspect the latest 256 kitchen decisions and timings, including observed model replies and counts of failed and repeated tool calls. The timing history contains no utterances or sensor values.
- Restart Home Assistant Core after installing and enable the pilot again with `echo_experience.set_kitchen_nlu`. Both settings default to off. See `docs/kitchen-nlu.md` for examples, permissions and reporting.

## 0.20.0 - Kitchen voice pilot with LLM fallback

- Kitchen Echo Home requests can now use a local handler for the time, conversions, exposed readings, kitchen lights and simple timers. Other requests continue to the usual conversation agent. An attempted action is never resubmitted to the model.
- Restart Core after installation. The pilot starts off. An administrator can run `echo_experience.set_kitchen_nlu` with `enabled` set to true to try it, or false to stop it. A Core restart or Echo Experience reload also stops the pilot.
- Uses the existing Echo Home lighting hold hook and requires the configured kitchen Show profile and lighting holds. See `docs/kitchen-nlu.md` for examples and diagnostics.

## 0.19.4 - Accept an extra pair of quotes in lighting commands

- Fix intermittent “The action failed” replies when the model wraps a light action, room ID or brightness percentage in extra double quotes. The usual room, exposure and spoken request checks still apply.
- Restart Home Assistant Core after installation. No changes to room profiles, automations or prompts are needed.

## 0.19.3 - Recognise stop with the Alexa wake word

- Handle “Alexa, stop” and “Alexa, stop the music” when the Dot includes the wake word in its transcript. A ringing alarm still takes priority for a plain stop. Explicit music commands still target the selected room speaker.
- Restart Home Assistant Core after installation. Existing room profiles and prompts need no changes.

## 0.19.2 - Restore the full scene on room entry

- Room Lighting v2 reapplies the occupied scene on fresh entry even when a single bulb makes the group report on. Holds and manual off still take precedence. Quick returns during the vacancy countdown preserve the current brightness.
- Update the Room Lighting v2 blueprint alongside the Marketplace release and restart Core.

## 0.19.1 - Verify kitchen vacancy after a hold

- Recheck the kitchen light group after a hold ends in an empty room. If the group reports on again, ask the controller to reapply its scene once. Skip the retry when the room has changed.

## 0.19.0 - Room lighting holds

- Keep room lights on or off for a duration, until a local time or until cancelled. Check, extend and resume from the Echo or its Controls view. Install the matching room controller guards, lighting_holds profiles and Echo Home fork, then restart Core and refresh the display.

## 0.18.1 - Relay fallback controls

- When the Show is unavailable, a configured relay input in the same Assist room can use Echo Home's light and TV controls. The conversation fork can now give the same Brief Mode acknowledgement on the Dot. Restart Core to load the update.

## 0.18.0 - Room lighting automations

- Rooms can delegate voice lighting to their existing Home Assistant automation. The Bedroom uses its normal scene and restarts the 30-second vacancy delay even when someone asks for lights in an empty room. Reading mode and explicit brightness levels are preserved.
- The Study, Studio and Living Room also delegate group commands to their controllers, preserving 60, 15 and 60 second vacancy delays respectively. The Kitchen retains its existing schedule.
- Update the room blueprint and existing automations before applying the matching profiles and Echo Home prompt. Restart Core for the Python update. An existing 0.18.0 install only needs an Echo Experience reload for profile changes.

## 0.17.1 - Named playlist shuffle

- "Shuffle my Road Trip playlist" loads that playlist in shuffled order. "Shuffle this" keeps the current queue. "Play my Road Trip playlist" loads the saved order.
- Playlist search and playback check Music Assistant for a unique title before changing the queue. Restart Home Assistant Core to load the update. Existing room profiles and the Echo Home prompt need no changes.

## 0.17.0 - Assist names and album selection

- Use live Assist names, entity aliases and area aliases for TV and light commands from rooms in `assist_areas`. Keep configured names and motion overrides. Preview names and commands with the admin-only `echo_experience/resolve` WebSocket command.
- Recover misplaced album titles and resolve the latest studio album by artist using Music Assistant release metadata. Uncertain results leave the queue alone.
- The supplied profiles and Echo Home prompt enable the Study, Living Room, Studio, Bedroom and Kitchen. To expand an existing 0.17.0 installation, update the profiles, reload Echo Experience and apply the matching prompt. First-time upgrades from 0.16.1 also require a Core restart to load the new code.

## 0.16.1 - Conversational power requests

- TV and Christmas light commands now accept "I'd like to", "can we", "let's", "would you mind" and "put the lights on" phrasing. The complete target still has to match one device.
- Restart Core after installing the Python update. Existing 0.16.0 profiles and the Echo Home prompt stay the same.

## 0.16.0 - TV power and Christmas lights

- Ask for the TV in the listening Echo's area or name a configured TV from any Echo. Ambiguous and unmatched requests through `echo_power` stop without selecting a player.
- Xmas lights, Xmas tree lights and both Christmas spellings target the configured local Govee light independently of the room motion override.
- Install the matching profiles and Echo Home prompt. Expose the native TV entities and local light to Assist and check each TV's Home Assistant turn-on action. Restart Core for the Python update.

## 0.15.0 - Voice overrides for motion lighting

- Opt in by area with `lighting_overrides`. Voice off sets the room's motion override even if the lights are already off. On or positive brightness releases it. The sample configuration enables the Study, Living Room, Studio and Bedroom.
- An explicitly named room must match the spoken request, an enabled area and an Assist-exposed light. The calling user needs control of both the light and the helper.
- Restart Core once after installing the integration. Apply the matching Echo Home prompt for named room support. Existing configurations without overrides keep direct light control.

## 0.14.0 - Room assistants and optional shared displays

- Optional `area_routing` discovers hassmic Echo Dot 5 satellites and follows Home Assistant area changes. Add other Assist satellites to `assistants`. Each room can have one shared display, with the Kitchen Show keeping its original paths and Sonos group.
- Configure tablet areas and choose whether a Kiosk screen or the listening assistant speaks and rings. Use Echo Relay with TTS for switchable audio. Shared timer views retain device ownership and offer a destination picker for touch timers.
- Standalone Dots use local Assist speech and timers without dashboard views. Music uses the room's Sonos through Music Assistant or the Dot's matching Sendspin player. Room lights require Assist exposure, a matching area and permission.
- Install the Python changes and matching profile configuration together. Restart Core when idle and refresh dashboard browsers. Update the Echo Home prompt separately to use the configured area for unassigned screens.

## 0.13.4 - The wake word wakes the Echo's screen

- When an input satellite hears the wake word, the Echo's screensaver ends at once (the profile's `kiosk_screensaver` switch is turned off), as the screen of an Echo wakes when it is spoken to. Until now it ended when the request arrived, a few seconds later, and the Echo spent the start of its turn leaving it: on the kitchen Show on 2026-12-07 the first sound came 0.89 seconds after the request with the screen dimmed, and 0.76 seconds with the screensaver ended three seconds before.
- A wake word with nothing after it leaves the screen awake until the screensaver's own timeout.
- `relay.wake_screen: false` in a profile turns it off. Nothing happens for an Echo without `kiosk_screensaver`.
- No migration. Restart Core after updating.

## 0.13.3 - Weather answers start sooner

- The weather tool handed the model the provider's forecast rows whole: a dozen fields an hour (dew point, pressure, humidity, UV, wind bearing, gusts), some 2,700 tokens for a day, all read before the first word of the answer. On the kitchen's model on 2026-12-07 the answer began 0.37 seconds after the tool for the rest of today and 0.80 seconds for tomorrow.
- It now hands over one short line an hour (time, condition, temperature, feels like, chance of rain, rain, wind), or one a day for the week, with the high, the low and whether and when rain is expected worked out. The same questions began 0.14 and 0.21 seconds after the tool, with the same or fuller answers.
- The forecast shown on the Echo is unchanged.
- No migration. Restart Core after updating.

## 0.13.2 - Music comes back when the Echo stops speaking

The music is lowered while a voice device is listening or the Echo is speaking, and not after.

- It used to return one to two seconds after the Echo went quiet: a one-second delay, checked once a second. On 2026-12-06 music that began 30 ms before the end of an answer started, dropped for 1.4 seconds and came back. When a device goes idle from speaking, its turn is over and the music now returns 0.2 seconds later, at that moment rather than at the next tick.
- A relay input that has only listened still holds the music down for the profile's `restore_delay` (one second by default): its request is on its way to the Echo, which takes it up within about a third of a second.
- A request the relay carries out without a word ("turn it up" while music plays, or the wake word and nothing after it) ends the turn too, so the music is back, at its new level, 0.2 seconds after the input goes idle.
- No migration. Restart Core after updating.

## 0.13.1 - A speaker that reports its ducked volume late is no longer left quiet

- Music that started just before the Echo finished answering could leave a speaker at its ducked level. On 2026-12-06 "play ..." started the group 1.8 seconds before the answer ended: two speakers showed the lowered volume at once and came back, the Play:5 pair showed it 3.9 seconds later. By then the restore had run, read the pair's old level as someone else having changed the volume, and let it go at 4 percent.
- A speaker whose state still shows the level from before the duck is now sent that level again when the voice turn ends, and watched for six seconds in case the ducked level still turns up. A volume changed by hand in that time is kept, as before.
- No migration. Restart Core after updating.

## 0.13.0 - Turn it up, turn it down

- "Turn it up", "turn the volume down", "louder", "a bit quieter": one step on the room's speakers. Until now the model had only an exact level to set, so it guessed one ("louder" and "volume up" asked for 100 percent, "too loud" for 20) or said it did not know which speaker was meant.
- The step is per Echo: `volume_step` in the profile, a share of full volume from 0.01 to 0.5, default 0.05 (five points). Each of the room's speakers that is playing moves by it, so the balance between them is kept.
- Asked while the music is held down for the voice turn, the step goes on the level the music returns to, not on the ducked one.
- From a relay input a plain request is carried out at once, without the model, and nothing is spoken while music plays. With nothing playing the Echo says "Volume up." or "Volume down."; at the end of the scale it says so. A request with an amount ("up to 40", "by ten") or about anything else ("turn the heating up") goes to the model as before.
- The music tool has `volume_up` and `volume_down` for every other wording and for requests the Echo hears itself. One call is one step.
## 0.12.16 - Wake word hand-off: one satellite hears "Alexa", another supplies the audio

- An Echo Dot detects "Alexa" better than a reSpeaker does, and a reSpeaker with Home Assistant's wake word verification can hand over the audio from before a run started. When one of an Echo's input satellites starts listening and another one has the `external_wake` action (firmware package [xpenno255/esphome-va-handoff](https://github.com/xpenno255/esphome-va-handoff)), that other satellite is told to start a run with its buffered audio. Its request is the one the Echo acts on.
- The first satellite's own request is the fallback. It is used when the other's run does not start (within 1.5 s of being asked), hears nothing, or has still not delivered 3 s after the first one's request arrived. Exactly one of the two requests reaches the Echo, and a fault on the second satellite leaves things as they were.
- Nothing to configure: it applies when exactly one input satellite has the action and there is at least one other. `relay.handoff: false` in the profile turns it off; `relay.handoff_wake_word` (default "Alexa Handoff") is the phrase reported for the handed-off run, which the wake word verifier must know, and `relay.handoff_late_ms` (default 150) how long before the trigger the wake word ended.
- The satellite that supplies the audio should not listen for the same wake word itself, or Home Assistant treats the two detections as duplicates and drops one.
- No migration. Restart Core after updating.

## 0.12.15 - No timer without a spoken length; a stop just before the alarm

Both from one evening (2026-12-04) on which a timer took three requests and three stops.

- "Alexa, set a five minute timer" was heard as "set a party timer", and the model started a one-hour timer for it. A spoken request to start a timer now has to say how long, in any wording ("five-minute", "half an hour", "90 seconds"). Without a length nothing is started and the Echo says to say how long. Timers started from the card are unaffected.
- "Alexa, stop" said 31 milliseconds before the alarm began did nothing, and the alarm then rang. A plain stop with nothing sounding and no music playing, said in the last 15 seconds of a running timer, now cancels that timer and answers "Timer stopped." With music playing a stop is still for the music.
- The frontend check that failed the 0.12.14 release once (music progress read from the wall clock) allows for a slow runner.
- No migration. Restart Core after updating.

## 0.12.14 - Timers work again on Home Assistant 2026.12

- Home Assistant 2026.12 keeps the timers of an ESPHome voice satellite in a new timer list entity. The Kiosk no longer registers with the old timer manager, so from the update on every timer request on a Kiosk Echo was answered "The action failed" and nothing was started. Timers on a Kiosk are now started, listed, paused, resumed, cancelled and given more time in its timer list. Timers of the browser runtime, and every timer on Home Assistant 2026.11 and earlier, go through the timer manager as before.
- After a Core restart the journal brings timers back into the timer list, tells the Kiosk its old copies are gone over the list's own connection, and waits for the Kiosk to reconnect first: a timer started on the list of a disconnected Kiosk would count down in Home Assistant and never ring.
- Not covered: reloading the ESPHome integration now clears a Kiosk's running timers (a Home Assistant change), and the journal only brings timers back after a restart of Home Assistant.
- No migration. Restart Core after updating.

## 0.12.13 - "Sorry, I didn't catch that" when speech-to-text returns its hint list

- On 2026-11-30 a weather request was transcribed as speech-to-text's own hint list (every station, artist, room and device name: 124 words), and the Echo answered that it did not know what to do with that list. A transcript of 30 or more words with 12 or more commas is now taken for that list: nothing is sent to the model and the Echo says "Sorry, I didn't catch that."
- `agent.json` carries the Echo Home prompt as changed the same day: general questions go to web search, oddly worded weather questions go to the weather tool, and conversions use `echo_convert`, never Tools for Assist's `unit_convert`.
- No migration. Restart Core after updating.

## 0.12.12 - The timer tool takes "action" for "operation"

- Found in the check of 0.12.11: for "Add 30 seconds to the two minute timer" the model called the timer tool with the operation under the name "action", twice, was refused both times and apologised. The tool now takes "action", "command" and "op" as the operation and "duration" as the seconds.
- No migration. Restart Core after updating.

## 0.12.11 - A timer keeps the name of the length it was set for

- Found in the same check: after time is added to a timer, "cancel the two minute timer" no longer found an unnamed timer set for two minutes, because Home Assistant's record of its length grows with the added time. The length a timer was started with is now used.
- The model sometimes names a timer "None"; such a timer is unnamed, as one with no name is.
- No migration. Restart Core after updating.

## 0.12.10 - "Add 30 seconds" when the model sends the amount as the name

- Found in the check after installing 0.12.9: for "Add 30 seconds" the model sometimes sends the timer tool the name "30 seconds" as well as the amount, and the tool answered that no timer has that name. A name that is only the amount being added, and that no timer answers to, is now read as the amount. A timer called just "timer" means whichever timer there is when none is unnamed.
- No migration. Restart Core after updating.

## 0.12.9 - Timers: add any amount, names match however the number is said

Three timer requests failed one after another on 2026-11-29 (20:47 to 20:49).

- "Add 30 seconds" added a minute, because the timer tool could only add a minute. It now adds the amount asked for (a minute when none is given) and reports the amount so the answer says it.
- "Delete thirty-second timer" was refused while a timer named "30 seconds" was running: names had to match letter for letter. A name now matches however its number is written or said ("thirty-second", "30 seconds", "the 30 second timer"), and a name that is a length ("the two minute timer") means the timer set for that long when none has that name.
- "Add 30 seconds on the timer" was transcribed as "At 30 seconds on the timer" and became a new 30 second timer. While the Echo has a timer running, a request that is "at", "and" or "had" followed by an amount of time (and nothing else but which timer) is sent to the model as "Add ...".
- When a name matches no timer or several, the Echo no longer asks which one was meant (nothing can hear the reply): it says which timers there are and that the request can be said again with one of those names.
- No migration. Restart Core after updating.

## 0.12.8 - The music really does come back after a timer stop

- 0.12.6 and 0.12.7 did not fix it. 0.12.7 pressed play on the Music Assistant group the moment the first Sonos speaker reported the outside pause, half a second before Music Assistant's own player had noticed, and Music Assistant ignored a play it thought it did not need: in the live test the music stayed off and the group split. The watch is now on the one player that was carrying the music, and play is sent when that player reports the pause. Tried on the kitchen group: same track, same position, all three speakers playing about 3.5 seconds after the pause, group intact.
- No migration. Restart Core after updating.

## 0.12.7 - The music comes back on the same track

- 0.12.6 undid an outside pause by pressing play on the Sonos speaker, which could not reopen Music Assistant's stream and skipped to the next track. The music is now resumed through the player that was carrying it when the stop was said (the Music Assistant group for music the Echo started). Tried on the kitchen group: the same track comes back at the same position in about a second and the group stays together.
- No migration. Restart Core after updating.

## 0.12.6 - Stopping a timer keeps the music playing

- "Alexa, stop" for a ringing timer silenced the timer and left the music alone, as intended, but a real Amazon Echo in earshot heard the same words as "stop the music" and paused the Sonos group about a second later from Amazon's side (2026-11-28 07:42, 2026-11-29 19:46 and 19:51). Music Assistant then split the idle group after ten seconds, so the music stayed off and the speakers regrouped on restart. After a stop that was for the alarm or for the Echo's own voice, the stop route now watches the Echo's speakers for eight seconds and starts the music again if one of them is paused in that time. A pause or stop asked of Echo Experience in those seconds ("stop the music", a second "stop", the pause button on the screen) is carried out as before. A pause from the Sonos app or a speaker's own button in those eight seconds is undone too.
- Each time this happens the log has a warning naming the speaker that was paused, so it can be seen whether another assistant is still answering.
- No migration. Restart Core after updating.

## 0.12.5 - "Stop the timer" works with models that say stop

- With Gemma 4 12B, "Alexa, stop timer" asked the timer tool for operation "stop", which it does not have. The tool refused, the model tried "dismiss" (which only silences a ringing alarm) and the Echo said "Sorry, I got stuck on that" while the timer kept running. The timer tool now takes "stop", "end", "delete", "remove" and "clear" as cancel, which silences a ringing alarm first and otherwise cancels the running timer. The words are accepted, not advertised to the model.
- No migration. Restart Core after updating.

## 0.12.4 - Saved radio stations play by name

- "Play Smooth Relax" was sent to the music tool as a song, which found nothing and said so, although Smooth Relax is a station saved in the Music Assistant library. When a song, artist or album request finds nothing (and no artist was named), a station saved in the library under exactly that name now plays instead.
- A radio request now plays the saved station when one has that name, with or without a spoken "radio" or "station" ("Smooth Relax radio" is the saved "Smooth Relax"). Before, Music Assistant looked the name up online, which on 2026-11-21 took long enough for the voice turn to time out with "Sorry, I got stuck on that" while the station started anyway. A station not in the library is still left to Music Assistant as before.
- No migration. Restart Core after updating.

## 0.12.3 - "US cup" honoured even when the model drops "US"

- The voice model sends "1 US cup" as a plain cup, which 0.12.2 converted as a metric cup while the answer still said "US cup". The converter now reads the user's own request from the conversation: "US" (in capitals, so the pronoun "us" does not count), "U.S.", "USA" or "American" makes a plain cup, pint or fluid ounce the US measure. The note in every such result names the measure used.
- No migration. Restart Core after updating.

## 0.12.2 - Cups, pints and fluid ounces without a standard

- The Echo cannot hear a reply to a question (answering means waking it again, which starts a new conversation), so it no longer asks which cup or pint was meant. A cup, pint or fluid ounce with no standard is converted as a metric cup (250 mL), UK pint or UK fluid ounce, and the result carries a note naming the measure so the answer says it. US measures are still used when asked for. Before, the converter refused a plain "cup", and the model either gave up or answered with the US figure from its own knowledge.
- "UK cup", "UK/imperial fluid ounces" and "US fluid ounces" are understood too.
- No migration. Restart Core after updating.

## 0.12.1 - No second copy of a restored timer

- A Kiosk keeps its own copy of every timer and only drops it when Home Assistant reports it cancelled or finished. After a restart the restored timer therefore appeared beside the old one, which counted down to an alarm that never came. Before a timer is brought back (or announced as missed) the Echo is now told the old one is gone.
- No migration. Restart Core after updating.

## 0.12.0 - Timers survive a Home Assistant restart

- Home Assistant keeps voice timers in memory only, and the Echo rings when Home Assistant tells it a timer has finished, so a Core restart lost every running timer without a word. The integration now writes each Echo's timers (name, end time, paused or not) to `.storage/echo_experience.timers` whenever they change, and once more as Home Assistant shuts down.
- After a restart, once the Echo's voice device is back (it waits up to ten minutes), each timer is started again with the time it has left; a paused timer comes back paused. The Echo shows it as a timer of the remaining length.
- A timer that ran out while Home Assistant was down is not restarted. The Echo says "Your pasta timer finished 3 minutes ago, while Home Assistant was restarting." (up to an hour late; after that it is only logged).
- A ringing alarm is not carried over, and reloading the integration restores nothing, because the timers are still in Home Assistant then.
- Includes 0.11.4 (more misheard "stop timer" caught, near-miss wake words).
- No migration. Restart Core after updating.

## 0.11.4 - More misheard "stop timer" caught

- Echo Relay: while the Echo has a running or ringing timer, more of the ways speech-to-text spells "stop timer" are sent on as "Stop the timer.". Heard in use: "Stop Tone Up.", "Stop, tie them up.", "Stop, Time Out.", besides the "Stop Tomer." and "Stop, Toma." already caught. The test is now a t or d followed closely by an m or n in the words after "stop". A phrase that names a household device ("stop the downstairs lights", "stop the tumble dryer") or the music is never rewritten, and without a timer nothing is.
- Echo Relay: a first word that is all but the wake word ("Kalexa, stop.", "Alexia, lights on") is taken off like the wake word itself.
- No migration. Restart Core after updating.

## 0.11.3 - Music stays down while the Echo answers a relayed request

- Ducking now also follows the Kiosk's own turn state. With Echo Relay the input satellite goes idle as soon as it has heard the request, and Home Assistant's satellite entity for the Echo stays idle through a relayed turn, so the music came back to full volume about a second and a half after the request, while the Echo was still working out and speaking the answer. It now stays ducked until the answer has ended (plus `restore_delay`).
- Nothing changes for Echos without the native Kiosk runtime.
- To duck the Echo's own media player as well, add it to `ducking.players` and set `native_players` explicitly, since `native_players` defaults to that list.
- No migration. Restart Core after updating.

## 0.11.2 - No reply to nothing

- A plain stop with nothing sounding, nothing being spoken and nothing playing now does and says nothing. Before, it sent a stop to the idle speaker and the Echo said "Stopped.", which after a stop that arrived just too late for the Echo's answer sounded like a reply to nothing. A phrase that names the music ("stop the music") is still carried out and confirmed.
- Echo Relay takes every leading wake word off the transcript, not only the first. "Alexa, Alexa." (said twice because the first went unheard over the Echo's voice) reached the model as "Alexa." and got an answer; it now ends quietly, and "Alexa, Alexa, stop" is a stop.
- No migration. Restart Core after updating.

## 0.11.1 - The wake word quietens the Echo

- When an input satellite hears its wake word while the Echo is working out or speaking an answer, the answer is ended at once, as on an Echo itself. Before, the Echo talked on, the input satellite heard it along with the request and kept listening until it finished: "Alexa, stop" over a forecast arrived as "Alexa, stop. Expect rain to continue throughout the afternoon and evening." and the model read the weather again.
- A stop that follows such a wake word was for the answer and leaves the music alone, however long speech-to-text took.
- A sounding alarm is not silenced by the wake word alone; the request decides.
- This runs for every input satellite, whether or not `relay.wake_cue` is on.
- No migration. Restart Core after updating.

## 0.11.0 - Stop does the obvious thing, a lost request is said out loud, and the wake word can come along

- Echo Relay, stop: any short phrase that is only "stop" ("Stop, stop!", "So, stop.", "stop it please", "stop talking") is now handled directly and no longer reaches the model, which had answered "Stop, Stop!" during an alarm with "I've paused the music". The order is: a sounding alarm is silenced first; otherwise an answer the Echo is working out or speaking is ended; otherwise the music stops. A stop that lands within two seconds of the Echo finishing its answer was said while it spoke and leaves the music alone.
- While an alarm sounds, every "stop ..." phrase silences it, including "stop the timer", "stop the pasta timer" and misheard forms. Phrases that name the music ("stop the music", "stop the radio", "stop playing") still stop the music.
- A running timer is only cancelled by "stop timer" or "stop <name> timer", which go to the conversation agent as before. A plain stop never cancels one.
- Echo Relay, hand-off: the relay now waits for the Echo to acknowledge the request (it does so in milliseconds). With no acknowledgement in four seconds the input satellite says "Sorry, I couldn't reach the <Echo name>. Please try again." instead of staying silent. The request is not offered twice, because it may have arrived.
- A request made while the Echo is still speaking was dropped without a word (the Kiosk refuses a second turn). The relay now interrupts the turn on screen and offers the request again, as a new wake word would.
- The relay pipeline needs a text-to-speech engine for the input satellite to say the message.
- Echo Relay takes a wake word off the front of the transcript before anything else looks at it: "Alexa, set a 2 minute timer." reaches the Echo as "Set a 2 minute timer.", "Alexa, stop" is a stop, and "Alexa" alone ends quietly. This is for an echo-dot-assist input with **Wake word in the request** turned on (its settings page, Voice), which sends the audio from the wake word on instead of guessing where the word ends. That guess left the word's tail in or cut the first word: "Set a 2 minute timer" arrived as "Let's set a 2 minute timer." or "It's at a 2 minute time.". New relay setting `wake_words` (default `["alexa"]`); change it if the input satellite uses another word.
- No migration. Restart Core after updating.

## 0.10.7 - Screen hold release runs in the event loop

- 0.10.6 scheduled the release of the music screen hold with a plain function, which Home Assistant runs in a worker thread. It then failed ("calls hass.async_create_task from a thread other than the event loop") and the hold was only released by the one-minute recheck. It is now a callback job.
- Restart Core after updating.

## 0.10.6 - The screen stays bright while music plays

- While music plays on an Echo's speaker, the integration turns on Kiosk Hold mode (`kiosk_hold`), as it already does for a running timer, so the screensaver does not dim the music view. It covers the selected speaker and music started from another app on its native speakers. The hold is released 20 seconds after the music stops or is paused; a track change does not flicker it. A hold someone else set is still left alone.
- New profile setting `hold_while_music` (default true). Set it to false to let the screen dim during music as before.
- The card no longer treats that hold as a pinned guide: with music playing, an idle guide still returns to the music view after five minutes unless it was pinned with Keep open or a timer is running.
- Reload the Kiosk page after updating so it loads the new card. Restart Core after updating.

## 0.10.5 - Idle views come home

- The card returns every view except home on its own once idle: answers, weather, controls, an empty music view and a timers view with nothing running or ringing after two minutes, a guide after five unless it is pinned with Keep open. It goes to music while music plays, otherwise home. Before, guides and timers stayed until someone tapped, which a dimming screensaver no longer hides.
- Reload the Kiosk page after updating so it loads the new card. Restart Core after updating.

## 0.10.4 - "Stop the timer" works again

- Echo tools treat an argument sent as `null` as omitted. The agent marks optional tool arguments nullable, and the model had started sending `echo_timer` `name: null`; voluptuous rejected it, so "Stop the timer." never cancelled or silenced anything.
- Echo Relay: "stop" followed by a word that sounds like "timer" (a t-m consonant start: Toma, Tomer, tima, time) also counts as a misheard "stop timer" while the Echo has a timer.
- No migration. Restart Core after updating.

## 0.10.3 - Misheard "stop timer" and clearer timer errors

- Echo Relay: while the Echo has a running or ringing timer, a short "stop ..." phrase that sounds like "stop timer" ("Stop time, Matt.", "Stop Tomer.") is sent to the Echo as "Stop the timer." instead of the misheard words. Music phrases and other stop phrases are never rewritten, and without a timer the words go on unchanged.
- `echo_timer`: a timer name that matches nothing now says which timers this Echo has (name, time left, paused) and what to do next. With exactly one timer the model is told the name was probably misheard and to retry without a name or ask; with several, to ask which one. Before, it only said "No timer is running or ringing on this Echo named matt", and the local model once spent 16 seconds working out what to do.
- No migration. Restart Core after updating.

## 0.10.2 - Stop outcome on the Echo, for real

- The stop phrases are answered by Home Assistant's sentence trigger before any agent runs, so 0.10.1's relay-side change never applied. The stop route now gives the outcome to the Echo (`assist_satellite.announce`) and answers the input satellite with explicit empty speech; the input satellite still speaks it when the Echo is unavailable.

## 0.10.1 - Echo speaks the stop outcome

- A stop said to an input satellite (Voice PE) is now answered on the Echo ("Timer stopped.", "Stopped.") through `assist_satellite.announce`; the input satellite stays silent. If the Echo is unavailable, the input satellite still says it.

## 0.10.0 - Echo Relay: use a Voice PE for listening, the Echo for everything else

- New conversation agent "Echo Relay". Pipeline for a listen-only satellite (for example a Home Assistant Voice PE) with the usual STT and this agent: the turn is sent to the Echo through the Kiosk's `vs_show` service (`speak: true`, pipeline slot 1), so the Echo runs it as itself (tools, timers, answer display, speech, ducking). The relay answers with empty speech, so the Voice PE says nothing and does not re-listen.
- New profile field `input_satellites` (assist_satellite entity ids, unique across profiles) and optional `relay` settings: `pipeline` (Kiosk Assistant slot, default 1), `duration` (default 15), `wake_cue` (default true), `fallback_agent` (default `conversation.home_assistant`). Input satellites also duck music and take part in the stop route; no migration needed.
- Stop phrases said to an input satellite are answered by the stop route directly (sentence triggers only run for the default agent), so ringing Echo timers and music still stop.
- If the Echo's native satellite is unavailable, the turn goes to `fallback_agent` and the input satellite answers itself (logged once).
- Wake cue: when an input satellite starts listening, the Echo plays a chime and shows a short "Listening" toast.
- Known limit: an Echo answer ending in a question can still start follow-up listening on the Echo (Home Assistant decides this from the answer text).

## 0.9.0 - redesigned card, restart recovery, timers stay on screen

Merges the redesign line (built in parallel with 0.8.0 and never released) with the 0.8.0 native runtime. Everything in 0.8.0 still applies. Where they overlapped: the options flow offers dashboard management, the per-Echo music background and the per-Echo runtime pin together; Echo tools return `llm.ToolResult` and keep `echo_convert`'s `amount` alias; the timer screen hold follows both browser and native timer events. Reload the Kiosk browser after updating so it loads the new card. Tests: 195 Python tests and 149 frontend assertions.

### Timers stay on screen

- While an Echo has a running timer or a ringing alarm, the integration turns on its Kiosk Hold mode (`kiosk_hold`), so the timers view stays at full brightness instead of dimming to the screensaver. The hold is released once no timer runs and no alarm rings; paused timers do not hold the screen. A hold someone else set (a pinned guide) is left alone, and taken back if released while a timer still runs. Ownership is stored in `.storage/echo_experience.screen_hold` so a hold left on across a restart is released. A failure to set this up raises a repair issue and does not affect anything else.
- Tests: 151 Python tests (hold on start, release on cancel and dismissal, ringing alarms, paused and other-room timers, someone else's hold, restart clean-up, unavailable switch, failed switch call).

### Recover after restarts, Home Assistant 2026.10 tool results

- Fix the "Unknown command" error that stayed on the Echo after Home Assistant restarted until a button was pressed. While Home Assistant starts, the Kiosk browser reconnects before Echo Experience has registered its commands. The card now retries with backoff (1 s, doubling, up to 30 s), subscribes again after every reconnect, so live updates come back, and clears the connection error once data arrives. Errors from actions are left alone.
- The Echo tools (`echo_timer`, `echo_weather`, `echo_convert`, `echo_music`, `echo_show`, `echo_guide`) now name their integration and return `llm.ToolResult` (with `error` set on failures) on Home Assistant 2026.10+, which removes the deprecation warnings that would become failures in 2027.10/2027.11. Older cores still get the plain result. HomeGuide answers are passed through either way.
- Tests run against Home Assistant 2026.10.1 (hassil 3.12.1, intents 2026.10.6): 143 Python tests and 148 frontend assertions, including restart recovery and tool tagging.

### Answer, conversion and timer layouts

- Answers: the question sits muted above a large, left-aligned answer. Short answers get open space; long ones scroll inside a bounded panel above the navigation. A very long question is capped and scrolls on its own, so the answer always keeps room. Plain text only, line breaks kept, everything escaped; the empty state is unchanged.
- Conversions: the original amount and unit are secondary, the converted value and unit primary. Long values or unit names step the type down and wrap instead of overflowing. Same payload and en-GB number formatting.
- Timers: each card spells out its state with an icon and a word (Running, Paused, Finished), not colour alone. One timer gets a large countdown and larger controls (hour-long h:mm:ss countdowns step down to fit); two sit side by side, three or four in a balanced grid, more in a scrolling grid. Cards keep the server's order. Finished alarms are shown first with "Say stop or tap the alert"; there is no card-side dismiss button, so Voice Satellite keeps owning the alert and its dismissal. Pause/Resume, +1 min, Cancel, the name/minutes form and its validation are unchanged; the empty state keeps the form below it.
- Home: the clock is inset by the shell padding (the same edge as the other views and the approved mockup) and sized by both width and the card's height, resting just above the navigation. The weather button and timer strip use the same inset.
- Home timer chips are larger and easier to read across the room: the countdown grows from 19px to about 35px at 1024x640 (up to 38px), the name to about 24px, both scaled by width and the card's height. The strip stops before the weather button, long names end in an ellipsis, paused timers show an outlined "Paused" tag with a dimmed time, and extra rows scroll inside a strip capped above the clock. Tapping a chip still opens Timers. The timer strip on other views is unchanged.
- The card recomputes its height on window resize or rotation without re-rendering, so the navigation no longer stays below a stale height and a focused form keeps its text.
- Production-card fixture: `?view=answer&answer=short|long|long-question|conversion|zero|negative|large|long-unit|empty`, `?view=timers&timers=empty|single|paused|hours|multi|many|ringing|ringing-multi`, `links=1` for a preview list, `freeze=1` for a fixed clock and countdowns. Fixture timer actions change only local sample timers.
- Local Home comparison: `mockups/redesign/home-compare.html` flicks between the installed 0.8.0 card (`mockups/redesign/baseline/echo-experience-0.8.0.js`, a byte-for-byte copy of the file on Home Assistant) and the proposed 0.8.1 card, plain or with timers, at the same size and frozen time. Each runs in its own iframe. Preview only; nothing in it is deployed.
- Tests: frontend assertions for answer escaping and layouts, conversion zero/negative/large values, empty/single/multiple/paused/finished timers, unchanged action payloads, form preservation, ambient no-change, resize handling, and larger Home-only timer chips that still open Timers.

### Redesigned card and per-Echo music backgrounds

- Integration options (Configure) now pick an Echo and its music background: **Artwork wash** (default), **Colour atmosphere** or **Full-bleed**. Choices are stored in the entry options under `music_styles`, keyed by profile id, so `echo_experience.json` needs no edits. Saving keeps *Manage the Echo Home dashboard*, other Echoes' choices and any other stored options, then reloads through the existing options-update path. Missing or invalid stored values, and Echoes removed from the profiles, fall back to Artwork wash.
- Each runtime profile carries `music_style`, sent to the card in the existing state snapshot (`profile.music_style`); no new websocket command.
- Every style keeps the same foreground: cover left, details and controls right. Only the background changes. Colour atmosphere falls back to the theme palette when the artwork cannot be sampled.
- Radio shows the station artwork the player supplies in `entity_picture` (Sonos provides a branded Absolute Radio picture). There is no separate logo lookup; players without artwork show the usual fallback.
- Card redesign: Home, Music, Weather, HomeGuide and Controls follow the approved mockups with live data. Reload the Kiosk browser after updating so it loads the new versioned card.
## 0.8.0 - Kiosk Satellite native runtime

- Echo Experience now works when the Echo runs Kiosk Satellite's native Voice Satellite (an ESPHome Assist satellite) as well as the Voice Satellite browser integration, from the same build. Each profile gains a second voice identity, derived from the ESPHome device that owns its `kiosk_*` entities (or set explicitly as `native`), and Echo tools, the stop route, ducking, timer ownership and dashboard access accept either identity. This fixes "function echo_weather does not exist" in native mode.
- Runtime selection: profile `runtime` `auto` (default), `dashboard` or `native`, plus a per-profile pin in the integration options (`runtime_<profile>`, stored in `.storage`) that overrides the file and auto-detection. `auto` uses native while its satellite is connected and holds the timer handler; voice-started timers stay on the satellite that heard them. `echo_experience/state` reports the mode, the active identity and both identities; timer entries carry their `runtime`.
- Native timers start through Home Assistant's timer manager on the Kiosk device, follow `esphome.kiosk_satellite_timer` (including `dismissed`) and are silenced through `vs_list_timers` + `vs_cancel` with confirmation from the Kiosk. The Kiosk silences every ringing timer at once; replies name the others (`also_silenced`). `vs_cancel` is never sent when nothing rings.
- Native answers come from the conversation chat log, tied to the asking Echo when its tools are built, and use the same answer/tool-view logic as `voice_satellite_chat`. Browser-origin and foreign conversations are ignored.
- `echo_convert` accepts `amount` as an alias of `value` (same float coercion; `value` wins if both are sent) and its description names its arguments. Models copying `basic_utilities.unit_convert` sent `amount` in about 1 run in 5, the call failed validation and the reply was empty.
- Echo tools now name their integration (`integration = echo_experience`), which Home Assistant 2026.10 reports as missing (enforced from 2027.10). No behaviour change.
- Every native path fails soft (logged once) and the browser path is unchanged; the 0.7.0 test suite passes unmodified. Switch with the Kiosk's own `vsMigrate` (`groups: []`) and back with `vsRollback`; see the README section and `scripts/live_native_check.py` (phases A/B, `--runbook`).
- Tests: 177 Python (43 new: the `echo_convert` alias, identities and derivation, dual-identity gating, timer start/list/cancel/dismiss in both runtimes, Kiosk timer events, chat-log correlation with foreign and concurrent conversations, override precedence, auto-detection with the native satellite unavailable, fail-soft setup) and 56 frontend assertions.

## 0.7.0 - music from other apps, artist phrases and shuffle

- Music started outside the Echo (Sonos app, Spotify Connect, AirPlay) now opens the music view with its artwork and title (#6). Profiles gain `native_players`, defaulting to `ducking.players`. When the selected Music Assistant player is idle, the first playing (then paused) native player counts as this Echo's playback; its group coordinator is used when it reports the same state. Music Assistant wins when both play. Other rooms still never open the view, and guide/timer/weather views and the ambient screensaver keep precedence.
- Pause, resume, next, previous, stop and shuffle (card buttons, `echo_music` and the voice stop route) target that same entity, so they reach a Sonos group started from the app instead of an idle queue. Play and volume still use the selected speaker; naming a speaker still overrides.
- `echo_music` gains `action: shuffle` and a `shuffle` flag on play (#1). Every play sets shuffle explicitly before queuing: artists shuffle by default, and songs and albums play in order, so an earlier shuffle never scrambles an album. The flag overrides this ("shuffle the album …"); radio and podcasts are left alone. Results carry the queue's actual `shuffle` attribute; the prompt tells the model to report only that. The tool description maps "play songs by", "play some", "play music by" and "shuffle <artist>" to artist requests.
- Tests: 134 Python and 55 frontend assertions (native detection and precedence, coordinator trust, control targeting, stop route, shuffle defaults/overrides/radio/unsupported speakers).

## 0.6.1 - dismiss native Kiosk timer alerts

- Fix a false "timer stopped" while the alarm kept sounding. Voice Satellite 2026.9.10 with Kiosk Satellite 2026.9.62+ hands finished-timer alerts to the native Android layer and no longer renders a `.vs-timer-alert` element, so the card saw "no alert", the server recorded the alarm as already silenced and the reply claimed success.
- The card now asks Voice Satellite's own browser session (`window.__vsSession.timer`): its `alertActive` flag decides whether anything is ringing and its `dismissAlert()` performs the dismissal (done chime, native alert cleared, blur and stop model reset). The Escape/double-tap DOM gesture remains only as a fallback for builds without the session global.
- When neither a session nor a DOM alert is available the card reports the state as unknown; the server answers "couldn't confirm" instead of "already silenced", and unsolicited silence reports require the session flag. Nothing is ever cleared on the absence of evidence.
- Tests: 124 Python and 47 frontend assertions (native session dismiss, still-ringing session, quiet session, unknown state, no silence report without evidence).

## 0.6.0 - single HACS-installable integration

- Everything the SMB deployment did now happens inside the integration: the card is served from `/echo_experience/echo-experience.js?v=<version>` and its Lovelace resource is created or updated (the old `/local` resource is removed; YAML-mode resources get a repair issue); the `echo-home` dashboard is filled from the profiles; the fast voice stop route is registered in code. `deploy.py`, `stop_automation.py`, `dashboard.json` and the `smbprotocol` requirement are gone; `tooling.py` keeps the audit path for the verification scripts.
- Dashboard safety: the integration never creates a dashboard (Home Assistant keeps that collection private to its UI; a repair issue explains how to add an empty `echo-home`). It writes only when the current config equals the last generated one, or the exact 0.5.1 generator output, so a 0.5.1 dashboard is adopted and any hand edit is preserved with a repair issue. Every overwrite is preceded by a backup (`.storage/echo_experience.dashboard_backups`, last five). Option *Manage the Echo Home dashboard* turns management off.
- Voice stop route (`stop_route.py`, closes the code side of #3): same phrase list as the automation; owned devices (Echo or ducking companion) dismiss a ringing alarm first on bare “stop” and otherwise stop the Echo's selected speaker; unknown devices keep the real-area, native-Sonos-only rule and honest reply. Explicit music phrases never touch timers. A device claimed by two profiles blocks registration with a repair issue. The route is registered only while automation `1757961047860` is absent or disabled, re-checks that on every request, and a repair issue guides the handover. Behaviour change: music stop targets the selected speaker rather than always the configured default.
- Generic timer phrases stay out of the sentence route; `echo_timer` handles “stop the timer” with the Echo's context.
- `echo_experience.reload` (admin only) re-reads `echo_experience.json` and rebuilds the dashboard and route; options changes reload automatically. A failure setting up the card, dashboard or route raises a repair issue instead of only logging. Ringing-timer guidance moved into the LLM API prompt so agents get it without a subentry edit.
- HACS metadata (`hacs.json`, manifest documentation/issue tracker, brand icons) and `translations/en.json` for the config flow, options and all repair issues. HACS needs the repository to be public; manual archive install is the alternative.
- Migration and rollback steps are in the README. Live post-transcription stop latency must be re-measured before #3 is closed.
- Tests: 123 Python (28 new for the route, dashboard, resource handling and setup wiring, plus a hassil-driven phrase test that CI runs via the pinned matcher requirements) and 38 frontend assertions.

## 0.5.1 - bind timer dismissal to the Echo's own browser

- Only the browser hosting the profile's Voice Satellite session acts on a dismissal request or reports a silenced alarm. The card requires Voice Satellite's global `#voice-satellite-ui` element in its document and that browser's satellite (`window.__vsExternalSettings.get().satellite`, else localStorage `vs-satellite-entity`, else `satellite_entity` in `vs-panel-config`, the same precedence Voice Satellite uses) to equal the profile's satellite. A phone or laptop showing the same dashboard now stays silent instead of reporting a non-existent alert as gone.
- Acknowledgments are bound to a profile and to the timer ids in the request. A report for another Echo's request or an unknown token is ignored and changes nothing; a confirmed dismissal or device-side silence clears only the listed alarms, so a timer that finishes after the request keeps ringing. The card sends `timers` with every report.
- `dismissed` is no longer an `echo_timer` operation: the card's reports go through `Experience.display_report`, and tool arguments are validated against the tool schema before execution, so the model cannot clear ringing state or pass malformed values.
- `echo_experience.dismiss_timer` checks that a calling user may control the target Echo's satellite and raises `Unauthorized` otherwise; automation and system contexts (no user) are allowed.
- Companion satellites listed in a profile's `ducking.additional_satellites` resolve to their Echo through the entity registry, so a Home Assistant Voice device's device id reaches the right ringing list.
- The stop automation drops its generic timer phrases ("stop the timer", "stop the alarm", "dismiss the timer", ...) and the service's `cancel_running` option: a sentence route cannot tell silencing an alarm from cancelling a countdown, and the LLM's `echo_timer` tool already handles both with the profile's context. Bare "stop" still silences a ringing alarm first, then stops music. Regenerate with `python stop_automation.py` or `deploy.py`.
- Gesture replay withholds the second tap when the first already cleared the alert. Voice Satellite mini-card layouts render their alert inside a shadow root and are not supported.
- Tests: 95 Python tests and 38 frontend assertions.

## 0.5.0 - dismiss a ringing timer by voice

- Fix "stop timer" failing while a finished timer is sounding (#5). Home Assistant removes a timer from its manager before Voice Satellite fires the finished event, so the cancel path found nothing. The integration now records finished timers per Echo as ringing until the alarm is dismissed.
- Dismiss through Voice Satellite's own mechanism. It exposes no service or WebSocket command for a ringing alert, so the Echo's dashboard card replays its native Escape/double-tap dismissal in the device's browser and reports back. Voice replies only claim success after that confirmation; otherwise they say the alarm could not be confirmed stopped.
- `echo_timer` gains a `dismiss` operation, `cancel` silences a ringing alarm first, `status` lists ringing alarms, and a new `echo_experience.dismiss_timer` service (device-scoped, optional name and `cancel_running`) serves the fast sentence route.
- The voice stop automation now runs bare "stop", "stop the timer", "stop the alarm", "dismiss the timer" and related phrases through that service on the originating Echo before any music stop. Explicit "stop music/Sonos" phrases never touch timers. "Stop the timer" with nothing ringing cancels the single running timer or asks which one. Run `python stop_automation.py` (or a normal `deploy.py`) to install the updated route.
- Timers view shows finished alarms as "Finished" cards and opens on completion unless a guide is pinned. Alarms silenced on the device by tap or stop word clear the server's ringing state.
- Add expiry-to-dismissal regressions: 10 Python tests (ringing tracking, display round-trip, unconfirmed and already-silenced outcomes, per-Echo scoping, service fallback, expiry) and 10 frontend assertions for the gesture replay and honest reporting. Physical Echo voice test still to be recorded after deployment.

## 0.4.1 - favourite-artist regression suite

- Add 386 artist, album and track matching cases across the user's 20 favourite artists, with independently sourced canonical metadata and synthetic release variants.
- Reject unrelated advisor-selected titles and name corrections even when the advisor reports high confidence. Require independent spelling/phonetic evidence and retain performer constraints.
- Recover short phonetic artist names such as Reeve/Reef when the catalog has a unique close match; support evidence from spoken letters and numeric title components.
- Rank spoken numeric titles before selecting a shortlist, fixing the live-library miss for Stone Sour's 30/30-150; test against more than 12 competing tracks.
- Record a fresh 386/386 real-advisor benchmark and replay those actual responses in offline CI. Preserve the 379/386 baseline and document the distinction from live-library and microphone testing.

## 0.4.0 — catalog and music-agent fallback

- Fix the first-attempt Mammoth II failure: duplicate album fields no longer filter album results as if they were tracks.
- Prefer standard studio releases over duplicate editions, while preserving requested albums/versions and distinct artists.
- Match spelling mistakes and phonetic names against the artist's actual MA albums/tracks; use a dedicated tool-free Gemma agent for bounded shortlist selection or name correction verified by another search.
- Reuse the model behind the earlier enhanced View Assist music agent without changing that agent or re-enabling its automation.
- Add catalog caching, model/time limits and regressions for invalid suggestions, explicit artist/version preservation and multi-Echo routing.


## 2026-09-18 — scoped voice stop automation

- Fix an older sentence automation that intercepted “Stop”, targeted 14 unrelated/unassigned media players and delayed its response by 30.5 seconds.
- Generate exact default Music Assistant player routes for each Echo and configured companion voice device. For other devices, require a real area and restrict targets to the native Sonos integration.
- Allow independent simultaneous stop requests across Echos; respond honestly when no speaker is identifiable.
- Keep the automation in the repository and refresh its routes during normal deployment. This configuration-only fix requires no Core restart.


## 0.3.3 — correct song requests misclassified as artists

- The 18 September physical Echo trace heard the song correctly but called `echo_music` with `media_type: artist`, query `Sweet Child of Mine` and artist `Guns N' Roses`.
- Clarify the agent prompt and tool description: media_type describes the title being requested, not the performer filter.
- Recover contradictory artist requests by resolving both songs and albums, proceeding only when there is a unique match. Preserve clarification when both categories match.
- Ignore redundant artist filters on genuine artist requests. Add four regression tests, including the exact failed play arguments and correct Sonos target/media type.


## 0.3.2 — music title resolution

- Resolve tracks, artists and albums before queuing the exact Music Assistant URI.
- Tolerate punctuation, accents, known spoken aliases (Guns and Roses, Sweet Child of Mine) and trailing album numbers in digits, words or Roman numerals.
- Match requested artist, album and version; ask for clarification when multiple matching items remain. Never fall back to an unchecked first result.
- Add read-only music search for diagnostics and voice queries. Radio, playlist and podcast playback keep their existing Music Assistant path.
- Validate 45 Python tests and 11 frontend assertions, plus live library resolution of five previously problematic phrases.


## 0.3.1 — 2026-09-17

- Remove the manual converter and redundant close button from the answer view; enlarge question, answer and conversion text for the 8-inch screen.
- Fix voice distance conversions using singular unit names such as `mile`, `metre` and `kilometre`; accept both US and UK spellings and normalise whitespace/underscores.
- Explain unsupported units clearly instead of reporting an unrelated cup/pint hint alone.
- Review Tools for Assist 1.9.0–1.10.2 and refresh stale HACS metadata so its available update appears.

## 0.3.0 — 2026-09-17

- Sonos music output for Kitchen Echo; local Echo audio retained for speech and alarms.
- Shared-speaker voice ducking in the integration with per-speaker restoration, idle grace, timeout, manual-volume preservation and restart recovery.
- Quiet gradient home and dim ambient view, larger weather/date text aligned above the first clock digit, forecast shortcut and focused artwork view.
- Device-scoped timers, weather, conversions and HomeGuide views.
- Initial private source repository, reproducible test workflow and credential-free deployment templates.
