"""Echo Relay: a listen-only satellite (wake word + speech-to-text) hands its turn to an Echo.

The Echo runs the turn natively through the Kiosk's vs_show service, so tools, timers, display and speech all
belong to the Echo. The relay agent answers the input satellite with empty speech: the pipeline skips TTS and the
satellite returns to idle without speaking or re-listening. When the Echo is down the turn is delegated to a
configured agent and answered on the input satellite instead. A turn the Echo does not take (no answer in time, or
still refused after the turn on its screen was interrupted) is said so on the input satellite.
"""
import asyncio
import difflib
import logging
import re
import time

from homeassistant.core import callback
from homeassistant.helpers.event import async_track_state_change_event

from . import native
from .core import identity, input_satellites, match_identity, route_profile
from .stop_route import COMMANDS, MAX_STOP_WORDS, STOP_LEAD, normalise, stop_kind
from .core import NUMBER_ONES, NUMBER_TENS, TIMER_UNITS

_LOGGER = logging.getLogger(__name__)
STOP_PHRASES = {c.casefold() for c in COMMANDS}
CUE_TITLE = 'Listening'
CUE_DURATION = 4
# Misheard "stop timer" ("Stop time, Matt.", "Stop Tomer.") is sent on as this phrase while the Echo has a timer.
TIMER_STOP = 'Stop the timer.'
TIMER_STOP_FORMS = ('stop timer', 'stop the timer')
TIMER_STOP_SIMILARITY = 0.75
# While an alarm sounds, a short phrase with "stop" anywhere in it is for the alarm: speech-to-text can turn the wake
# word into ordinary words ("The next stop." for "Alexa, stop." on 2026-12-22, and the alarm rang on). The stop route
# gets this phrase instead, which only ever silences an alarm: with none sounding after all, the words go on unchanged.
ALARM_STOP = 'Stop the alarm.'
# ... unless it says not to stop, or is plainly another request ("Play Don't Stop", "Set a timer for the bus stop").
NOT_ALARM_STOP = re.compile(r"\b(?:don'?t|do not|not|never|non|can'?t|won'?t)\b|"
                            r"^(?:(?:play|put|set|add|start|remind)\b|(?:does|do|will|can|could)\b(?! (?:you|stop)\b))", re.I)
MUSIC_WORDS = re.compile(r'\b(music|sonos|song|radio|playing)\b')
# "Stop the downstairs lights" starts like a misheard timer too; a phrase naming one of these is left to the model.
DEVICE_WORDS = re.compile(r'\b(lights?|lamps?|heating|fan|tv|telly|television|dryer|washer|dishwasher|machine|doors?|blinds?|radiators?|oven|hob|kettle|plug|switch|alarm)\b')
# A first word this close to a one-word wake word is the wake word misheard (Kalexa, Alexia), not part of the request.
WAKE_WORD_SIMILARITY = 0.9
# One letter short of that ("Alex, what's the weather?" for Alexa: 67 stored requests by December 2026, 51 of them
# questions) is taken off only when speech-to-text set it apart with a comma or a full stop, as it does for a name
# called out, and only in front of a question or nothing at all. A request to do something keeps the word, so the
# power and lighting checks still refuse it: a garbled start has come with a wrong room before (2026-12-19).
WAKE_WORD_NEAR = 0.88
QUESTION = re.compile(r"(?:what(?:'s|s)?|when|who|where|which|why|is|are|will it|tell me|"
                      r"how (?:much|many|long|warm|cold|hot|full|charged|is|are))\b", re.I)
# The Echo acknowledges vs_show in milliseconds; no answer in this time means the turn did not reach it.
HANDOFF_TIMEOUT = 4
# After interrupting the turn on the Echo's screen it needs a moment before it takes another.
INTERRUPT_RETRIES = 3
INTERRUPT_PAUSE = 0.4
REPLY_UNREACHABLE = "Sorry, I couldn't reach the {name}. Please try again."
# Unsure of the audio, speech-to-text can hand back its own hint list (stations, artists, rooms, device names)
# as the transcript: 124 words and 62 commas on 2026-11-30, where the longest real request so far is 12 words
# with one comma. Anything this long and this full of commas is that list, not something a person said.
HINT_LIST_WORDS = 30
HINT_LIST_COMMAS = 12
REPLY_NOT_HEARD = "Sorry, I didn't catch that."
# A stop within this long of its wake word ending the Echo's answer was for that answer.
HUSH_WINDOW = 30


