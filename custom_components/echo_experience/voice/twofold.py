"""Two requests in one: "turn off the lights and stop the music", "turn off the hall and landing lights".

Only when each part is, by itself, a request that the rules carry out. Anything else goes to the model whole, as before.
"""
import re

from ..core import ASKS, NOT_NOW
from ..kitchen_nlu import recognize
from ..relay import volume_command, volume_request
from ..stop_route import normalise, stop_kind

BETWEEN = re.compile(r',? and then |,? then |,? and |, ')
SWITCH = re.compile(r'((?:(?:can|could|would) you )?(?:please )?(?:turn|switch|put)) (on|off) (.+)')
AROUND = re.compile(r'((?:(?:can|could|would) you )?(?:please )?(?:turn|switch|put)) (.+)')
END = re.compile(r'(.+?)( (?:lights|heating))?( (?:on|off)| (?:up |down )?to .+)?')
STOP_MUSIC = re.compile(r'(?:please )?stop (?:playing )?(?:the |this |that |my )?(?:music|sonos|song|radio)(?: playing)?(?: in here)?(?: please)?')
REST = "I couldn't do the rest. Ask for it by itself."
MOST = 3


def pairs(text):
    """Every way to read the text as two requests, plainest first. What only one half says is given to the other."""
    said = ' '.join(text.replace('\u2019', "'").split()).rstrip(' .!?')
    for gap in BETWEEN.finditer(said):
        left, right = said[:gap.start()], said[gap.end():]
        yield left, right
        first, last = left.casefold(), right.casefold()
        tail = END.fullmatch(last)
        kind, how = tail[2] or '', tail[3] or ''
        if m := SWITCH.fullmatch(first):  # "turn off the lights | and the TV", "turn off the hall | and landing lights"
            yield left, f'{m[1]} {m[2]} {right}'
            if kind:
                yield left + kind, f'{m[1]} {m[2]} {right}'
        elif how and (m := AROUND.fullmatch(first) or re.fullmatch(r'(set) (.+)', first)):
            yield left + how, f'{m[1]} {right}'  # "turn the lights | and the TV off"
            if kind:
                yield left + kind + how, f'{m[1]} {right}'  # "set the study | and bedroom heating to 20"


def split(text, can, most=MOST):
    """The parts, each of which can be carried out, or None."""
    for left, right in pairs(text):
        if not can(left):
            continue
        if can(right):
            return [left, right]
        if most > 2 and (more := split(right, can, most - 1)):
            return [left, *more]
    return None


# These may say a time of their own.
_OWN_TIME = re.compile(r"(?:alexa,? )?(?:(?:can|could|would) you )?(?:please )?(?:what|how|who|where|will|is|(?:set|start|add|cancel|pause|stop|skip|move)\b.*\b(?:timer|alarm)|wake me)\b.*")
# The rest of the request may be a question, but not one that the switching is a part of: "should I close the curtains and
# turn off the TV?", "what happens if I say, turn off the TV".
_ABOUT = re.compile(r"(?:alexa,? )?(?:(?:can|could|would|will) you )?(?:please )?(?:should|shall|what (?:happens|if)|suppose|imagine|remind|can i|may i|do i|did)\b")
_FILLER = re.compile(r"(?:(?:please|thanks|thank|you|okay|ok|alexa|hey|now|so|and|cheers|then|right|well|(?:will|would|could|can) you|is that (?:ok|okay|all right|alright)|when you(?: a| )?re ready|when you can|if you can|if you don t mind|if you would|for me)\b ?)+")
_BEGINS = re.compile(r"(?:(?:can|could|would) you )?(?:please )?(?:set|start|turn|switch|put|play|stop|pause|resume|skip|cancel|add|open|close|lock|tell|what|what's|whats|how|"
                     r"who|when|where|is|are|will|wake|move|make|boost|mute|show|give|read|find|search|remind|run|dim|snooze|convert)\b")


def parts(text):
    """The text at every place where one request could end and another begin, without parts that say nothing."""
    said = ' '.join(text.replace('\u2019', "'").split()).rstrip(' .!?')
    return [p for p in BETWEEN.split(said) if normalise(p) and not _FILLER.fullmatch(normalise(p))]


def power_parts(text):
    """The parts of a longer request that switch a light or the TV now, for the tool that switches one."""
    found, all_parts = [], parts(text)
    low = [p.casefold() for p in all_parts]
    if len(all_parts) < 2 or any(_ABOUT.match(p) or NOT_NOW.search(p) and not _OWN_TIME.fullmatch(p) for p in low):
        return []
    if any(ASKS.match(p) for p in low) and re.search(r', (?!and |then )', text):
        return []
    for part in all_parts:
        try:
            proposal = recognize(part)
        except ValueError:
            continue
        if proposal and proposal[0] in ('light.power', 'light.other', 'tv.power', 'tree.power'):
            found.append(part)
    return found


def more(text, done):
    """Whether a longer request has more parts than were done."""
    found = parts(text)
    if any(_ABOUT.match(p.casefold()) for p in found):
        return False
    requests = [p for p in (p.casefold().removeprefix('alexa').lstrip(' ,') for p in found) if _BEGINS.match(p)]
    if power_parts(text):
        return len(found) > done
    # What comes after "play" can be the rest of a title: "Wake Up and Make Love with Me".
    return len(requests) > done and len(requests) == len(found) and not any(p.startswith('play ') for p in requests[:-1])


def able(runtime, profile, pilot, origin):
    """Whether a part is a request for the rules, and the devices it names are there. Nothing is sent."""
    def can(part):
        if not normalise(part):
            return False
        if stop_kind(part) == 'music':
            return bool(STOP_MUSIC.fullmatch(normalise(part)))  # not "in the bedroom" or "in ten minutes"
        step, level = volume_request(part), volume_command(part)
        if step or level:
            return bool(runtime.music_playing(profile) or (step and step[1]) or (level and level[2]))
        try:
            proposal = recognize(part, pilot.room, music=pilot.local_music)
        except ValueError:  # Half a request, such as "set a timer for ten minutes and stop the"
            return False
        # A sum is left whole: "two hundred and forty plus six" is one number and six.
        if not proposal or proposal[0] in ('alarm.refused', 'tv.hold', 'arithmetic'):
            return False
        return pilot.reachable(profile, origin, *proposal, part)
    return can
