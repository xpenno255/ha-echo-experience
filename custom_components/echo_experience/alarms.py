"""Alarms: an Echo rings at a time of day.

Home Assistant's voice timers only know lengths, and a timer running all night would keep its countdown on a screen and
answer to "cancel the timer". So an alarm is kept here, in storage, and only at its time is a one second timer
started on its Echo. From there it is a finished timer like any other: the Echo's own sound, and the same "stop".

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
ONE_DAY = 'Alarms here ring once, not every day. Say one day, like set an alarm for 7 AM tomorrow.'
OTHER_ROOM = 'An alarm rings on the Echo you ask, so set it from that room.'
SOUNDING = 'The alarm is sounding. Say stop to silence it.'
STOPPED = 'Alarm stopped.'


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
CANCEL = re.compile(r'(?:cancel|delete|remove|clear|get rid of|turn off|switch off)(?: (?:all of|all|both))?(?: (.+?))? alarms?(?: (.+))?')
LIST = re.compile(
    r'(?:what|which|how many) alarms? (?:do i have|have i got|are set|are there|is set)(?: set)?(?: here| in here)?|'
    r'(?:do i have|have i got|are there|is there) (?:any )?alarms?(?: set)?(?: here| in here)?|'
    r'(?:what time|when)(?: is)?(?: next)? alarm(?: is)?(?: set)?(?: for)?|'
    r'(?:what time|when) is alarm set for|(?:what|what is) next alarm|(?:list|tell me)(?: about)?(?: all)? alarms?')
REPEATS = re.compile(rf'\b(?:every|each|daily|repeat(?:ing)?|recurring|weekly|weekdays?|weekends?|(?:{"|".join(DAYS)})s)\b')


def repeats(words):
    """Whether these words (from `plain`) ask for more than one day."""
    return bool(REPEATS.search(words)) or len(set(re.findall('|'.join(DAYS), words))) > 1


def request(text):
    """(operation, When or None) of a whole request about alarms, else None. Raises ValueError with what to tell the
    user for a repeating alarm. Cancelling "all" or "alarms" gives the operation 'cancel_all'."""
    words = plain(text)
    words = re.sub(r'^(?:alexa )?(?:ok |okay )?(?:(?:could|can|would|will) you )?(?:please )?', '', words)
    words = words.removesuffix(' please')
    if LIST.fullmatch(words):
        return 'list', None
    if m := CANCEL.fullmatch(words):
        told = ' '.join(filter(None, m.groups()))
        if not told:
            return ('cancel_all' if cancels_all(words) else 'cancel'), None
        found = when(told) or only_day(re.sub(r'^(?:for|on) ', '', told))
        return ('cancel', found) if found else None
    waking = WAKE.fullmatch(words)
    m = waking or SET.fullmatch(words) or SET_FIRST.fullmatch(words)
    if not m:
        return None
    if repeats(words):
        raise ValueError(ONE_DAY)
    found = when(' '.join(filter(None, m.groups())))
    return ('set', replace(found, waking=bool(waking))) if found else None


def states_a_time(text):
    return bool(re.search(r'\d|\b(?:midnight|midday|noon)\b', plain(text)))


def cancels_all(text):
    return bool(re.search(r'\ball\b|\bboth\b|\balarms\b', plain(text)))


def from_model(args, said):
    """The model's own time and day as a When, or None without a time. It gives the 24 hour clock."""
    if not (clock := str(args.get('time') or '').strip()):
        return None
    found = when(plain(clock))
    if found is None or found.day is not None:
        raise ValueError(NO_TIME)
    if found.half is None:
        found = replace(found, half='pm' if found.hour == 12 else 'am')
    day = plain(str(args.get('day') or ''))
    if day in ('', 'none', 'null'):
        return found
    if m := re.fullmatch(r'(\d{4}) (\d{2}) (\d{2})', day):
        try:
            return replace(found, day=date(*map(int, m.groups())))
        except ValueError as err:
            raise ValueError(NO_TIME) from err
    if not (m := DAY.fullmatch(day)):
        raise ValueError('Say today, tomorrow or a day of the week for the alarm.')
    # "Today" is what a model fills in when no day was said; the next time the clock shows it is meant then.
    if m[2] == 'today' and 'today' not in plain(said):
        return found
    return replace(found, day=DAYS.index(m[1]) if m[1] else m[2] or m[3])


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
    """Every Echo's alarms: {'id', 'device_id' (the voice device that rings), 'at' (a timestamp)}."""

    def __init__(self, hass, runtime, store=None, now=None, sleep=asyncio.sleep):
        self.hass, self.runtime, self.sleep = hass, runtime, sleep
        self.store = store if store is not None else Store(hass, 1, STORE_KEY)
        self.now = now or dt_util.now
        self.alarms = []
        self.tasks = {}
        self.unschedule = None
        self.ready = self.closed = False

    # ---- lifecycle --------------------------------------------------------------------------
    async def async_start(self):
        saved = ((await self.store.async_load()) or {}).get('alarms') or []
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
        await self.store.async_save({'alarms': [dict(a) for a in self.alarms]})

    @callback
    def schedule(self, _now=None):
        """Ring what is due and wait for the next one."""
        if self.unschedule:
            self.unschedule()
            self.unschedule = None
        if self.closed:
            return
        now = self.now().timestamp()
        for alarm in self.alarms:
            if alarm['at'] <= now and alarm['id'] not in self.tasks:
                self.tasks[alarm['id']] = self.hass.async_create_background_task(self.ring(alarm), 'Echo Experience alarm')
        later = [a['at'] for a in self.alarms if a['at'] > now]
        if later:
            self.unschedule = async_track_point_in_utc_time(self.hass, self.schedule, dt_util.utc_from_timestamp(min(later)))

    # ---- going off --------------------------------------------------------------------------
    async def ring(self, alarm):
        """Kept in storage until it sounds, so a restart in between only makes it late."""
        name = clock_name(dt_util.as_local(dt_util.utc_from_timestamp(alarm['at'])))
        warned = False
        try:
            while alarm in self.alarms:
                late = self.now().timestamp() - alarm['at']
                if late > LATE_MAX:
                    _LOGGER.error('Echo Experience: the %s alarm never rang; its Echo could not be reached', name)
                    await self.report(alarm, name)
                    break
                try:
                    profile = self.runtime.profile_for_device(alarm['device_id'])
                    if profile is None or match_identity(profile, device_id=alarm['device_id']) is None:
                        raise ValueError('its Echo is not set up any more')
                    await self.runtime.start_alarm(profile, alarm['device_id'], f'{name} alarm')
                    _LOGGER.info('Echo Experience: the %s alarm rings on %s (%d s late)', name, profile['id'], late)
                    break
                except Exception as err:  # noqa: BLE001 - whatever is wrong now may be over in a few seconds
                    if not warned:
                        _LOGGER.warning('Echo Experience: the %s alarm cannot ring yet and is tried again: %s', name, err)
                        warned = True
                await self.sleep(RETRY)
            if alarm in self.alarms:
                self.alarms.remove(alarm)
                await self.save()
        finally:
            self.tasks.pop(alarm['id'], None)

    async def report(self, alarm, name):
        try:
            await self.hass.services.async_call('persistent_notification', 'create', {
                'title': 'An alarm did not ring', 'notification_id': f"echo_experience_alarm_{alarm['id']}",
                'message': f'The {name} alarm could not ring because its Echo could not be reached for an hour.'}, blocking=False)
        except Exception:  # noqa: BLE001 - the log already has it
            _LOGGER.debug('No notification for a missed alarm', exc_info=True)

    # ---- requests ---------------------------------------------------------------------------
    def mine(self, p):
        """This Echo's alarms still to come, soonest first."""
        now = self.now().timestamp()
        return sorted((a for a in self.alarms if a['device_id'] in device_ids(p) and a['at'] > now), key=lambda a: a['at'])

    def local(self, alarm):
        return datetime.fromtimestamp(alarm['at'], self.now().tzinfo)

    def names(self, alarms):
        now = self.now()
        return spoken_list([describe(self.local(a), now) for a in alarms])

    def reply(self, p, status, message):
        now = self.now()
        return {'status': status, 'message': message, 'alarms': [describe(self.local(a), now) for a in self.mine(p)],
                'note': 'Answer with the message, unchanged.'}

    async def run(self, p, operation, said, origin):
        """Carry out one request; `said` is a When or None."""
        if not self.ready or self.closed:
            raise ValueError('Alarms are not available right now.')
        if operation == 'list':
            mine = self.mine(p)
            if not mine:
                return self.reply(p, 'completed', 'There are no alarms set on this Echo.')
            return self.reply(p, 'completed', f"There {'is an alarm' if len(mine) == 1 else f'are {len(mine)} alarms'} set for {self.names(mine)}.")
        if operation == 'set':
            return await self.set(p, said, origin)
        return await self.cancel(p, said, operation == 'cancel_all')

    async def set(self, p, said, origin):
        if said is None:
            raise ValueError(NO_TIME)
        now = self.now()
        at = next_time(said, now)
        target = self.runtime.timer_identity(p, origin)
        if not target:
            raise ValueError('No Echo in this room can ring.')
        told = describe(at, now)
        stamp = at.timestamp()
        if any(a['at'] == stamp for a in self.mine(p)):
            return self.reply(p, 'completed', f'There is already an alarm for {told}.')
        alarm = {'id': f'{int(stamp)}-{time.time_ns():x}', 'device_id': target['device_id'], 'at': stamp}
        self.alarms.append(alarm)
        try:
            await self.save()
        except Exception:
            self.alarms.remove(alarm)
            raise
        self.schedule()
        return self.reply(p, 'completed', f'Alarm set for {told}.')

    async def cancel(self, p, said, every):
        if said is None:
            # While something sounds, "cancel the alarm" is about that and never about tomorrow's.
            if ringing := self.runtime.ringing_timers(p):
                result = await self.runtime.dismiss(p, ringing)
                if result['status'] == 'dismissed':
                    return self.reply(p, 'dismissed', STOPPED)
                if result['status'] != 'not_ringing':
                    raise ValueError(SOUNDING)
            elif self.runtime.dot_ringing(p):
                raise ValueError(SOUNDING)
        mine = self.mine(p)
        if not mine:
            return self.reply(p, 'completed', 'There are no alarms set on this Echo.')
        chosen = mine
        if said is not None:
            chosen = [a for a in mine if self.means(said, self.local(a))]
            if not chosen:
                raise ValueError(f"There is no alarm for {'then' if said.hour is None else 'that time'}. There {'is one' if len(mine) == 1 else 'are alarms'} for {self.names(mine)}.")
        if len(chosen) > 1 and not every:
            raise ValueError(f'There are alarms for {self.names(chosen)}. Say which one to cancel, or cancel all alarms.')
        told = self.names(chosen)
        kept, self.alarms = self.alarms, [a for a in self.alarms if a not in chosen]
        try:
            await self.save()
        except Exception:
            self.alarms = kept
            raise
        self.schedule()
        return self.reply(p, 'completed', f"Cancelled the alarm{'s' if len(chosen) > 1 else ''} for {told}.")

    def means(self, said, at):
        """Whether a spoken time is this alarm's: the clock, the half of the day if said, and the day if said."""
        if said.hour is None:
            said = replace(said, hour=at.hour % 12 or 12, minute=at.minute)
        if (said.hour % 12, said.minute) != (at.hour % 12, at.minute):
            return False
        if said.half and said.half != ('pm' if at.hour >= 12 else 'am'):
            return False
        if said.day is None:
            return True
        half = 'pm' if at.hour >= 12 else 'am'
        try:
            return next_time(replace(said, half=half), self.now()) == at
        except ValueError:
            return False