def strip_wake_word(text, words):
    """The request without the wake word an input satellite sent with it: "Alexa, set a timer." -> "Set a timer."

    An Echo Dot can start its audio at the wake word instead of guessing where the word ends, which otherwise
    leaves the word's tail in ("Let's set a timer") or cuts the first word of the request.
    """
    text = text or ''
    if not words:
        return text
    exact = re.compile(r'^\W*(?:(?:' + '|'.join(re.escape(w.strip()) for w in words) + r')\b\W*)+', re.I)
    single = [w.strip().casefold() for w in words if len(w.split()) == 1]
    rest = text
    while True:
        # Said twice because the first went unheard over the Echo's voice ("Alexa, Alexa."): every leading one goes.
        shorter = exact.sub('', rest, count=1)
        if shorter == rest:
            # The word itself misheard ("Kalexa, stop."): a first word that is all but the wake word goes too.
            first = re.match(r'^\W*(\w+)(\W*)', rest)
            if first and single:
                close = max(difflib.SequenceMatcher(None, first.group(1).casefold(), w).ratio() for w in single)
                after = rest[first.end():]
                asked = bool(re.match(r'[,.!?]', first.group(2))) and (not normalise(after) or bool(QUESTION.match(after) or exact.match(after)))
                if close >= WAKE_WORD_SIMILARITY or (close >= WAKE_WORD_NEAR and asked):
                    shorter = after
        if shorter == rest:
            break
        rest = shorter
    return text if rest == text else rest[:1].upper() + rest[1:]


# What the lights and TV tools act on, said as a request to switch or set them.
POWER_REQUEST = re.compile(
    r"(?:(?:can|could|will|would) you )?(?:please )?(?:"
    r"(?:turn|switch|power|put|set|dim|brighten)\b(?!.*\b(?:timer|alarm|reminder)s?\b).*\b(?:lights?|tv|telly|television)\b"
    r"|(?:\w+ ){0,4}(?:lights?|tv|telly|television) (?:on|off)(?: please)?$)")


def unsure_power(text):
    """True for a lights or TV request still led by a wake word one letter short ("Alex, turn on bedroom lights").

    The speech service listens again to these and mends the wake word when every other word is heard the same. One
    that still arrives like this was heard two ways, or could not be checked, so its room or its "on" may be wrong
    (2026-12-19) and it is better asked for again.
    """
    first = re.match(r'^\W*(\w+)\W*', text or '')
    if not first or strip_wake_word(text, ['alexa']) != text:
        return False
    near = difflib.SequenceMatcher(None, first.group(1).casefold(), 'alexa').ratio()
    return near >= WAKE_WORD_NEAR and first.group(1).casefold() != 'alexa' and bool(POWER_REQUEST.match(normalise(text[first.end():])))


# "Add 30 seconds on the timer" comes back from speech-to-text as "At 30 seconds on the timer." (2026-11-29), which
# the model took for a new 30 second timer. A first word that is "add" misheard, then an amount of time and nothing
# else but which timer, is sent on as "Add ..." while this Echo has a timer running.
ADD_MISHEARD = ('at', 'and', 'had', 'ad', 'adds', 'added', 'ed', 'ads')
_NUMBER = r'(?:\d+|a|an|another|' + '|'.join([*NUMBER_TENS, *NUMBER_ONES]) + r')(?: (?:' + '|'.join(list(NUMBER_ONES)[1:10]) + r'))?'
ADD_PHRASE = re.compile(r'^(?:' + '|'.join(ADD_MISHEARD) + r') ' + _NUMBER + r'(?: more)? (?:' + '|'.join(TIMER_UNITS) + r')(?: more)?(?: (?:on|to|onto|for) .*)?$')


def heard_as_add(text):
    """The phrase with "Add" put back when its first word is "add" misheard, else None."""
    if not ADD_PHRASE.match(normalise(text)):
        return None
    return re.sub(r'^(\W*)\w+', r'\1Add', text, count=1)


