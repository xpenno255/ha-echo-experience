"""Alarms: an Echo rings at a time of day.

Home Assistant's voice timers only know lengths, and a timer running all night would keep its countdown on a screen and
answer to "cancel the timer". So an alarm is kept here, in storage, and only at its time is a one second timer
started on its Echo. From there it is a finished timer like any other: the Echo's own sound, and the same "stop".

An alarm can repeat on days of the week. It stays in storage with those days and the days it skips, and moves on to its
next time once it has rung.

The time comes from the user's own words where they can be read (`request`), whoever asks: the room handling, or the
language model through echo_alarm. The model's arguments are used only for wordings `request` does not know.
"""
import asyncio
import logging
import re
import time
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

from homeassistant.core import callback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .core import sending, device_ids, match_identity, timer_words

_LOGGER = logging.getLogger(__name__)
STORE_KEY = 'echo_experience.alarms'
# An Echo that is away at the alarm's time (a restart, Wi-Fi) is tried this often, for this long.
RETRY = 5
LATE_MAX = 3600
MAX_DAYS = 366
DAYS = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')
PARTS = 'morning|afternoon|evening|night'
RINGING_NAME = re.compile(r'(?:\d{1,2}(?::\d{2})? [AP]M|midday|midnight) alarm', re.I)

NO_TIME = 'Say a time for the alarm, like set an alarm for 7 AM.'
WHICH_DAYS = 'Say which days, like every day, every weekday or every Saturday.'
NO_SNOOZE = 'There is no alarm to snooze.'
SNOOZE = 10
SNOOZE_MAX = 120
# "Snooze" is about an alarm that rang this recently: the wake word itself silences a Dot, so it may be quiet by then.
SNOOZE_AFTER = 1800
SOUNDING = 'The alarm is sounding. Say stop to silence it.'
STOPPED = 'Alarm stopped.'
# "Cancel the alarm" this soon after one rang is about that one, even when the wake word has silenced it already.
JUST_RANG = 900
# A request that is about something else unless it says alarm or wake. A model sets one for "set the heating to 21 at six o'clock" as well.
ABOUT = re.compile(r'\b(?:alarms?|wak\w+|awake)\b|^(?!.*\b(?:heating|thermostat|temperature|degrees|lights?|lamp|tv|timer|music|radio|volume|water)\b)')
NO_ALARM = 'Nothing was set: this was not about an alarm. Say what cannot be done.'
LIMITS = 'I can repeat an alarm on days of the week, but not with a first or a last day.'


def is_alarm(name):
    """Whether a timer is one of these alarms going off, by the name `ring` gives it."""
    return bool(RINGING_NAME.fullmatch(str(name or '').strip()))


# ---- the words ------------------------------------------------------------------------------

@dataclass(frozen=True)
class When:
    """A time as it was said. half: 'am', 'pm' or None when neither was said. day: 'today', 'tomorrow', 'tonight', a
    weekday (0 is Monday), a date, or None. hour is None when only the day was said ("cancel tomorrow's alarm")."""
    hour: int | None
    minute: int = 0
    half: str | None = None
    day: object = None
    waking: bool = False
    days: tuple = ()  # the weekdays of a repeating alarm


@dataclass(frozen=True)
class Move:
    """"Move the 7 AM alarm to 8": old is None when only one alarm can be meant. shift is the minutes of "half an hour
    later" (or, below zero, earlier), and then there is no new."""
    old: When | None
    new: When | None
    shift: int = 0


@dataclass(frozen=True)
class Elsewhere:
    """A request about another room's alarms."""
    said: object
    room: str


def plain(text):
    """Lower case, no punctuation, numbers as digits, no articles: "Half past seven a.m." is "half past 7 am"."""
    text = re.sub(r'\b([ap])\.? ?m\b\.?', r'\1m', (text or '').casefold().replace('\u2019', "'"))
    text = re.sub(r"\bo'? ?clock\b", ' ', text)
    text = re.sub(r"'s\b", ' ', text).replace("'", '')
    text = re.sub(r'(\d)([ap]m)\b', r'\1 \2', text)
    text = re.sub(r'\b(?:oh|o) (?=(?:one|two|three|four|five|six|seven|eight|nine|\d)\b)', 'zero ', text)
    return re.sub(r'\b0 (\d)\b', r'0\1', ' '.join(timer_words(text)))


DAY = re.compile(rf'\b(?:(?:on |this )?({"|".join(DAYS)})|(today|tomorrow)|(tonight))(?: ({PARTS}))?\b')
PART = re.compile(rf'\b(?:(this)|in|at) ({PARTS})\b')
CLOCK = re.compile(r'(\d{1,2})(?: (\d{2}))?(?: (am|pm))?')
DIGITS = re.compile(r'(\d{1,2})(\d{2})(?: (am|pm))?')
SPOKEN = re.compile(r'(half|quarter|\d{1,2})(?: minute)? (past|to) (\d{1,2})(?: (am|pm))?')


def when(words):
    """The one time these words (from `plain`) state, or None. Every word must be accounted for."""
    day = part = None
    if m := DAY.search(words):
        day = DAYS.index(m[1]) if m[1] else m[2] or m[3]
        part = m[4]
        words = words[:m.start()] + ' ' + words[m.end():]
    if m := PART.search(words):
        if part or day == 'tonight':
            return None
        part, day = m[2], day if day is not None else 'today' if m[1] else None
        words = words[:m.start()] + ' ' + words[m.end():]
    words = re.sub(r'^(?:(?:for|at|to) )+|(?: (?:for|at))+$', '', ' '.join(words.split()))
    half = None
    if words in ('midnight', '12 midnight', 'midday', 'noon', '12 noon', '12 midday'):
        hour, minute, half = 12, 0, 'am' if 'midnight' in words else 'pm'
        if part:
            return None
    elif m := SPOKEN.fullmatch(words):
        count = {'half': 30, 'quarter': 15}.get(m[1]) or int(m[1])
        hour, half = int(m[3]), m[4]
        if not 1 <= hour <= 12 or not 1 <= count <= 30 or (m[1] == 'half' and m[2] == 'to'):
            return None
        minute = count
        if m[2] == 'to':
            # "Ten to twelve AM" is 11:50 PM: the half belongs to the hour that was named.
            if hour == 12 and half:
                half = 'am' if half == 'pm' else 'pm'
            hour, minute = (hour - 1) or 12, 60 - count
    elif m := CLOCK.fullmatch(words) or DIGITS.fullmatch(words):
        hour, minute, half = int(m[1]), int(m[2] or 0), m[3]
        if hour > 23 or minute > 59:
            return None
        # "19:30", "00:15" and "07:00" are the 24 hour clock.
        if hour > 12 or m[1].startswith('0'):
            if half and (hour == 0 or hour > 12):
                return None
            half = half or ('pm' if hour >= 12 else 'am')
            hour = hour % 12 or 12
    else:
        return None
    if part == 'morning':
        wanted = 'am'
    elif part in ('afternoon', 'evening'):
        wanted = 'pm'
    elif part == 'night' or day == 'tonight':
        wanted = half or ('pm' if 5 <= hour <= 11 else 'am')
        if wanted == 'am' and day not in (None, 'tonight') and (hour, minute) != (12, 0):
            return None  # "tomorrow night at one": which date is anyone's guess
    else:
        wanted = half
    if half and wanted != half:
        return None
    return When(hour, minute, wanted, day)


