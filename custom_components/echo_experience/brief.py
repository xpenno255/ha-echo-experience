"""The short sound in place of "OK." for an action with nothing else to say.

The conversation fork's Brief Mode plays it, when switched on, for a reply marked with its Acknowledgement type. It
marked only actions the model carried out, so once lights, TVs and music were handled in the room without the model
the sound stopped (none of 42 such requests, 18-23 December 2026). Without the fork, or with Brief Mode off, the
reply is spoken as before.
"""

import sys

MODULE = "custom_components.extended_openai_conversation.brief"
DONE = "OK."


def reply(answer):
    """The answer as it is, or marked for the sound when it only says the action was done."""
    if answer != DONE:
        return answer
    # Looked up, never imported: the fork has loaded it already or it is not there to play anything.
    marker = getattr(sys.modules.get(MODULE), "Acknowledgement", None)
    return marker(answer) if isinstance(marker, type) and issubclass(marker, str) else answer