# "Turn it up", "volume down", "a bit louder": one step on the room's speakers, done here so the music changes at
# once and nothing is spoken over it. Only a phrase made of these words alone; one that says how much ("to 40",
# "by ten", "right down", "all the way up") or names anything else ("turn the heating up") goes to the model.
VOLUME_UP = {'up', 'louder', 'increase', 'raise'}
VOLUME_DOWN = {'down', 'quieter', 'lower', 'decrease', 'reduce', 'softer'}
VOLUME_SOUND = {'volume', 'music', 'sound', 'radio', 'sonos', 'song', 'songs'}
VOLUME_CLEAR = {'louder', 'quieter', 'softer'}
VOLUME_FILLER = {'turn', 'make', 'put', 'the', 'a', 'bit', 'little', 'slightly', 'please', 'can', 'could', 'you', 'just', 'it',
                 'this', 'that', 'in', 'here', 'thanks', 'thank', 'again', 'ok', 'okay'}
VOLUME_WORDS = VOLUME_UP | VOLUME_DOWN | VOLUME_SOUND | VOLUME_FILLER
MAX_VOLUME_WORDS = 8
REPLY_VOLUME = {1: 'Volume up.', -1: 'Volume down.'}
REPLY_VOLUME_LIMIT = {1: 'The volume is already at its highest.', -1: 'The volume is already at its lowest.'}
REPLY_VOLUME_FAILED = "Sorry, I couldn't change the volume."


def volume_request(text):
    """(direction, clear) for a plain louder or quieter request, else None. direction is 1 or -1.

    clear: the phrase names the sound ("turn the volume up", "music down", "louder"). "Turn it up" and "turn
    down" do not, and are about the music only while some is playing.
    """
    words = normalise(text).split()
    while len(words) > 1 and words[0] in STOP_LEAD:
        words = words[1:]
    said = set(words)
    if not words or len(words) > MAX_VOLUME_WORDS or not said <= VOLUME_WORDS:
        return None
    up, down = bool(said & VOLUME_UP), bool(said & VOLUME_DOWN)
    if up == down:
        return None
    clear = bool(said & (VOLUME_SOUND | VOLUME_CLEAR))
    if not clear and not said & {'turn', 'it'}:
        return None
    return (1 if up else -1), clear


# "Set the volume to 30", "volume 50 percent", "turn it up by 10", "a lot louder", "full volume", "mute": done here like
# the steps above (the owner's choices, 20 December 2026). A number is out of 100 as the Sonos app shows it, so
# "volume 5" is five percent; "a lot" is three steps; "right down" is 0; nothing spoken goes above the profile's
# volume_max (70); "mute" pauses the music and "unmute" plays it again. A phrase that names anything else (a room,
# a speaker, the TV, the heating) does not match and goes to the model unchanged.
VOLUME_TAIL = {'please', 'thanks', 'thank', 'you', 'now'}
VOLUME_LOT = {'lot', 'lots', 'much', 'loads'}
_SOUND = r'(?:the )?(?:music |radio |sonos |sound )?volume|(?:the )?(?:music|radio|sonos|sound)'
_THING = rf'(?P<thing>{_SOUND}|it|this|that)'
_ASK = r'(?:(?:can|could) you )?'
_N = r'(?P<n>\d{1,3})(?P<pct> percent| per cent)?'
VOLUME_FORMS = [
    ('set', re.compile(rf'{_ASK}(?:(?:set|turn|put|change|make|bring) )?{_THING}(?: (?P<dir>up|down))? (?:to|at) {_N}')),
    ('set', re.compile(rf'{_ASK}(?:set|turn|put|change) (?:up |down )?(?:to|at) {_N}')),
    ('set', re.compile(rf'(?P<thing>volume)(?: (?:to|at))? {_N}')),
    ('set', re.compile(rf'{_N} (?P<thing>volume)')),
    ('half', re.compile(rf'{_ASK}(?:(?:set|turn|put) )?{_THING} (?:to |at )?half(?: way)?|(?P<thing2>half volume)')),
    ('max', re.compile(rf'{_ASK}(?:(?:set|turn|put) )?{_THING} (?:to |on |at )?(?:full|max|maximum)|(?P<thing2>(?:full|max|maximum) volume)')),
    ('max', re.compile(rf'{_ASK}turn {_THING} (?:all the way|right) up|{_ASK}turn (?:all the way|right) up (?P<thing2>{_SOUND})')),
    ('min', re.compile(rf'{_ASK}(?:(?:set|turn|put) )?{_THING} (?:to |on |at )?(?:min|minimum)|(?P<thing2>(?:min|minimum) volume)')),
    ('min', re.compile(rf'{_ASK}turn {_THING} (?:all the way|right) down|{_ASK}turn (?:all the way|right) down (?P<thing2>{_SOUND})')),
    ('by', re.compile(rf'{_ASK}(?:(?:turn|put|move) )?{_THING} (?P<dir>up|down) (?:by )?{_N}')),
    ('by', re.compile(rf'{_ASK}(?:turn|put|move) (?P<dir>up|down) (?P<thing>{_SOUND}) (?:by )?{_N}')),
    ('max', re.compile(r'(?:full|max|maximum)|(?:turn )?(?:all the way|right) up')),
    ('min', re.compile(r'(?:min|minimum)|(?:turn )?(?:all the way|right) down')),
    ('mute', re.compile(rf'(?P<un>un ?)?mute(?: (?P<thing>{_SOUND}|it|this|that|everything))?')),
]
REPLY_VOLUME_SET = 'Volume {n}.'
REPLY_VOLUME_CAPPED = "Volume {n} is the highest I'll set."
REPLY_VOLUME_RANGE = 'The volume goes from 0 to 100.'