def only_day(words):
    """A day and nothing else ("tomorrow morning") as a When without an hour, or None."""
    if not (m := DAY.fullmatch(words)) or m[4] == 'night':
        return None
    return When(None, 0, {'morning': 'am', 'afternoon': 'pm', 'evening': 'pm'}.get(m[4]), DAYS.index(m[1]) if m[1] else m[2] or m[3])


SET = re.compile(r'(?:set|create|make|add|start|put on|put)(?: me)?(?: another| new)? alarm(?: up)? (.+)')
SET_FIRST = re.compile(r'(?:set|create|make|add)(?: me)? (.+) alarm( .+)?')
WAKE = re.compile(r'wake (?:me|us)(?: up)? (.+)')
CANCEL = re.compile(r'(?:cancel|delete|remove|clear|get rid of|turn off|switch off)(?: (?:all of|all|both|every(?= alarm)))?(?: (.+?))? alarms?(?: (.+))?')
LIST = re.compile(
    r'(?:what|which|how many) alarms? (?:do i have|have i got|are set|are there|is set)(?: set)?(?: here| in here)?|'
    r'(?:do i have|have i got|are there|is there) (?:any )?alarms?(?: set)?(?: here| in here)?|'
    r'(?:what time|when)(?: is)?(?: next)? alarm(?: is)?(?: set)?(?: for)?|'
    r'(?:what time|when) is alarm set for|(?:what|what is) next alarm|(?:list|tell me)(?: about)?(?: all)? alarms?')
_DAY = rf'(?:{"|".join(DAYS)})'
_DAYS = rf'{_DAY}s?(?: (?:and )?{_DAY}s?)*'
EVERY = re.compile(rf'(?:\bon )?\b(?:every|each)(?: single)? (day|week ?day|work(?:ing)? ?day|weekend|{_DAYS}|{PARTS})\b(?: ({PARTS})\b)?')
WEEKLY = re.compile(rf'(?:\b(?:on|at) )?\b(daily|week ?days|weekends|week ?day(?= alarm)|weekend(?= alarm)|{_DAY} (?:to|through|until) {_DAY}|{_DAYS})\b(?: ({PARTS})s?\b)?')
REPEATING = re.compile(r'\b(?:and )?(?:repeat(?:ing|ed)?|recurring)\b(?: it)?')
OTHER_REPEAT = re.compile(r'\b(?:every|each|weekly|monthly|fortnightly|hourly|yearly)\b')
ALL_DAYS = tuple(range(7))
_SPAN = rf'{_DAY} (?:to|through|until) {_DAY}'
EXCEPT = re.compile(rf'\b(?:except|but not|apart from|other than)(?: for)?(?: on| from)? ({_SPAN}|{_DAYS}|weekends?)\b')
LIMITED = re.compile(rf'\b(?:except|but not|apart from|other than|starting|beginning|until|unless|from (?:next|tomorrow|{_DAY}))\b')


def named_days(words):
    said = [DAYS.index(d) for d in re.findall(_DAY, words)]
    if re.fullmatch(_SPAN, words):
        return [(said[0] + n) % 7 for n in range((said[1] - said[0]) % 7 + 1)]
    return said


def split_days(words):
    """(the words without the days an alarm repeats on, those days). Raises ValueError with what to tell the user when
    it is to repeat in some way that is not days of the week."""
    without = ()
    if m := EXCEPT.search(words):
        without = (5, 6) if 'weekend' in m[1] else named_days(m[1])
        words = ' '.join((words[:m.start()] + ' ' + words[m.end():]).split())
    marked = REPEATING.search(words)
    if marked:
        words = REPEATING.sub(' ', words, count=1)
    found, days = EVERY.search(words), ()
    named = found[1] if found else ''
    if not found and (found := WEEKLY.search(words)):
        named = found[1]
        if re.fullmatch(_DAYS, named) and not re.search(rf'{_DAY}s\b', named):
            if ' ' not in named:
                found = None  # one day, once
            elif not marked:
                raise ValueError(WHICH_DAYS)  # "on Monday and Tuesday": every week, or this one?
    if found:
        if not (days := named_days(named)):
            days = range(5) if re.match('week ?day|work', named) else (5, 6) if 'weekend' in named else ALL_DAYS
        part = found[2] or (named if re.fullmatch(PARTS, named) else None)
        words = words[:found.start()] + ' ' + words[found.end():] + (f' in {part}' if part else '')
    words = ' '.join(words.split())
    if OTHER_REPEAT.search(words) and not re.search(r'\bevery alarm\b', words) or marked and not found:
        raise ValueError(WHICH_DAYS)
    left = tuple(sorted(set(days) - set(without)))
    if without and not left or days and LIMITED.search(words):
        raise ValueError(LIMITS if days else WHICH_DAYS)
    return words, left


def place(text, labels, sure=False):
    """(the words of `plain` without the room, the room). The room is None when none of these was named. sure: it is known
    to be about an alarm ("I need to get up at 7 in the bedroom")."""
    words = plain(text)
    names = '|'.join(sorted((re.escape(plain(n)) for n in labels), key=len, reverse=True))
    if not names or not sure and not re.search(r'\balarms?\b|\bwake\b|\bsnooze\b', words):
        return words, None
    for form in (rf'\b(?:in|for|on) ({names})(?: echo| dot)?(?= |$)', rf'\b({names}) (?=alarm)'):
        if m := re.search(form, words):
            return ' '.join((words[:m.start()] + ' ' + words[m.end():]).split()), m[1]
    return words, None


