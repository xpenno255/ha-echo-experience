"""The conversation agent every listening device can use."""

import asyncio
import logging

from homeassistant.components import conversation
from homeassistant.const import EVENT_CALL_SERVICE, MATCH_ALL
from homeassistant.helpers import intent
from homeassistant.helpers.network import get_url

from .. import brief
from ..core import match_identity
from . import followup, llm, model, rules
from .reply import Replies, display_of
from .rooms import AUTO, HEARD
from .trace import Trace
from .turn import Owner, Superseded, Turn, saw_service

_LOGGER = logging.getLogger(__name__)
NOT_SET_UP = "This device isn't set up in a room."
NO_MODEL = "I can't answer that right now."


class EchoAssistant(conversation.ConversationEntity):
    _attr_has_entity_name = True
    _attr_name = "Echo Assistant"
    _attr_supports_streaming = True
    _attr_supported_features = conversation.ConversationEntityFeature.CONTROL

    def __init__(self, runtime, entry):
        self.runtime = runtime
        self._attr_unique_id = f"{entry.entry_id}_assistant"
        self.owner = Owner(runtime.hass)
        self.brain = llm.Brain(runtime.hass, self.owner, getattr(runtime, "cookbook", None))
        self.replies = runtime.hass.data.setdefault("echo_experience_replies", Replies(runtime.hass))
        self.trace = Trace(runtime.hass)
        self.latest = {}
        self.power_targets = {}

    @property
    def supported_languages(self):
        return MATCH_ALL

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.replies.register()
        self.async_on_remove(self.hass.bus.async_listen(EVENT_CALL_SERVICE, saw_service))

    def turn(self, user_input):
        """The room that heard this, and the device it acts as; None for a device in no room. Never a guess."""
        runtime, device = self.runtime, user_input.device_id
        satellite = getattr(user_input, "satellite_id", None)
        profile = runtime.profile_for_input(device, satellite)
        display = display_of(self.hass, profile) if profile else None
        if profile is None:
            profile = runtime.profile_for_device(device) if device else None
        if profile is None:
            return None
        if not satellite and (own := match_identity(profile, device_id=device)):
            satellite = own["satellite"]
        room = runtime.rooms.get(profile.get("area_id"), {})
        # Timers: the display unless it is down, or the device chosen for the room. Otherwise the one that listened.
        acts, acts_satellite = (display["device_id"], display["satellite"]) if display else (device, satellite)
        chosen = room.get("timers", AUTO)
        if chosen != AUTO and chosen != acts_satellite:
            other = runtime.device_of(chosen)
            owner = runtime.profile_for_device(other) if other else None
            if owner and self._up(chosen):
                profile, acts, acts_satellite = owner, other, chosen
        reply, chosen = None, room.get("reply", AUTO)
        if display and device == display["device_id"]:
            display = None  # the display's own request (a listener's, handed on by the relay, is one too): it is answering
        if chosen == AUTO:
            reply = {"display": True, "satellite": display["satellite"]} if display else None
        elif chosen not in (HEARD, satellite):
            if display and chosen == display["satellite"]:
                reply = {"display": True, "satellite": chosen}
            elif self._up(chosen):
                reply = {"display": False, "satellite": chosen}
        return Turn(profile=profile, heard=device, satellite=satellite, acts=acts, acts_satellite=acts_satellite,
                    raw=user_input.text or "", text=rules.clean(profile, user_input.text), reply=reply)

    def _up(self, entity):
        state = self.hass.states.get(entity)
        return state is not None and state.state not in ("unavailable", "unknown")

    async def _async_handle_message(self, user_input, chat_log):
        turn = self.turn(user_input)
        if turn is None:
            return self._result(user_input, chat_log, NOT_SET_UP, add=True)
        room = turn.profile.get("area_id") or turn.profile["id"]
        if (previous := self.latest.get(room)) and previous.heard == turn.heard:
            previous.cancelled = True  # its device has moved on: whatever it has not sent is not sent now
        self.latest[room] = turn
        target = self.power_targets.pop(room, None)
        turn.hushed = self.replies.stop(room)
        spoken_by, speech = None, ""
        try:
            try:
                speech = await self.owner.send_rules(
                    turn, lambda: rules.decide(self.runtime, turn, user_input, chat_log=chat_log, target=target))
            except Superseded:
                raise asyncio.CancelledError from None
            except Exception:
                _LOGGER.exception("Turn %s: the rules failed", turn.number)
                speech = llm.FAILED
            turn.mark("rules")
            if speech is None:
                turn.route = "model"
                settings = model.settings(self.hass)
                request = rules.as_request(turn, user_input, turn.text)
                speech = NO_MODEL if settings is None else await self.brain.answer(
                    self.entity_id, turn, request, chat_log, settings, stream=turn.reply is None)
                # "OK." is played as the action sound, as it is for what the rules carry out.
                speech = brief.reply(speech)
                turn.mark("model")
            spoken_by = "listener" if speech else "nobody"
            result = self._result(user_input, chat_log, speech, add=True)
            if not speech:
                rules.quiet(self.runtime, turn)
            elif turn.reply and (who := await self._elsewhere(turn, speech)) != "listener":
                spoken_by = who if who == "nobody" else "display" if turn.reply["display"] else "speaker"
                result = self._result(user_input, chat_log, "", add=False)
            if self.latest.get(room) is turn and turn.route != "power_followup":
                try:
                    if next_target := followup.remember(self.runtime, turn, user_input, chat_log, speech):
                        self.power_targets[room] = next_target
                except ValueError:
                    pass  # No unique, exposed device for a follow-up.
                except Exception:
                    _LOGGER.exception("Turn %s: unable to remember the device", turn.number)
            turn.mark("done")
            return result
        except asyncio.CancelledError:
            turn.cancelled = True
            spoken_by = "cancelled"
            raise
        finally:
            if self.latest.get(room) is turn:
                self.latest.pop(room)
            self.hass.async_create_background_task(self._record(turn, spoken_by, len(speech or "")), "Echo Experience trace")

    async def _record(self, turn, spoken_by, characters):
        await self.owner.settled(turn)
        self.trace.write(turn, spoken_by=spoken_by, characters=characters)

    async def _elsewhere(self, turn, speech):
        try:
            stream, base = self._speech(speech), get_url(self.hass, prefer_external=False)
        except Exception as err:  # noqa: BLE001 - the listener can still say it
            _LOGGER.warning("No speech for the display (%s)", err)
            return "listener"
        return await self.replies.elsewhere(turn, speech, stream, base)

    def _speech(self, text):
        """The words in the voice of the pipeline that uses this agent."""
        from homeassistant.components import assist_pipeline, tts

        pipelines = assist_pipeline.async_get_pipelines(self.hass)
        mine = next((p for p in pipelines if p.conversation_engine == self.entity_id), None) or assist_pipeline.async_get_pipeline(self.hass)
        options = {"voice": mine.tts_voice} if mine.tts_voice else {}
        stream = tts.async_create_stream(self.hass, mine.tts_engine, mine.tts_language, {**options, "preferred_format": "mp3"})
        stream.async_set_message(str(text))
        return stream

    def _result(self, user_input, chat_log, speech, *, add):
        """add: put the reply in the chat log, whole, unless it was streamed there already."""
        last = chat_log.content[-1]
        if add and speech and not (last.role == "assistant" and (last.content or "").strip() == speech.strip()):
            chat_log.async_add_assistant_content_without_tools(
                conversation.AssistantContent(agent_id=self.entity_id, content=speech))
        response = intent.IntentResponse(language=user_input.language)
        response.async_set_speech(speech)
        return conversation.ConversationResult(response=response, conversation_id=chat_log.conversation_id)