def _numbers_as_digits(words):
    """"Twenty five" -> "25", "a hundred" -> "100": speech-to-text writes a number either way."""
    out = []
    i = 0
    while i < len(words):
        w = words[i]
        if w == 'hundred' or (w in ('a', 'one') and i + 1 < len(words) and words[i + 1] == 'hundred'):
            i += 1 if w == 'hundred' else 2
            out.append('100')
            continue
        if w in NUMBER_TENS:
            value = NUMBER_TENS[w]
            if i + 1 < len(words) and words[i + 1] in NUMBER_ONES and 0 < NUMBER_ONES[words[i + 1]] < 10:
                value += NUMBER_ONES[words[i + 1]]
                i += 1
            out.append(str(value))
        elif w in NUMBER_ONES:
            out.append(str(NUMBER_ONES[w]))
        else:
            out.append(w)
        i += 1
    return out


def volume_command(text):
    """(kind, value, clear) for a volume request beyond a plain step, else None.

    kind is set (value 0-100), max, by (signed points), steps (signed count), mute, unmute or range (a number above
    100). clear: the phrase names the sound; "set it to 30 percent" and "turn it right down" do not, and count
    only while music is playing.
    """
    words = normalise(re.sub(r'%', ' percent', text or '')).split()
    while len(words) > 1 and words[0] in STOP_LEAD:
        words = words[1:]
    while len(words) > 1 and words[-1] in VOLUME_TAIL:
        words = words[:-1]
    if not words or len(words) > MAX_VOLUME_WORDS + 2:
        return None
    if set(words) & VOLUME_LOT:
        rest = [w for w in words if w not in VOLUME_LOT and w != 'a']
        step = volume_request(' '.join(rest)) if rest else None
        return ('steps', 3 * step[0], step[1]) if step else None
    phrase = ' '.join(_numbers_as_digits(words))
    for kind, form in VOLUME_FORMS:
        m = form.fullmatch(phrase)
        if not m:
            continue
        found = m.groupdict()
        thing = found.get('thing') or found.get('thing2') or ''
        clear = thing not in ('', 'it', 'this', 'that')
        if kind == 'set' and not found.get('pct') and 'volume' not in thing and not found.get('dir'):
            # "Set it to 30" could be anything, and "turn the radio to 4" or "put the radio on 2" is a station.
            # A level needs the word volume, a percentage or a direction ("turn the music down to 20").
            return None
        if kind == 'mute':
            return ('unmute' if found.get('un') else 'mute', None, True)
        if kind in ('set', 'by'):
            n = int(found['n'])
            if n > 100:
                return ('range', None, clear)
            if kind == 'by' and n == 0:
                return None
            return ('set', n, clear) if kind == 'set' else ('by', n if found['dir'] == 'up' else -n, clear)
        return {'half': ('set', 50, clear), 'max': ('max', None, clear), 'min': ('set', 0, clear)}[kind]
    return None


def looks_like_hint_list(text):
    """True for a transcript that is speech-to-text's hint list rather than a request."""
    return (text or '').count(',') >= HINT_LIST_COMMAS and len(normalise(text).split()) >= HINT_LIST_WORDS