def repeats(words):
    """Whether these words (from `plain`) ask for more than one day."""
    try:
        return bool(split_days(words)[1])
    except ValueError:
        return True


SNOOZING = re.compile(r'(?:snooze|snooze alarm|(?:set|put) alarm (?:to|on) snooze)(?: (?:it|that))?(?: (?:for another|for|another) (.+))?|'
                      r'wake (?:me|us)(?: up)? again in (.+)')
END_SNOOZE = re.compile(r'(?:cancel|stop|end|turn off) (?:snooze|snoozing|snoozed alarm)')
SKIP = re.compile(r'skip(?: (.+?))? alarm(?: (.+))?')
LATER = re.compile(r'(?:move|make|change|shift|push|set)(?: (.+?))? alarm(?: (.+?))??(?: by)? ((?:half )?\d{1,3} (?:minute|hour)) (later|earlier)')
MOVE = re.compile(r'(?:move|change|shift|switch|push)(?: (.+?))? alarm(?: (.+?))? to (.+)')


def minutes_of(words):
    """"10 minutes" or "half hour" as minutes, or None."""
    if words in ('half hour', 'half 1 hour'):
        return 30
    m = re.fullmatch(r'(\d{1,3}|an?)(?: more)? ?(minutes?|mins?|hours?)?', words)
    if not m:
        return 60 if words == 'hour' else 1 if words == 'minute' else None
    return (int(m[1]) if m[1].isdigit() else 1) * (60 if (m[2] or '').startswith('h') else 1)


def told_when(words, days=()):
    """The alarm that these words name: a time, a day, days it repeats on, or some of those."""
    words = re.sub(r'^(?:for|on|from|at) ', '', words)
    if not words:
        return When(None, days=days) if days else None
    found = when(words) or only_day(words) or ONLY_NEXT.get(words)
    return replace(found, days=days) if found and not (days and found.day is not None) else None


ONLY_NEXT = {'next': When(None, day='next')}


def request(text):
    """(operation, what was said about it) of a whole request about alarms, else None. That is a When or None; for
    'move' a Move, for 'snooze' the minutes. Raises ValueError with what to tell the user when an alarm is to repeat
    in a way that alarms cannot. Cancelling "all" or "alarms" gives the operation 'cancel_all'."""
    words = plain(text)
    words = re.sub(r'^(?:alexa )?(?:ok |okay )?(?:(?:could|can|would|will) you )?(?:please )?', '', words)
    words = words.removesuffix(' please')
    if LIST.fullmatch(words):
        return 'list', None
    if END_SNOOZE.fullmatch(words):
        return 'cancel', When(None, day='snooze')
    if m := SNOOZING.fullmatch(words):
        length = m[1] or m[2]
        minutes = minutes_of(length) if length else SNOOZE
        return ('snooze', minutes) if minutes else None
    if m := LATER.fullmatch(words):
        old, days = split_days(' '.join(filter(None, (m[1], m[2]))))
        named, minutes = told_when(old, days), minutes_of(m[3])
        if not minutes or minutes >= 720 or (old or days) and named is None:
            return None
        return 'move', Move(named, None, minutes if m[4] == 'later' else -minutes)
    if not (CANCEL.match(words) or SKIP.match(words) or MOVE.match(words) or WAKE.match(words) or re.search(r'\balarm\b', words)
            and re.match(r'(?:set|create|make|add|start|put)\b', words)):
        return None
    if m := MOVE.fullmatch(words):
        old, days = split_days(' '.join(filter(None, (m[1], m[2]))))
        new, new_days = split_days(m[3])
        new = when(new)
        named = told_when(old, days)
        if not new or (old or days) and named is None:
            return None
        return 'move', Move(named, replace(new, days=new_days))
    words, days = split_days(words)
    if m := SKIP.fullmatch(words):
        told = ' '.join(filter(None, m.groups()))
        found = told_when(told, days)
        return ('skip', found) if found or not told and not days else None
    if m := CANCEL.fullmatch(words):
        told = ' '.join(filter(None, m.groups()))
        if not told and not days:
            return ('cancel_all' if cancels_all(words) else 'cancel'), None
        found = told_when(told, days)
        return ('cancel_all' if cancels_all(words) else 'cancel', found) if found else None
    waking = WAKE.fullmatch(words)
    m = waking or SET.fullmatch(words) or SET_FIRST.fullmatch(words)
    if not m:
        return None
    found = when(' '.join(filter(None, m.groups())))
    if not found or days and found.day is not None:
        return None
    return 'set', replace(found, waking=bool(waking), days=days)


def states_a_time(text):
    return bool(re.search(r'\d|\b(?:midnight|midday|noon)\b', plain(text)))


def cancels_all(text):
    return bool(re.search(r'\ball\b|\bboth\b|\balarms\b|\bevery alarm\b', plain(text)))


def from_model(args, said):
    """The model's own time and day as a When, or None without a time. It gives the 24 hour clock."""
    if not (clock := str(args.get('time') or '').strip()):
        return None
    found = when(plain(clock))
    if found is None or found.day is not None:
        raise ValueError(NO_TIME)
    if found.half is None:
        found = replace(found, half='pm' if found.hour == 12 else 'am')
    day = model_day(args)
    # "Today" is what a model fills in when no day was said; the next time the clock shows it is meant then.
    if day is None or day == 'today' and 'today' not in plain(said):
        return found
    return replace(found, day=day)


def model_day(args):
    """The model's day as a When takes it, or None without one."""
    day = plain(str(args.get('day') or ''))
    if day in ('', 'none', 'null'):
        return None
    if m := re.fullmatch(r'(\d{4}) (\d{2}) (\d{2})', day):
        try:
            return date(*map(int, m.groups()))
        except ValueError as err:
            raise ValueError(NO_TIME) from err
    if not (m := DAY.fullmatch(day)):
        raise ValueError('Say today, tomorrow or a day of the week for the alarm.')
    return DAYS.index(m[1]) if m[1] else m[2] or m[3]


