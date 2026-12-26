"""The short sound in place of "OK." for an action with nothing else to say.

Home Assistant plays a sound of its own choosing only when a request changed something in the room it came from, and
an agent cannot ask for one. So the step that speaks a reply is wrapped: a reply marked here is played as the sound,
at the level set on the language model's page, or while there is no page at the one the conversation fork's Brief Mode
is set to. Everything else is spoken as before.
"""

from functools import wraps
import inspect
import logging
from pathlib import Path

_LOGGER = logging.getLogger(__name__)
FORK_LEVEL = "extended_openai_conversation.brief_mode"
LEVELS = ("quiet", "normal", "loud")
DONE = "OK."


class Acknowledgement(str):
    """The words are what is shown, and said when there is no sound."""


def reply(answer):
    """The answer as it is, or marked for the sound when it only says the action was done."""
    return Acknowledgement(answer) if answer == DONE else answer


def level(hass):
    from .voice import model  # here, as that package uses this one

    mine = model.page(hass)
    wanted = hass.data.get(FORK_LEVEL) if mine is None else mine.get("action_sound")
    return wanted if wanted in LEVELS else None


def install():
    """Once for as long as Home Assistant runs. If its inner workings have changed, "OK." is spoken."""
    try:
        from homeassistant.components.assist_pipeline.default_pipeline import _DefaultPipelineProcessor as processor

        original = processor.text_to_speech
        if getattr(original, "_echo_sound", False):
            return
        if list(inspect.signature(original).parameters) != ["self", "tts_input", "override_media_path"]:
            raise ValueError("another way of speaking")

        @wraps(original)
        async def speak(self, tts_input, override_media_path=None):
            if isinstance(tts_input, Acknowledgement):
                if override_media_path is None and not self._streamed_response_text and (loud := level(self.host.hass)):
                    override_media_path = Path(__file__).parent / "voice" / "sounds" / f"brief_{loud}.mp3"
                tts_input = str(tts_input)
            await original(self, tts_input, override_media_path)

        speak._echo_sound = True
        processor.text_to_speech = speak
    except Exception as err:  # noqa: BLE001 - never worth failing to start for
        _LOGGER.warning('The action sound is not available, "OK." is said instead (%s)', err)


class Silent(str):
    """An empty answer that still counts as one: the request is done and nothing is to be said.

    The fork's hook takes any true value as the answer and hands everything else to the model, which would carry out
    the same request a second time.
    """

    def __bool__(self):
        return True