def sounds_like_timer(words):
    """The words after "stop (the)" as speech-to-text spells a misheard "timer".

    Heard so far: Toma, Tomer, tima, time (Matt), Time Out, Tone Up, tie them up, drying up. What they share is a
    t or d, a vowel, then an m or n: the first of the first four consonants is t or d and one of the next three is
    a nasal. "the", "that", "this" and the like (th-) are not it.
    """
    start = ''.join(words[:2])
    consonants = re.sub(r'[aeiouy]', '', start)
    return bool(consonants) and consonants[0] in 'td' and not start.startswith('th') and bool(re.search(r'[mn]', consonants[1:4]))


def sounds_like_timer_stop(text):
    """A short "stop ..." phrase close to "stop (the) timer". Music phrases, bare/known stop phrases and phrases
    that name a household device never match."""
    words = normalise(text).split()
    while len(words) > 1 and words[0] in STOP_LEAD:
        words = words[1:]
    phrase = ' '.join(words)
    if len(words) < 2 or len(words) > 4 or words[0] != 'stop' or phrase in STOP_PHRASES or MUSIC_WORDS.search(phrase) or DEVICE_WORDS.search(phrase):
        return False
    rest = words[2:] if words[1] == 'the' else words[1:]
    if rest and sounds_like_timer(rest):
        return True
    return max(difflib.SequenceMatcher(None, phrase, form).ratio() for form in TIMER_STOP_FORMS) >= TIMER_STOP_SIMILARITY


def alarm_stop(text):
    """A short phrase with "stop" in it that is not a clear request for something else. Only means the alarm while
    one is sounding; see ALARM_STOP."""
    words = normalise(text).split()
    while len(words) > 1 and words[0] in STOP_LEAD:
        words = words[1:]
    said = ' '.join((text or '').replace('\u2019', "'").split())
    phrase = ' '.join(words)
    return 'stop' in words and len(words) <= MAX_STOP_WORDS and not (
        NOT_ALARM_STOP.search(said) or NOT_ALARM_STOP.search(phrase) or QUESTION.match(said) or QUESTION.match(phrase)
        or MUSIC_WORDS.search(phrase) or DEVICE_WORDS.search(phrase.replace('alarm', '')))


def vs_service(hass, p, suffix):
    """esphome service name for the profile's native Echo when it is up, else None."""
    ident = identity(p, 'native')
    node = native.node_name(hass, ident)
    if not ident or not node or not native.satellite_up(hass, ident):
        return None
    name = f'{node}_{suffix}'
    return name if hass.services.has_service('esphome', name) else None