MONTHS = 'january|february|march|april|may|june|july|august|september|october|november|december'
SAYS_DAY = re.compile(rf"{DAY.pattern}|\b(?:{MONTHS}|christmas|boxing day|new year|\d{{1,2}}(?:st|nd|rd|th)|day after)\b|\b{_DAY}\b")


def said_day(args, words):
    """The model's day as a When without an hour, but only when the user (words from `plain`) named one."""
    if (m := DAY.search(words)) and 'day after tomorrow' not in words:
        return only_day(m[0])
    day = model_day(args) if SAYS_DAY.search(words) else None
    return None if day is None else When(None, day=day)


# ---- the clock ------------------------------------------------------------------------------

def _at(day, hour, minute, half, zone):
    hour = hour % 12 + (12 if half == 'pm' else 0)
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone)


def halves(said):
    """The halves of the day a time can mean when neither was said."""
    if said.half:
        return (said.half,)
    if said.waking and 4 <= said.hour <= 11:
        return ('am',)
    if said.day not in (None, 'today'):
        # "Tomorrow at seven" is the morning, "tomorrow at two" the afternoon. The answer says which was taken.
        return ('am',) if 5 <= said.hour <= 11 else ('pm',)
    return ('am', 'pm')


def coming(day, today):
    for year in range(today.year, today.year + 9):
        try:
            if (moved := day.replace(year=year)) >= today:
                return moved
        except ValueError:  # 29 February
            continue
    return day


def next_time(said, now):
    """The moment meant, always after now. Raises ValueError with what to tell the user when there is none."""
    today = now.date()
    # Midnight, and the small hours of tonight, end the day they are said with.
    late = said.half == 'am' and (said.hour == 12 and said.minute == 0 or said.day == 'tonight')
    if said.day is None:
        days = (today, today + timedelta(days=1))
    elif said.day == 'today':
        days = (today + timedelta(days=1),) if late else (today,)
    elif said.day == 'tonight':
        days = (today, today + timedelta(days=1)) if late else (today,)
    elif said.day == 'tomorrow':
        days = (today + timedelta(days=2 if late else 1),)
    elif isinstance(said.day, date):
        if said.day < today:
            # The model gets the year of "the second of January" wrong (2017 in a test): the next one is meant.
            said = replace(said, day=coming(said.day, today))
        days = (said.day + timedelta(days=1) if late else said.day,)
    else:
        first = today + timedelta(days=(said.day - today.weekday()) % 7 + (1 if late else 0))
        days = (first, first + timedelta(days=7))
    times = sorted(_at(day, said.hour, said.minute, half, now.tzinfo) for day in days for half in halves(said))
    found = next((t for t in times if t.timestamp() > now.timestamp()), None)
    if found is None:
        raise ValueError('That time has already passed.')
    if found - now > timedelta(days=MAX_DAYS):
        raise ValueError('Alarms can be set up to a year ahead.')
    return found


def daily_half(said):
    """The half of the day of an alarm that repeats, where it was not said: seven is the morning, two the afternoon."""
    return said.half or ('am' if 5 <= said.hour <= 11 or said.waking and said.hour == 4 else 'pm')


def label_date(at):
    """The day an alarm is said to be on: midnight ends the day before."""
    return at.date() - timedelta(days=1) if (at.hour, at.minute) == (0, 0) else at.date()


def next_repeat(days, hour, minute, now, skip=()):
    """The next time after now that an alarm for hour:minute on these weekdays rings."""
    first = now.date() - timedelta(days=1)
    for ahead in range(9 + 7 * (len(skip) + 1)):
        day = first + timedelta(days=ahead)
        if day.weekday() not in days or day.isoformat() in skip:
            continue
        ring = day + timedelta(days=1) if (hour, minute) == (0, 0) else day
        at = datetime(ring.year, ring.month, ring.day, hour, minute, tzinfo=now.tzinfo)
        if at.timestamp() > now.timestamp():
            return at
    raise ValueError(NO_TIME)


def nearest_half(new, at):
    """Moving the 11 AM alarm "to one" means 1 PM: the half of the day closer to where the alarm was."""
    if new.half:
        return new.half
    was = at.hour * 60 + at.minute

    def apart(half):
        minutes = abs((new.hour % 12 + (12 if half == 'pm' else 0)) * 60 + new.minute - was)
        return min(minutes, 1440 - minutes)

    return min(('am', 'pm'), key=apart)


def moved_time(new, at):
    """Where an alarm at `at` goes when only a clock time was said: the same day, or over midnight when that is close."""
    hour = new.hour % 12 + (12 if new.half == 'pm' else 0)
    same = datetime.combine(label_date(at) if (hour, new.minute) != (0, 0) else label_date(at) + timedelta(days=1), at.time(), at.tzinfo)
    same = same.replace(hour=hour, minute=new.minute, second=0, microsecond=0)
    close = [t for d in (-1, 0, 1) if abs((t := same + timedelta(days=d)).replace(tzinfo=None) - at.replace(tzinfo=None)) <= timedelta(hours=6)]
    return min(close, key=lambda t: abs(t.replace(tzinfo=None) - at.replace(tzinfo=None)), default=same)


def days_name(days):
    days = tuple(days)
    if days == ALL_DAYS:
        return 'every day'
    if days == ALL_DAYS[:5]:
        return 'every weekday'
    return 'every ' + spoken_list([DAYS[d].title() for d in days])


def clock_name(at):
    if (at.hour, at.minute) in ((0, 0), (12, 0)):
        return 'midday' if at.hour else 'midnight'
    return f"{at.hour % 12 or 12}{f':{at.minute:02d}' if at.minute else ''} {'PM' if at.hour >= 12 else 'AM'}"


def describe(at, now):
    """ "7 AM tomorrow", "6:30 PM today", "7 AM on Friday", "7 AM on Friday 8 January"."""
    midnight = (at.hour, at.minute) == (0, 0)
    day = at.date() - timedelta(days=1) if midnight else at.date()
    ahead = (day - now.date()).days
    if ahead == 0:
        label = 'tonight' if midnight else 'today'
    elif ahead == 1:
        # Said after midnight, "tomorrow" is easily meant as the morning to come.
        label = 'tomorrow' + (f", {day.strftime('%A')}" if now.hour < 5 else '') + (' night' if midnight else '')
    elif ahead < 7:
        label = f"on {day.strftime('%A')}" + (' night' if midnight else '')
    else:
        label = f"on {day.strftime('%A')} {day.day} {day.strftime('%B')}" + (' night' if midnight else '')
    return f'{clock_name(at)} {label}'