class Relay:
    def __init__(self, hass, runtime):
        self.hass, self.runtime = hass, runtime

    @staticmethod
    def reply(user_input, speech=''):
        from homeassistant.components.conversation import ConversationResult
        from homeassistant.helpers import intent
        response = intent.IntentResponse(language=user_input.language)
        response.async_set_speech(speech)
        return ConversationResult(response=response, conversation_id=user_input.conversation_id, continue_conversation=False)

    async def process(self, user_input):
        satellite = getattr(user_input, 'satellite_id', None)
        p = self.runtime.profile_for_input(user_input.device_id, satellite)
        if p is None and user_input.device_id:
            # Keep the same Relay pipeline when a room changes its voice output or loses its screen.
            direct = route_profile(self.runtime.profiles, device_id=user_input.device_id)
            ident = match_identity(direct, device_id=user_input.device_id) if direct else None
            if ident and ident['runtime'] == 'satellite' and (not satellite or ident['satellite'] == satellite):
                text = strip_wake_word(user_input.text, direct['relay']['wake_words'])
                if not normalise(text):
                    return self.reply(user_input)
                if looks_like_hint_list(text):
                    return self.reply(user_input, REPLY_NOT_HEARD)
                route = self.runtime.stop_route
                if route and (stop_kind(text) in ('plain', 'music') or normalise(text) in STOP_PHRASES):
                    speech = await route.handle(user_input, None, text=text)
                    if speech is not None:
                        return self.reply(user_input, speech)
                return await self.delegate(user_input, text, 'conversation.echo_home')
        if p is None:
            native.warn_once('relay_unknown', 'Echo Experience relay: device %s is not in any profile input_satellites', user_input.device_id)
            return self.reply(user_input, "This device isn't set up to relay to an Echo.")
        relay = p['relay']
        text = strip_wake_word(user_input.text, relay['wake_words'])
        # Wake word hand-off: two input satellites relay the same request and exactly one is acted on.
        handoff = getattr(self.runtime, 'wake_handoff', None)
        if handoff is not None and not await handoff.take(p, user_input, bool(normalise(text))):
            return self.reply(user_input)
        hushed = time.monotonic() - self.runtime.hushed.pop(p['id'], float('-inf')) < HUSH_WINDOW
        if not normalise(text):
            self.turn_over(p)
            return self.reply(user_input)  # the wake word and nothing after it
        if looks_like_hint_list(text):
            # The model would answer "I'm not sure what you'd like me to do with that list". The Echo says it did
            # not hear, as that is what happened, and the input satellite says it when the Echo is down.
            _LOGGER.warning('Echo Experience relay: speech-to-text returned a list of %d words, not a request; nothing sent to %s', len(normalise(text).split()), p['id'])
            route = self.runtime.stop_route
            return self.reply(user_input, await route.voice_on_echo(user_input, REPLY_NOT_HEARD) if route else REPLY_NOT_HEARD)
        # Sentence triggers only run for the default agent, so stop is answered here directly: every plain or
        # music stop, and any other "stop ..." while an alarm is sounding (it silences the alarm).
        kind = stop_kind(text)
        is_stop = kind in ('plain', 'music') or normalise(text) in STOP_PHRASES \
            or (kind == 'named' and bool(self.runtime.ringing_timers(p)))
        if is_stop and self.runtime.stop_route:
            speech = await self.runtime.stop_route.handle(user_input, None, text=text, hushed=hushed)
            if speech is not None:
                # The stop route has already given the outcome to the Echo when it is up (speech is then empty).
                return self.reply(user_input, speech)
        elif self.runtime.stop_route and alarm_stop(text) and self.runtime.ringing_timers(p):
            speech = await self.runtime.stop_route.handle(user_input, None, text=ALARM_STOP, hushed=hushed)
            if speech is not None:
                _LOGGER.info('Echo Experience relay: %r taken as a stop for the alarm sounding on %s', text, p['id'])
                return self.reply(user_input, speech)
        if sounds_like_timer_stop(text) and (self.runtime.timers(p) or self.runtime.ringing_timers(p)):
            # Speech-to-text mangles "stop timer" into names and words the model then chases. With a timer on
            # this Echo the intent is clear enough to say it plainly; without one the words go on unchanged.
            _LOGGER.info('Echo Experience relay: %r taken as %r for %s', text, TIMER_STOP, p['id'])
            text = TIMER_STOP
        wanted = volume_request(text)
        if wanted and (wanted[1] or self.runtime.music_playing(p)):
            return self.reply(user_input, await self.step_volume(p, wanted[0], text, user_input))
        command = volume_command(text)
        if command:
            speech = await self.change_volume(p, command, text, user_input)
            if speech is not None:
                return self.reply(user_input, speech)
        added = heard_as_add(text)
        if added and self.runtime.timers(p):
            _LOGGER.info('Echo Experience relay: %r taken as %r for %s', text, added, p['id'])
            text = added
        service = vs_service(self.hass, p, 'vs_show')
        if service:
            data = {'prompt': text, 'speak': True, 'pipeline': relay['pipeline'], 'duration': relay['duration']}
            if await self.hand_off(p, service, data, user_input.context):
                return self.reply(user_input)
            return self.reply(user_input, REPLY_UNREACHABLE.format(name=p['name']))
        native.warn_once('relay_fallback_' + p['id'], 'Echo Experience relay: %s is unavailable; answering on the input satellite with %s', p['id'], relay['fallback_agent'])
        return await self.delegate(user_input, text, relay['fallback_agent'])

    async def delegate(self, user_input, text, agent):
        from homeassistant.components import conversation
        return await conversation.async_converse(
            self.hass, text, user_input.conversation_id, user_input.context, language=user_input.language,
            agent_id=agent, device_id=user_input.device_id, satellite_id=getattr(user_input, 'satellite_id', None),
            extra_system_prompt=getattr(user_input, 'extra_system_prompt', None))

    async def step_volume(self, p, direction, text, user_input):
        """One step louder or quieter, and what to say about it: nothing while music plays (hearing it change is
        the answer), a word or two on the Echo otherwise."""
        try:
            result = await self.runtime.step_volume(p, direction, context=user_input.context)
        except Exception as err:  # noqa: BLE001 - a speaker that is away or refuses
            _LOGGER.warning('Echo Experience relay: could not change the volume for %s: %s', p['id'], err)
            speech = REPLY_VOLUME_FAILED
        else:
            _LOGGER.info('Echo Experience relay: %r taken as volume %s for %s (%s)', text, result['direction'], p['id'], result['status'])
            speech = REPLY_VOLUME_LIMIT[direction] if result['status'] == 'at_limit' else '' if result['playing'] else REPLY_VOLUME[direction]
        if not speech:
            self.turn_over(p)
        route = self.runtime.stop_route
        return await route.voice_on_echo(user_input, speech) if speech and route else speech

    async def change_volume(self, p, command, text, user_input):
        """Carry out a volume_command and say what needs saying, as step_volume does. None: not for here after all
        (mute with nothing playing, unmute with nothing paused, a level that does not name the sound with nothing
        playing), and the request goes on unchanged."""
        kind, value, clear = command
        playing = self.runtime.music_playing(p)
        if kind == 'mute' and not playing:
            return None
        if kind == 'unmute':
            target = self.runtime.playback_target(p)
            if getattr(self.hass.states.get(target), 'state', None) != 'paused' if target else True:
                return None
        if not clear and not playing and kind not in ('mute', 'unmute'):
            return None
        context = user_input.context
        try:
            if kind == 'range':
                speech = REPLY_VOLUME_RANGE
            elif kind in ('mute', 'unmute'):
                await self.runtime.music(p, {'action': 'pause' if kind == 'mute' else 'resume'}, context)
                speech = ''
            elif kind in ('set', 'max'):
                level = 1.0 if kind == 'max' else value / 100
                result = await self.runtime.set_volume(p, level, context=context)
                if result['capped'] and kind == 'set':
                    speech = REPLY_VOLUME_CAPPED.format(n=result['volume'])
                else:
                    speech = '' if result['playing'] else REPLY_VOLUME_SET.format(n=result['volume'])
            else:
                direction = 1 if value > 0 else -1
                amount = {'steps': abs(value)} if kind == 'steps' else {'points': abs(value)}
                result = await self.runtime.step_volume(p, direction, context=context, **amount)
                speech = REPLY_VOLUME_LIMIT[direction] if result['status'] == 'at_limit' else '' if result['playing'] else REPLY_VOLUME[direction]
        except Exception as err:  # noqa: BLE001 - a speaker that is away or refuses
            _LOGGER.warning('Echo Experience relay: could not change the volume for %s: %s', p['id'], err)
            speech = REPLY_VOLUME_FAILED
        else:
            _LOGGER.info('Echo Experience relay: %r taken as volume %s %s for %s', text, kind, value, p['id'])
        if not speech:
            self.turn_over(p)
        route = self.runtime.stop_route
        return await route.voice_on_echo(user_input, speech) if speech and route else speech

    def turn_over(self, p):
        """Nothing will be said for this request, so the music it lowered can come straight back."""
        ducking = getattr(self.runtime, 'ducking', None)
        if ducking is not None:
            ducking.turn_over(input_satellites(p))

    async def hand_off(self, p, service, data, context):
        """True once the Echo has taken the turn.

        The Kiosk answers vs_show as soon as the turn is on its screen, so a wait is cheap and tells a lost request
        from a delivered one. It refuses while another turn is on screen: that turn is interrupted (as a new wake
        word would) and the request is offered again.
        """
        async def offer():
            async with asyncio.timeout(HANDOFF_TIMEOUT):
                await self.hass.services.async_call('esphome', service, data, blocking=True, context=context)

        try:
            await offer()
            return True
        except TimeoutError:
            _LOGGER.warning('Echo Experience relay: %s did not answer within %s s; the request was not delivered', p['id'], HANDOFF_TIMEOUT)
            return False
        except Exception as err:  # noqa: BLE001 - refused (a turn is on screen) or the connection failed
            refusal = err
        if not await native.end_turn(self.hass, identity(p, 'native'), HANDOFF_TIMEOUT):
            _LOGGER.warning('Echo Experience relay: %s did not take the request (%s)', p['id'], refusal)
            return False
        for _ in range(INTERRUPT_RETRIES):
            await asyncio.sleep(INTERRUPT_PAUSE)
            try:
                await offer()
                _LOGGER.info('Echo Experience relay: interrupted the turn on %s for a new request', p['id'])
                return True
            except TimeoutError:
                break
            except Exception as err:  # noqa: BLE001
                refusal = err
        _LOGGER.warning('Echo Experience relay: %s did not take the request (%s)', p['id'], refusal)
        return False


class WakeCue:
    """When one of an Echo's input satellites starts listening: the Echo stops talking, and (wake_cue) gives a
    chime and toast. Cheap, fail-soft."""

    def __init__(self, hass, runtime):
        self.hass, self.runtime = hass, runtime
        self.unsubscribe = None
        self.configure()

    def configure(self):
        self.inputs = {s: p for p in self.runtime.profiles for s in input_satellites(p)}
        self.owners = {s: p for s, p in self.inputs.items() if p['relay']['wake_cue']}

    def refresh(self):
        self.stop()
        self.configure()
        self.start()

    def start(self):
        if self.inputs:
            self.unsubscribe = async_track_state_change_event(self.hass, list(self.inputs), self.changed)

    def stop(self):
        if self.unsubscribe:
            self.unsubscribe()
            self.unsubscribe = None

    @callback
    def changed(self, event):
        new, old = event.data.get('new_state'), event.data.get('old_state')
        if getattr(new, 'state', None) != 'listening' or getattr(old, 'state', None) == 'listening':
            return
        entity = event.data.get('entity_id')
        if entity in self.inputs:
            self.hass.async_create_task(self.hush(self.inputs[entity]), 'Echo Experience wake hush')
            self.hass.async_create_task(self.wake_screen(self.inputs[entity]), 'Echo Experience wake screen')
        if entity in self.owners:
            self.hass.async_create_task(self.cue(self.owners[entity]), 'Echo Experience wake cue')

    async def hush(self, p):
        """The wake word ends the answer the Echo is working out or speaking, as it does on an Echo itself.

        Otherwise the input satellite hears the Echo's voice along with the request ("Alexa, stop. Expect rain to
        continue...") and keeps listening until the Echo has finished. A sounding alarm is left alone: vs_cancel
        would silence it, and that is for the request to decide.
        """
        try:
            ident = identity(p, 'native')
            state = getattr(native.voice_state(self.hass, ident), 'state', None)
            if state not in native.TURN_STATES or self.runtime.ringing_timers(p):
                return
            self.runtime.hushed[p['id']] = time.monotonic()
            await native.end_turn(self.hass, ident, HANDOFF_TIMEOUT)
        except Exception as err:  # noqa: BLE001
            native.warn_once('wake_hush', 'Echo Experience: could not quieten the Echo on a wake word (%s)', err)

    async def wake_screen(self, p):
        """The wake word wakes the Echo's screen, as it does on an Echo itself.

        The request reaches the Echo a few seconds after the wake word. An Echo that has to leave its screensaver
        at that moment answers later: measured on the kitchen Show on 2026-12-07, 0.89 s from the request to the
        first sound with the screen dimmed, 0.76 s with the screensaver ended three seconds before. So it is ended
        when an input satellite starts listening (`relay.wake_screen`, on unless set false).
        """
        entity = p.get('kiosk_screensaver')
        if not entity or not p['relay'].get('wake_screen', True):
            return
        try:
            if getattr(self.hass.states.get(entity), 'state', None) != 'on':
                return
            await self.hass.services.async_call('switch', 'turn_off', {'entity_id': entity}, blocking=False)
        except Exception as err:  # noqa: BLE001
            native.warn_once('wake_screen', 'Echo Experience: could not wake the Echo\'s screen on a wake word (%s)', err)

    async def cue(self, p):
        service = vs_service(self.hass, p, 'notification')
        if not service:
            return
        try:
            # Duration, scale and volume units are the Kiosk's; the toast closes itself after CUE_DURATION.
            await self.hass.services.async_call('esphome', service, {'message': '', 'title': CUE_TITLE, 'duration': CUE_DURATION, 'type': 'info', 'chime': True, 'scale': 1, 'icon': 'mdi:microphone', 'chime_file': '', 'volume': 0.5, 'image': ''}, blocking=False)
        except Exception as err:  # noqa: BLE001
            native.warn_once('wake_cue', 'Echo Experience: wake cue failed (%s)', err)