def spoken_list(items):
    return items[0] if len(items) == 1 else ', '.join(items[:-1]) + ' and ' + items[-1]


# ---- the alarms -----------------------------------------------------------------------------

class Alarms:
    """Every Echo's alarms: {'id', 'device_id' (the voice device that rings), 'at' (a timestamp, its next time)}.
    A repeating one also has 'days' (weekdays), 'clock' ([hour, minute]) and 'skip' (dates it does not ring on), and one
    made by "snooze" has 'snoozed' and 'of', the clock of the alarm that was put off. rung: when each Echo last rang, and
    that alarm's clock, kept over a restart so that it can still be snoozed."""

    def __init__(self, hass, runtime, store=None, now=None, sleep=asyncio.sleep):
        self.hass, self.runtime, self.sleep = hass, runtime, sleep
        self.store = store if store is not None else Store(hass, 1, STORE_KEY)
        self.now = now or dt_util.now
        self.alarms = []
        self.tasks = {}
        self.rung = {}
        self.heeded = {}
        self.locks = {}
        self.made = None, 0
        self.unschedule = None
        self.ready = self.closed = False

    # ---- lifecycle --------------------------------------------------------------------------
    async def async_start(self):
        stored = (await self.store.async_load()) or {}
        saved = stored.get('alarms') or []
        rung = stored.get('rung')
        self.rung = {d: r for d, r in rung.items() if isinstance(r, list) and len(r) == 3 and all(isinstance(n, (int, float)) for n in r)} \
            if isinstance(rung, dict) else {}
        self.alarms = [a for a in saved if isinstance(a, dict) and a.get('id') and a.get('device_id')
                       and isinstance(a.get('at'), (int, float))]
        self.ready = True
        self.schedule()

    @callback
    def stop(self):
        self.closed = True
        if self.unschedule:
            self.unschedule()
            self.unschedule = None
        for task in self.tasks.values():
            task.cancel()
        self.tasks.clear()

    async def save(self):
        sending()
        now = self.now().timestamp()
        self.rung = {d: r for d, r in self.rung.items() if now - r[0] <= SNOOZE_AFTER}
        await self.store.async_save({'alarms': [dict(a) for a in self.alarms], **({'rung': dict(self.rung)} if self.rung else {})})

    @callback
    def schedule(self, _now=None):
        """Ring what is due and wait for the next one."""
        if self.unschedule:
            self.unschedule()
            self.unschedule = None
        if self.closed:
            return
        now = self.now().timestamp()
        for alarm in list(self.alarms):  # a task may start, and take its alarm out, before the next one is looked at
            if alarm['at'] <= now and alarm['id'] not in self.tasks:
                self.tasks[alarm['id']] = self.hass.async_create_background_task(self.ring(alarm, alarm['at']), 'Echo Experience alarm')
        later = [a['at'] for a in self.alarms if a['at'] > now]
        if later:
            self.unschedule = async_track_point_in_utc_time(self.hass, self.schedule, dt_util.utc_from_timestamp(min(later)))

    # ---- going off --------------------------------------------------------------------------
    async def ring(self, alarm, at):
        """Kept in storage until it sounds, so a restart in between only makes it late. at is the time it is due for: one
        that rang together with another has gone on to its next before this starts."""
        device = alarm['device_id']
        name = clock_name(dt_util.as_local(dt_util.utc_from_timestamp(at)))
        warned = False

        def waiting():
            return any(a is alarm for a in self.alarms) and alarm['at'] == at

        try:
            while waiting():
                late = self.now().timestamp() - at
                if late > LATE_MAX:
                    _LOGGER.error('Echo Experience: the %s alarm never rang; its Echo could not be reached', name)
                    await self.report(alarm, name)
                    if waiting():
                        self.over([alarm])
                        await self.save()
                    break
                try:
                    async with self.locks.setdefault(device, asyncio.Lock()):
                        if not waiting():
                            break  # it rang together with another one for the same time
                        profile = self.runtime.profile_for_device(device)
                        if profile is None or match_identity(profile, device_id=device) is None:
                            raise ValueError('its Echo is not set up any more')
                        await self.runtime.start_alarm(profile, device, f'{name} alarm')
                        self.rung[device] = [self.now().timestamp(), *(alarm.get('of') or self.clock(alarm))]
                        self.heeded.pop(device, None)
                        _LOGGER.info('Echo Experience: the %s alarm rings on %s (%d s late)', name, profile['id'], late)
                        self.over([a for a in self.alarms if a['device_id'] == device and a['at'] // 60 == at // 60])
                except Exception as err:  # noqa: BLE001 - whatever is wrong now may be over in a few seconds
                    if not warned:
                        _LOGGER.warning('Echo Experience: the %s alarm cannot ring yet and is tried again: %s', name, err)
                        warned = True
                    await self.sleep(RETRY)
                else:
                    await self.save()
                    break
        finally:
            self.tasks.pop(alarm['id'], None)
            if alarm.get('days'):
                self.schedule()

    def over(self, alarms):
        """These have had their time: a repeating one goes on to its next, the others are gone."""
        for alarm in alarms:
            if alarm.get('days'):
                alarm['rang'] = label_date(self.local(alarm)).isoformat()
                self.advance(alarm)
        self.alarms = [a for a in self.alarms if a.get('days') or not any(a is o for o in alarms)]

    def advance(self, alarm):
        """On to the next day it repeats on, which can be one within the last hour that still can ring; days that are
        over need no skipping any more."""
        now = self.now()
        alarm['skip'] = [d for d in alarm.get('skip', ()) if d >= (now.date() - timedelta(days=1)).isoformat()]
        since = max(alarm['at'], now.timestamp() - LATE_MAX)
        alarm['at'] = next_repeat(alarm['days'], *alarm['clock'], datetime.fromtimestamp(since, now.tzinfo), alarm['skip']).timestamp()

    async def report(self, alarm, name):
        try:
            await self.hass.services.async_call('persistent_notification', 'create', {
                'title': 'An alarm did not ring', 'notification_id': f"echo_experience_alarm_{alarm['id']}",
                'message': f'The {name} alarm could not ring because its Echo could not be reached for an hour.'}, blocking=False)
        except Exception:  # noqa: BLE001 - the log already has it
            _LOGGER.debug('No notification for a missed alarm', exc_info=True)

    # ---- requests ---------------------------------------------------------------------------
    def mine(self, p):
        """This Echo's alarms still to come, soonest first, with any that waits for its Echo to come back."""
        return sorted((a for a in self.alarms if a['device_id'] in device_ids(p)), key=lambda a: a['at'])

    def local(self, alarm):
        return datetime.fromtimestamp(alarm['at'], self.now().tzinfo)

    def clock(self, alarm):
        at = self.local(alarm)
        return tuple(alarm['clock']) if alarm.get('days') else (at.hour, at.minute)

    def face(self, alarm):
        """Its next time as the clock it was set for: 1:30 rings at 2:30 on the night the clocks go forward."""
        hour, minute = self.clock(alarm)
        return self.local(alarm).replace(hour=hour, minute=minute)

    def on(self, alarm, day):
        """A repeating alarm's time on this day."""
        hour, minute = self.clock(alarm)
        ring = day + timedelta(days=1) if (hour, minute) == (0, 0) else day
        return datetime(ring.year, ring.month, ring.day, hour, minute, tzinfo=self.now().tzinfo)

    def told(self, alarm):
        """ "7 AM tomorrow" or "7 AM every weekday, except tomorrow"."""
        at, now = self.face(alarm), self.now()
        if not alarm.get('days'):
            return describe(at, now)
        off = [d for d in alarm.get('skip', ()) if date.fromisoformat(d) >= now.date()]
        without = f", except {spoken_list([self.day_name(date.fromisoformat(d)) for d in off])}" if off else ''
        return f"{clock_name(at)} {days_name(alarm['days'])}{without}"

    def day_name(self, day):
        return describe(datetime(day.year, day.month, day.day, 13, tzinfo=self.now().tzinfo), self.now()).removeprefix('1 PM ')

    def names(self, alarms):
        told = [self.told(a) for a in alarms]
        if any(', except' in t for t in told[:-1]):
            return ', and '.join(told)  # "..., except tomorrow, and 7 AM on Friday"
        return spoken_list(told)

    def reply(self, p, status, message):
        return {'status': status, 'message': message, 'alarms': [self.told(a) for a in self.mine(p)],
                'note': 'Answer with the message, unchanged.'}

    async def run(self, p, operation, said, origin, room=None):
        """Carry out one request; said is what `request` read. room is the name of the room when it is not the one that
        was asked."""
        if not self.ready or self.closed:
            raise ValueError('Alarms are not available right now.')
        where = f' in the {room}' if room else ''
        if operation == 'list':
            mine = self.mine(p)
            if not mine:
                return self.none(p, where)
            return self.reply(p, 'completed', f"There {'is an alarm' if len(mine) == 1 else f'are {len(mine)} alarms'} set{where} for {self.names(mine)}.")
        if operation == 'set':
            return await self.set(p, said, origin, where)
        if operation == 'snooze':
            return await self.snooze(p, said)
        if operation == 'move':
            return await self.move(p, said, where)
        if operation == 'skip':
            return await self.skip(p, said, where)
        return await self.cancel(p, said, operation == 'cancel_all', where)

    def none(self, p, where):
        return self.reply(p, 'completed', f"There are no alarms set{where or ' on this Echo'}.")

    async def change(self, add=(), remove=()):
        """Take these alarms in and out at once, or leave everything as it was when it cannot be saved."""
        add = list(add)
        single = [a for a in add if not a.get('days') and not a.get('snoozed')]
        gone = [a for a in self.alarms if any(a is r for r in remove) or not a.get('days') and not a.get('snoozed')
                and any((a['device_id'], a['at']) == (n['device_id'], n['at']) for n in single)]
        self.alarms = [a for a in self.alarms if not any(a is g for g in gone)] + add
        try:
            await self.save()
        except Exception:
            self.alarms = [a for a in self.alarms if not any(a is n for n in add)] + gone
            raise
        self.schedule()

    def new(self, device_id, at, **more):
        return {'id': f'{int(at)}-{time.time_ns():x}', 'device_id': device_id, 'at': at, **more}

    async def set(self, p, said, origin, where=''):
        if said is None or said.hour is None:
            raise ValueError(NO_TIME)
        target = self.runtime.timer_identity(p, origin)
        if not target:
            raise ValueError('No Echo in this room can ring.')
        alarm, mine = self.planned(said, target['device_id']), self.mine(p)
        there = f"There is already an alarm{where} for "
        if alarm.get('days'):
            same = [a for a in mine if a.get('days') and a['clock'] == alarm['clock']]
            if cover := next((a for a in same if set(a['days']) >= set(alarm['days'])), None):
                # A model asks for "Saturdays and Sundays" one day at a time; both were in the first.
                just = self.made[0] == cover['id'] and self.now().timestamp() - self.made[1] < 5
                return self.reply(p, 'completed', f"{f'Alarm set{where} for ' if just else there}{self.told(cover)}.")
            # One for some of these days, or a single one for the first of them, would only ring together with it.
            within = [a for a in same if set(a['days']) <= set(alarm['days'])]
            if skip := sorted({d for a in within for d in a.get('skip', ())}):
                alarm = self.planned(said, target['device_id'], skip)
            await self.change([alarm], within + [a for a in mine if not a.get('days') and not a.get('snoozed') and a['at'] == alarm['at']])
        else:
            at = self.local(alarm)
            for a in mine:
                if a['at'] == alarm['at'] and not a.get('snoozed') or a.get('days') and tuple(a['clock']) == (at.hour, at.minute) \
                        and self.rings_on(a, label_date(at)):
                    return self.reply(p, 'completed', f'{there}{self.told(a)}.')
            await self.change([alarm])
        self.made = alarm['id'], self.now().timestamp()
        return self.reply(p, 'completed', f"Alarm set{where} for {self.told(alarm)}.")

    def planned(self, said, device_id, skip=(), after=None):
        now = after or self.now()
        if not said.days:
            return self.new(device_id, next_time(said, now).timestamp())
        clock = [said.hour % 12 + (12 if daily_half(said) == 'pm' else 0), said.minute]
        return self.new(device_id, next_repeat(said.days, *clock, now, skip).timestamp(), days=list(said.days), clock=clock, skip=list(skip))

    async def quiet(self, p):
        """Silence an alarm that is sounding. True when one was. Raises ValueError when it goes on."""
        if ringing := self.runtime.ringing_timers(p):
            if not (ringing := [t for t in ringing if is_alarm(t.get('name'))]):
                raise ValueError('A timer is sounding. Say stop to silence it.')
            result = await self.runtime.dismiss(p, ringing)
            if result['status'] not in ('dismissed', 'not_ringing'):
                raise ValueError(SOUNDING)
            return result['status'] == 'dismissed'
        for _ in range(4):
            if not self.runtime.dot_ringing(p):
                return False
            await self.sleep(0.5)  # the wake word has only just silenced it
        raise ValueError(SOUNDING)

    async def snooze(self, p, minutes):
        now = self.now().timestamp()
        rang = max(((r[0], d, r[1:]) for d, r in self.rung.items() if d in device_ids(p) and now - r[0] <= SNOOZE_AFTER), default=None)
        if rang is None:
            raise ValueError(NO_SNOOZE)
        if not 1 <= minutes <= SNOOZE_MAX:
            raise ValueError('An alarm can be snoozed for up to two hours.')
        await self.quiet(p)
        alarm = self.new(rang[1], int(self.now().timestamp()) + minutes * 60, snoozed=True, of=rang[2])
        await self.change([alarm], [a for a in self.mine(p) if a.get('snoozed')])
        return self.reply(p, 'completed', f'Snoozed until {clock_name(self.local(alarm))}.')

    async def skip(self, p, said, where=''):
        mine = self.mine(p)
        if not mine:
            return self.none(p, where)
        if said is None or said.day == 'next':
            soonest = min(mine, key=lambda a: a['at'])
            chosen = [(soonest, label_date(self.local(soonest)) if soonest.get('days') else None)]
        else:
            chosen = self.chosen(mine, said)
        self.one_of(chosen, mine, 'skip', said)
        alarm, day = chosen[0]
        if not alarm.get('days'):
            return await self.cancel(p, said, False, where, [alarm])
        if day is None:
            day = label_date(self.local(alarm))
        return self.reply(p, 'completed', await self.leave_out(alarm, day))

    def since(self, alarm):
        """Where to look for its next times from: not before the one it waits for, which can be later than the clock alone
        would say (it rang this morning and was moved to tonight, from tomorrow on)."""
        now = self.now()
        return max(now, self.local(alarm) - timedelta(seconds=1))

    def without(self, alarm, *days):
        changed = {**alarm, 'skip': sorted({*alarm.get('skip', ()), *(d.isoformat() for d in days)})}
        # One that is due and waits for its Echo still rings, unless it is for one of these days.
        if alarm['at'] > self.now().timestamp() or label_date(self.local(alarm)) in days:
            changed['at'] = next_repeat(alarm['days'], *alarm['clock'], self.since(alarm), changed['skip']).timestamp()
        return changed

    async def leave_out(self, alarm, day, add=()):
        """This repeating alarm does not ring on that day."""
        changed = self.without(alarm, day)
        # Another one for the same time that day would still ring.
        others = [a for a in self.alarms if a is not alarm and a['device_id'] == alarm['device_id'] and a.get('days')
                  and a['clock'] == alarm['clock'] and self.rings_on(a, day)]
        await self.change([changed, *(self.without(a, day) for a in others), *add], [alarm, *others])
        clock = clock_name(self.face(alarm))
        again = f' It rings again at {describe(self.face(changed), self.now())}.' if changed['at'] != alarm['at'] else ''
        return f'The {clock} alarm will not ring {self.day_name(day)}.{again}'

    async def move(self, p, said, where=''):
        mine = [a for a in self.mine(p) if not a.get('snoozed')]
        if not mine:
            return self.none(p, where)
        chosen = self.chosen(mine, said.old) if said.old else [(a, None) for a in mine]
        self.one_of(chosen, mine, 'move', said.old)
        alarm, day = chosen[0]
        device, days, skip, now = alarm['device_id'], tuple(alarm.get('days', ())), alarm.get('skip', ()), self.now()
        at = self.on(alarm, day) if day else self.face(alarm)
        new = said.new and replace(said.new, half=nearest_half(said.new, at))
        if new and (new.days or not days and new.day is not None):
            add = self.planned(new, device, skip)
            await self.change([add], [alarm])
        elif days and (day or new and new.day is not None):
            # One day of a repeating alarm: that day is left out and gets an alarm of its own.
            named = new.day if new else None
            leave = day or self.rings_on(alarm, named)
            if named is not None:
                to = next_time(new, now)
                if day is None and leave != label_date(to):
                    leave = None  # it was left out already; next week's stays
            else:
                to = moved_time(new, at) if new else at + timedelta(minutes=said.shift)
            if to.timestamp() <= now.timestamp():
                raise ValueError('That time has already passed.')
            add = self.new(device, to.timestamp())
            if leave is None:
                await self.change([add])
                return self.reply(p, 'completed', f'Alarm{where} set for {self.told(add)}. The one for {self.told(alarm)} stays.')
            await self.leave_out(alarm, leave, [add])
        else:
            to = moved_time(new, at) if new else at + timedelta(minutes=said.shift)
            if days:
                over = (label_date(to) - label_date(at)).days  # 11:50 PM on Fridays, 20 minutes later, is Saturdays
                turned = tuple(sorted((d + over) % 7 for d in days))
                skip = [(date.fromisoformat(d) + timedelta(days=over)).isoformat() for d in skip]
                # One that rang this morning does not ring again an hour later because it was moved.
                after = datetime.combine(label_date(at), datetime.min.time(), now.tzinfo) \
                    if alarm.get('rang') == now.date().isoformat() and label_date(to) == label_date(at) and label_date(at) > now.date() else now
                add = self.planned(When(to.hour % 12 or 12, to.minute, 'pm' if to.hour >= 12 else 'am', days=turned), device, skip, max(after, now))
                add.update({'rang': alarm['rang']} if alarm.get('rang') else {})
            else:
                if to.timestamp() <= now.timestamp():
                    raise ValueError('That time has already passed.')
                add = self.new(device, to.timestamp())
            await self.change([add], [alarm])
        return self.reply(p, 'completed', f'Alarm{where} moved to {self.told(add)}.')

    async def cancel(self, p, said, every, where='', chosen=None):
        mine = self.mine(p)
        snoozed = [a for a in mine if a.get('snoozed')]
        if said is None and chosen is None:
            # While something sounds, "cancel the alarm" is about that and never about tomorrow's.
            sounding = f'The alarm{where} is sounding. Say stop there to silence it.' if where else SOUNDING
            if ringing := self.runtime.ringing_timers(p):
                result = await self.runtime.dismiss(p, ringing)
                if result['status'] not in ('dismissed', 'not_ringing'):
                    raise ValueError(sounding)
                if result['status'] == 'dismissed' and not (every and mine):
                    self.heed(p)
                    return self.reply(p, 'dismissed', STOPPED)
            elif self.runtime.dot_ringing(p):
                raise ValueError(sounding)
            if not every and not where and not snoozed and mine and self.heed(p):
                return self.reply(p, 'dismissed', f"The alarm has stopped. The {'one' if len(mine) == 1 else 'ones'} for {self.names(mine)} "
                                                  f"{'is' if len(mine) == 1 else 'are'} still set.")
        if not mine:
            return self.none(p, where)
        if chosen is None:
            chosen = mine
            if said is not None and said.day == 'snooze' or said is None and not every and snoozed:
                if not snoozed:
                    raise ValueError('No alarm is snoozed.')
                chosen = snoozed  # what was just put off, not tomorrow's
            elif said is not None:
                found = self.chosen(mine, said)
                if not every or not found:
                    self.one_of(found, mine, 'cancel', said)
                days = [(a, d) for a, d in found if d]
                whole = [a for a, d in found if not d]
                if len({(self.clock(a), d) for a, d in found}) == 1 and days:
                    return self.reply(p, 'completed', await self.leave_out(*found[0]))
                if days:
                    told = spoken_list([describe(self.on(a, d), self.now()) for a, d in days] + [self.told(a) for a in whole])
                    await self.change([self.without(a, d) for a, d in days], [a for a, _ in found])
                    return self.reply(p, 'completed', f'Cancelled the alarms{where} for {told}.')
                # What was put off from one of these goes with it.
                clocks = [self.clock(a) for a in whole]
                chosen = whole + [a for a in snoozed if said.day in (None, 'today') and tuple(a.get('of', ())) in clocks and not any(a is w for w in whole)]
            elif len(mine) > 1 and not every:
                raise ValueError(f'There are alarms for {self.names(mine)}. Say which one to cancel, or cancel all alarms.')
        told = self.names(chosen)
        await self.change((), chosen)
        return self.reply(p, 'completed', f"Cancelled the alarm{'s' if len(chosen) > 1 else ''}{where} for {told}.")

    def heed(self, p):
        """Whether an alarm rang here just now and "cancel" has not been said about it yet; after this it has."""
        now, found = self.now().timestamp(), False
        for device in device_ids(p):
            rang = self.rung.get(device)
            if rang and now - rang[0] <= JUST_RANG and self.heeded.get(device) != rang[0]:
                self.heeded[device], found = rang[0], True
        return found

    def one_of(self, chosen, mine, verb, said):
        if not chosen:
            asked = 'then' if said and said.hour is None else 'that time'
            raise ValueError(f"There is no alarm for {asked}. There {'is one' if len(mine) == 1 else 'are alarms'} for {self.names(mine)}.")
        if len({(self.clock(a), d) for a, d in chosen}) == 1 and chosen[0][1]:
            return  # two that ring together on the day that is meant: `leave_out` takes both
        if len(chosen) > 1:
            more = ', or cancel all alarms' if verb == 'cancel' else ''
            raise ValueError(f'There are alarms for {self.names([a for a, _ in chosen])}. Say which one to {verb}{more}.')

    def chosen(self, mine, said):
        """The alarms these words can mean, each with the day when only that day of a repeating alarm is meant."""
        if said.day == 'next':
            soonest = min(mine, key=lambda a: a['at'])
            return [(soonest, label_date(self.face(soonest)) if soonest.get('days') else None)]
        found = []
        for alarm in mine:
            days = tuple(alarm.get('days', ()))
            at = self.face(alarm)
            if not days:
                if not said.days and self.means(said, at):
                    found.append((alarm, None))
            elif said.days:
                if said.days == days and self.same_clock(said, at):
                    found.append((alarm, None))
            elif self.same_clock(said, at):
                if said.day is None:
                    found.append((alarm, None))
                elif day := self.rings_on(alarm, said.day):
                    found.append((alarm, day))
        # "The 7 AM alarm" is also the one that was put off at 7.
        return found or [(a, None) for a in mine if a.get('of') and said.hour is not None and said.day in (None, 'today') and not said.days
                         and self.same_clock(said, self.local(a).replace(hour=a['of'][0], minute=a['of'][1]))]

    def rings_on(self, alarm, day):
        """The date of a repeating alarm's next time on the day that was named, or None when it does not ring then."""
        today = self.now().date()
        named = day if isinstance(day, date) else today + timedelta(days=1) if day == 'tomorrow' else today if isinstance(day, str) else None
        skip = list(alarm.get('skip', ()))
        for _ in range(8):
            at = next_repeat(alarm['days'], *alarm['clock'], self.since(alarm), skip)
            found = label_date(at)
            if named is None and (found - today).days > 7:
                return None  # that day is left out already, and next week's was not meant
            if found == named or named is None and found.weekday() == day:
                return found
            skip.append(found.isoformat())
        return None

    def same_clock(self, said, at):
        return (said.hour is None or (said.hour % 12, said.minute) == (at.hour % 12, at.minute)) and (
            not said.half or said.half == ('pm' if at.hour >= 12 else 'am'))

    def means(self, said, at):
        """Whether a spoken time is this alarm's: the clock, the half of the day if said, and the day if said."""
        at = at.replace(second=0, microsecond=0)
        if not self.same_clock(said, at):
            return False
        if said.day is None:
            return True
        try:
            return next_time(replace(said, hour=at.hour % 12 or 12, minute=at.minute, half='pm' if at.hour >= 12 else 'am'), self.now()) == at
        except ValueError:
            return False
