"""Cooking from a HomeGuide recipe: open it, go through its pages and steps, ask for an amount, cook for more people.

The recipe that is open belongs to the room, so any Echo there can go on with it, and the room's screen shows it. With
a screen the recipe is there to be read: moving through it is quiet, and it is read out only when that is asked for.
Without one the steps are spoken. What is said is taken from the recipe as it is saved. The language model is only for
questions about it.
"""
import asyncio
from dataclasses import dataclass, field, replace
import difflib
import logging
import re
import time

import aiohttp

from .core import NUMBER_ONES, NUMBER_TENS, sending

_LOGGER = logging.getLogger(__name__)
GUIDE = 'homeguide'
WAIT = 5
# A recipe that nobody has touched for this long is over; the screen is kept bright for it a shorter time.
OPEN_FOR = 4 * 3600
BRIGHT_FOR = 90 * 60
MOST_NAMED = 8
SAID_OF_NOTES = 600
OPERATIONS = ('open', 'list', 'read', 'ingredients', 'amount', 'next', 'previous', 'repeat', 'first', 'last', 'step', 'servings', 'times', 'heat', 'notes', 'timer', 'show', 'overview', 'method', 'where', 'scroll', 'back', 'close')
# Answered in words, over the recipe that stays on the screen.
QUESTIONS = {'amount', 'needs', 'heat', 'times'}

UNREACHABLE = "I can't reach HomeGuide just now."
TOO_OLD = 'HomeGuide needs its recipe update first.'
NONE_OPEN = 'No recipe is open. Say open, and the name of the recipe.'
NO_NAME = 'Say open, and the name of the recipe.'
NO_TIME = "This step doesn't say how long. Say it yourself, like set a timer for ten minutes."
FINISHED = 'That was the last step.'
DONE = 'OK.'  # heard as a short sound


class NotDone(ValueError):
    """What to say when it cannot be done. soft: it may not have been about a saved recipe at all."""

    def __init__(self, said, soft=False):
        super().__init__(said)
        self.soft = soft


@dataclass
class Cooking:
    recipe: dict
    step: int = 0  # 0 is before the first
    used: float = field(default_factory=time.time)
    parent: 'Cooking | None' = None  # the recipe this one is a part of, at the step it was left
    page: str = 'overview'  # the page the screen was last sent to

    @property
    def steps(self):
        return self.recipe['steps']


@dataclass(frozen=True)
class Ask:
    """sure: the words can only be about a recipe. Otherwise it is left to the model when there is no such recipe."""
    operation: str
    name: str = ''
    number: float | None = None
    sure: bool = True
    aloud: bool = False  # asked to be read out, also where there is a screen


# ---- what was said ----

ALOUD = re.compile(r"\b(?:read|say|tell|repeat|speak|aloud|out loud|what was that)\b")

_WORDS = '|'.join((*NUMBER_TENS, *NUMBER_ONES))
_N = rf'(?:\d{{1,3}}|(?:{_WORDS})(?:[ -](?:{_WORDS}))?)'
_ORDINALS = {w: n for n, w in enumerate('first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth'.split(), 1)}
_NTH = '|'.join(_ORDINALS)
_LEAD = r"(?:alexa,? )?(?:(?:ok|okay|right|so|now|and),? )?(?:(?:can|could|would|will) you )?(?:please )?"
_THE = r'(?:the |my |our |this |that )?'
_FOOD = r"(?!(?:it|that|this|them|the (?:tv|lights?|music|timer|heating)|sure|a (?:list|note|call))\b)(?P<name>[\w' &,-]{3,60}?)"


def _name(title):
    """The name of a dish as it is said: without "(Award Winning!)"."""
    return say(re.sub(r'\s*\([^)]*\)', '', title) or title).rstrip('. ')


def _any(*forms):
    return [re.compile(_LEAD + f) for f in forms]


_SEE = r"(?:(?:show|give)(?: me)?|open|see|(?:let me|let's|lets|can i|could i|can we|i want to|i'd like to) (?:see|look at|have a look at)|(?:bring|pull) up|go (?:back )?to|back to)"
# Said at any time.
OPEN = _any(
    rf"(?:open|start|load|bring up|pull up|get|find|show(?: me)?|read(?: me)?|give me|tell me|what's|what is) (?:up )?(?P<whose>the |my |our |a |an )?recipe (?:for |called )(?:the |a |an |some )?(?P<name>.+?)(?: again)?",
    rf"(?:open|start|load|bring up|pull up|get|find|show(?: me)?|read(?: me)?|give me|tell me|what's|what is|cook|make|(?:swap|switch|change|go) to) (?:up )?(?P<whose>the |my |our |a |an )?(?P<name>(?!next |last |current |whole |same )[\w' &,-]+?) recipes?(?: again| up| on the (?:screen|show))?",
)
MAKE = _any(
    rf"(?:let's|lets|let us|i'm|i am|we're|we are|i want to|we want to|i'd like to|i'm going to|we're going to) (?:make|making|cook|cooking|bake|baking) (?:the |my |our |a |an |some )?{_FOOD}(?: (?:tonight|today|now|for (?:dinner|tea|lunch|breakfast|supper)))?",
    rf"how (?:do|would) (?:i|we|you) (?:make|cook|bake) (?:the |my |our |a |an |some )?{_FOOD}",
)
LIST = _any(
    rf"(?:list|show(?: me)?|open|read(?: me)?|find|tell me) (?:all )?(?:of )?(?:the |my |our )?recipes(?: (?:with|for|using|that (?:use|have|need)) (?P<name>.+))?",
    rf"(?:what|which) recipes (?:do (?:i|we) have|have (?:i|we) got|are there|are saved|are in (?:there|homeguide|home guide))(?: (?:with|for|using|that (?:use|have|need)) (?P<name>.+))?",
    rf"(?:what|which) recipes (?:use|have|need|contain|with) (?P<name>.+)",
    rf"(?:do (?:i|we) have|have (?:i|we) got) (?:any |a )?recipes? (?:with|for|using|that uses?) (?P<name>.+)",
)
# Said while a recipe is open.
_STEP = r'(?:step|instruction|bit|part|one)'
COOKING = [(op, form) for op, forms in (
    ('next', _any(
        rf"(?:(?:go|move|skip|on) (?:on )?(?:to )?|read(?: me| out| out loud)* |give me |tell me |what's |what is |say |do )?{_THE}next {_STEP}(?: out| to me| aloud| out loud)*",
        r"(?:what's next|what is next|what do (?:i|we) do (?:next|now|after (?:that|this))|what next|what now|then what|and then|(?:carry on|continue|go on) with the recipe)",
        rf"(?:i'm |i am |we're |that's |i've )?(?:done|finished|ready)(?: with)?(?: (?:that|this)(?: {_STEP})?)?")),
    ('previous', _any(
        rf"(?:go |take me |move )?back (?:a|one|to the (?:last|previous)) {_STEP}",
        rf"(?:(?:go |back )*(?:to )?|read(?: me)? |repeat |what was |what's )?{_THE}previous {_STEP}",
        rf"what was {_THE}last {_STEP}")),
    ('last', _any(rf"(?:(?:go|skip|jump) to |read(?: me)? |what's |what is )?{_THE}(?:last|final) step")),
    ('repeat', _any(
        rf"(?:repeat|read(?: me| out)?|say) (?:(?:that|this|the)(?: (?:current )?{_STEP})?|it)(?: (?:again|out))*",
        r"what was that(?: again)?")),
    ('where', _any(
        rf"(?:what|which) step (?:am i|are we|is this|is it)(?: on| at)?(?: now)?", r"(?:where was i|where were we|where are we|where am i)(?: up to)?(?: in the recipe)?",
        rf"(?:show(?: me)? |what's |what is )(?:this|the current|my) step(?: again)?")),
    ('repeat', _any(r"read(?: me| out)* (?:the |all the )?(?:steps?|method|instructions|directions)(?: (?:out|again))*")),
    ('method', _any(rf"{_SEE} (?:the |all the |all of the )?(?:cooking )?(?:method|steps|instructions|directions)(?: page)?|(?:the )?(?:method|instructions)")),
    ('overview', _any(rf"{_SEE} (?:the )?(?:recipe )?(?:overview|summary|details|first page|front page|picture|photo)(?: page| of (?:it|the recipe))?|overview")),
    ('scroll', _any(r"(?:scroll|page) (?:the (?:recipe|page|screen) )?(?P<way>down|up)(?: (?:a bit|a little|please|more|again|the (?:page|recipe|screen)))*", r"scroll(?: the (?:recipe|page))?")),
    ('first', _any(
        r"(?:start|begin)(?: the recipe| cooking| again)?(?: (?:from|at) the (?:start|beginning|top))?(?: again)?|start over",
        rf"(?:let's|lets) (?:start|begin|get started|go|cook|get cooking)(?: the recipe| cooking)?")),
    ('step', _any(
        rf"(?:(?:go|skip|jump|move|back)(?: back)? to |read(?: me| out| out loud)* |show(?: me)? |what's |what is |start (?:at|from) )?{_THE}step (?:number )?(?P<n>{_N}|to|too|for)(?: again| out| to me| aloud| out loud)*",
        rf"what does step (?:number )?(?P<n>{_N}|to|too|for) say(?: again)?",
        rf"(?:(?:go|skip|jump|move|back)(?: back)? to |read(?: me| out| out loud)* |show(?: me)? |what's |what is |start (?:at|from) )?{_THE}(?P<n>{_NTH}) step(?: again| out| to me| aloud| out loud)*")),
    ('ingredients', _any(
        rf"{_SEE} (?:the |all the |all of the |my )?ingredients(?: (?:list|page|again))?",
        r"(?:read|list|show|tell|give|say)(?: me| out)*(?: all)?(?: of)? (?:the |my )?ingredients(?: (?:list|again|out|for (?:it|this|the recipe)))*",
        r"what(?:'s| is| are) (?:in (?:it|this|the recipe)|(?:the |all the )?ingredients(?: again| for (?:it|this|the recipe))?)",
        r"what (?:ingredients )?do (?:i|we) need(?: for (?:it|this|the recipe))?|ingredients")),
    ('times', _any(
        r"how long (?:does|will|do|is) (?:it|this|that|the recipe|the whole thing)(?: all)?(?: take| going to take| for)?(?: to (?:cook|make|prepare|do))?(?: in total)?",
        r"how many (?:people |servings |portions )?(?:does (?:it|this|the recipe) (?:serve|feed|make|do)|is (?:it|this|the recipe) for)")),
    ('timer', _any(
        rf"(?:set|start|put on|begin) (?:a |the |me a )?timer(?: for (?:(?:this|that|the current|the) {_STEP}|this|that|it))",
        rf"time (?:this|that)(?: {_STEP})?", r"(?:set|start) (?:a|the) timer")),
    ('show', _any(r"(?:show(?: me)?|open|go back to|back to|go to|return to) (?:the |my |this )?recipe(?: again| on the (?:screen|show))?")),
    ('close', _any(
        r"(?:close|exit|leave|end|finish|stop|hide|put away|cancel|quit) (?:the |this |my )?(?:recipe|cooking|cookbook|cook book)",
        r"(?:i'm|i am|we're|we are|i've|we've) (?:all )?(?:done|finished) (?:with (?:the recipe|cooking|it all)|cooking|the recipe)")),
) for form in forms]
_SHOULD = r"(?: (?:(?:do|should|does|must) (?:i|we|it|the (?:oven|hob|pan|heat)|this(?: step)?)(?: (?:need|have|use|set|be|cook|bake))*(?: (?:it|this|the (?:oven|hob|pan)))?(?: (?:to|at|on|on for this|for this))?(?: be)?|(?:for|of) (?:it|this|that|the (?:oven|hob|recipe|step)|this step)|to (?:cook|bake|set|use)(?: (?:it|this|the oven))?(?: (?:at|on|to))?|again|is the (?:oven|hob)(?: (?:meant to be|on|at|set to))?))"
HEAT = _any(
    rf"(?:what(?:'s| is)?|which) (?:the )?(?:(?:oven|cooking|hob|pan|baking) (?:temperature|heat|temp|setting)|gas mark)(?: is it)?{_SHOULD}*",
    rf"(?:what(?:'s| is)?|which) (?:the )?(?:temperature|heat|temp)(?: setting)?{_SHOULD}+",
    r"how (?:hot|high) (?:should|does|do|is|must) (?:(?:the|my) (?:oven|hob|pan|heat)|it|this)(?: (?:need|have|meant))*(?: to)?(?: be)?(?: for (?:this|it|this (?:step|bit)))?",
)
BACK = _any(r"(?:go |take me |switch )?back to the (?:main|first|other|previous|big) (?:recipe|one)", r"(?:go |take me |switch )?back to (?:the |my |our )?(?P<name>(?!step|start|beginning|top|recipe|music|last|previous|original|normal)[\w' &,-]+?)(?: recipe)?")
NOTES = _any(
    rf"{_SEE} (?:the |my )?(?:recipe |cook's )?(?:notes|tips)(?: page| again)?",
    r"(?:read|show|tell|give|say)(?: me| out)*(?: all)? (?:the |my )?(?:recipe |cook's )?(?:notes?|tips?)(?: (?:out|again|for (?:it|this|the recipe)|(?:number )?(?P<n>\d{1,2}|one|two|to|too|three|four|for|five|six|seven|eight|nine|ten)))?",
    r"(?:what(?:'s| is| are| do| does)?|what's in) (?:the |that )?(?:recipe |cook's )?(?:notes?|tips?)(?: (?:number )?(?P<n>\d{1,2}|one|two|to|too|three|four|for|five|six|seven|eight|nine|ten))?(?: (?:say|says))?(?: again)?",
    r"(?:are there|does it have|do we have|have we got|any) (?:any )?(?:notes|tips)(?: (?:for|in|on|with) (?:it|this|the recipe))?", r"(?:recipe )?notes?(?: (?:number )?(?P<n>\d{1,2}|one|two|to|too|three|four|for|five|six|seven|eight|nine|ten))?",
)
LINKED = _any(rf"(?:open|show(?: me)?|start|go to|bring up) (?:the |that )?(?:linked|other|sub|extra) recipe")
_FOR_IT = r"(?: (?:do (?:i|we|you) (?:need|want|use|put in|add)|does (?:it|the recipe|this) (?:need|use|say|want)|goes in|go in|is needed|are needed|is (?:there |in )?(?:it|this)|(?:is|are) in (?:it|this|there|the recipe)|should i (?:use|add|put in)|in (?:it|this|the recipe)|for (?:it|this|the recipe)|again))"
AMOUNT = _any(rf"(?:how (?:much|many)|what (?:amount|quantity|weight) of) (?P<name>[\w' -]+?)(?P<sure>{_FOR_IT}*)")
NEEDS = _any(r"do (?:i|we) need (?:any |some |a |an )?(?P<name>[\w' -]+)", r"(?:does (?:it|this|the recipe) (?:have|need|use|contain)|is there|are there) (?:any |some |a |an )?(?P<name>[\w' -]+?)(?: in (?:it|this|the recipe))?")
_WHAT = r'(?:it|this|that|the recipe|the servings?|the amounts?|the ingredients?|everything)'
_PEOPLE = r'(?: (?:people|persons|servings?|portions?|of us|adults|guests))'
SERVINGS = _any(
    rf"(?:make|change|scale|adjust|do|set|cook|increase|reduce) {_WHAT}(?: up| down)? (?:for|to serve|to feed|so (?:it|that it|this) (?:serves|feeds|does|is enough for)|serve|feed) (?P<n>{_N}){_PEOPLE}?",
    rf"(?:make|change|scale|adjust|do|set|increase|reduce) {_WHAT}(?: up| down)? to (?P<n>{_N}){_PEOPLE}",
    rf"(?:make|change|scale|adjust|set) the (?:servings?|recipe) (?:up |down )?(?:to|for) (?P<n>{_N})",
    rf"(?:i'm|i am|we're|we are) (?:cooking|making (?:it|this)) for (?P<n>{_N}){_PEOPLE}?",
    rf"(?:for|serve|servings?|make) (?P<n>{_N}){_PEOPLE}", rf"(?:there are|there's|there will be|we are|we're) (?P<n>{_N}){_PEOPLE}",
)
TIMES_AS = _any(
    rf"(?P<how>double|triple|halve|half)(?: {_WHAT})?",
    rf"(?:make|do|cook|use) (?P<how>double|triple|twice|half) (?:the (?:recipe|amount|amounts|quantity|quantities)|as much|{_WHAT})?",
    rf"(?:make|do) {_WHAT} (?P<how>double|triple)",
)
AS_WRITTEN = _any(r"(?:reset|undo|put back) the (?:servings?|amounts?)|(?:go )?back to the (?:original|normal) (?:servings?|amounts?|recipe)|(?:the )?original (?:amounts?|servings?)")
_FACTOR = {'double': 2.0, 'twice': 2.0, 'triple': 3.0, 'halve': 0.5, 'half': 0.5}
# Not something to weigh out, although "how much" and "how many" ask for it.
NOT_FOOD = re.compile(r"\b(?:time|times|left|longer|steps?|minutes?|hours?|days?|weeks?|calories|people|servings?|portions?|timers?|alarms?|recipes?|money|it|this|that|battery|power|energy|solar|is|are|does|do)\b")


def plain(text):
    text = ' '.join((text or '').casefold().replace('\u2019', "'").split()).rstrip(' .!?,')
    return re.sub(r"(?:,? (?:please|now|thanks|thank you|then|alexa))+$", '', text)


def whole(text):
    """A number in digits or words, or None."""
    text = (text or '').replace('-', ' ').strip()
    if text.isdigit():
        return int(text)
    if text in _ORDINALS:
        return _ORDINALS[text]
    total = 0
    for word in text.split():
        if word in NUMBER_TENS:
            total += NUMBER_TENS[word]
        elif word in NUMBER_ONES:
            total += NUMBER_ONES[word]
        else:
            return None
    return total or None


def request(text, cooking=False, music=False):
    """An Ask for a whole request, or None. cooking: a recipe is open here. music: "next" alone is for the music."""
    said = plain(text)
    if not said:
        return None
    if cooking:
        if said in ('next', 'go back', 'back', 'previous') and not music:
            return Ask('next' if said == 'next' else 'previous')
        if any(f.fullmatch(said) for f in AS_WRITTEN):
            return Ask('servings', number=0)
        for form in SERVINGS:
            if m := form.fullmatch(said):
                n = whole(m['n'])
                return Ask('servings', number=n) if n else None
        for form in TIMES_AS:
            if m := form.fullmatch(said):
                return Ask('servings', name=m['how'], number=_FACTOR[m['how']])
        for operation, form in COOKING:
            if m := form.fullmatch(said):
                n = None
                if operation == 'step' and (n := {'to': 2, 'too': 2, 'for': 4}.get(m['n']) or whole(m['n'])) is None:
                    return None
                if operation == 'scroll':
                    n = -1 if m.groupdict().get('way') == 'up' else 1
                return Ask(operation, number=n)
        if any(f.fullmatch(said) for f in HEAT):
            return Ask('heat', name='oven' if re.search(r'\b(?:oven|baking|bake|gas)\b', said) else 'hob' if re.search(r'\b(?:hob|pan)\b', said) else '')
        for form in NOTES:
            if m := form.fullmatch(said):
                n = m.groupdict().get('n')
                return Ask('notes', number={'to': 2, 'too': 2, 'for': 4}.get(n) or whole(n) if n else None)
        if any(f.fullmatch(said) for f in LINKED):
            return Ask('open')
        for form in BACK:
            if m := form.fullmatch(said):
                return Ask('back', name := (m.groupdict().get('name') or '').strip(), sure=not name)
        for form in AMOUNT:
            if (m := form.fullmatch(said)) and not NOT_FOOD.search(m['name']):
                return Ask('amount', m['name'], sure=bool(m['sure']))
        for form in NEEDS:
            if (m := form.fullmatch(said)) and not NOT_FOOD.search(m['name']):
                return Ask('needs', m['name'], sure=False)
    for form in LIST:
        if m := form.fullmatch(said):
            return Ask('list', (m.groupdict().get('name') or '').strip())
    if not cooking and re.fullmatch(_LEAD + r"(?:open|show(?: me)?|start) (?:a |the |my )?recipe", said):
        return Ask('show')
    for form in OPEN:
        if m := form.fullmatch(said):
            # "Find a recipe for pancakes" may be for the internet; "open my pancake recipe" is not.
            verb = said.removeprefix('alexa').lstrip(' ,')
            sure = m['whose'] in ('my ', 'our ') or verb.startswith(('open', 'load', 'start', 'bring up', 'pull up')) or m['whose'] == 'the ' and 'show' in verb[:20]
            return Ask('open', m['name'].strip(' ,'), sure=sure)
    for form in MAKE:
        if m := form.fullmatch(said):
            return Ask('open', m['name'].strip(' ,'), number=1, sure=False)  # number: only when it is clearly this dish
    return None


# ---- how it is said ----

_GLYPHS = {'¼': (1, 4), '½': (1, 2), '¾': (3, 4), '⅓': (1, 3), '⅔': (2, 3), '⅛': (1, 8), '⅜': (3, 8), '⅝': (5, 8), '⅞': (7, 8)}
_G = ''.join(_GLYPHS)
_PART = {'½': 'half', '¼': 'a quarter', '¾': 'three quarters', '⅓': 'a third', '⅔': 'two thirds', '⅛': 'an eighth', '⅜': 'three eighths', '⅝': 'five eighths', '⅞': 'seven eighths'}
_SPELL = {'g': 'gram', 'gm': 'gram', 'kg': 'kilo', 'mg': 'milligram', 'ml': 'millilitre', 'cl': 'centilitre', 'l': 'litre', 'tsp': 'teaspoon', 'tsps': 'teaspoon', 'tbsp': 'tablespoon',
          'tbsps': 'tablespoon', 'tbs': 'tablespoon', 'dsp': 'dessertspoon', 'oz': 'ounce', 'lb': 'pound', 'lbs': 'pound', 'cm': 'centimetre', 'mm': 'millimetre',
          'min': 'minute', 'mins': 'minute', 'hr': 'hour', 'hrs': 'hour', 'sec': 'second', 'secs': 'second',
          **{w + s: w for w in ('gram', 'kilo', 'kilogram', 'millilitre', 'litre', 'teaspoon', 'tablespoon', 'dessertspoon', 'cup', 'ounce', 'pound', 'hour', 'minute', 'second') for s in ('', 's')}}
_MEASURE = {'gram', 'kilo', 'kilogram', 'milligram', 'millilitre', 'centilitre', 'litre', 'teaspoon', 'tablespoon', 'dessertspoon', 'ounce', 'pound', 'cup'}
_LENGTH = {'centimetre', 'millimetre'}
_UNIT = '|'.join(sorted(map(re.escape, _SPELL), key=len, reverse=True))
_NUM = rf'(?:\d+(?:\.\d+)?[{_G}]?|[{_G}])'
_PACKS = r'(?:tins?|cans?|packs?|packets?|pouch|jars?|cartons?|bottles?|tubs?|balls?|blocks?|sachets?|bags?|box|bars?|tubes?|loaf|steaks?|fillets?|pieces?|cubes?)'
_IMPERIAL = rf'(?:\s*{_NUM}(?:\s*[-–]\s*{_NUM})?\s*(?:lbs?|oz|fl\.? ?oz|pints?|inch(?:es)?|in)\b)+'
_COUNTS = dict(enumerate('zero one two three four five six seven eight nine ten eleven twelve'.split()))


def _value(text):
    return (float(re.sub(rf'[{_G}]', '', text) or 0) + sum(a / b for c, (a, b) in _GLYPHS.items() if c in text))


def _number(text):
    """2½ -> "2 and a half"."""
    if not (glyph := next((c for c in text if c in _GLYPHS), None)):
        return text
    first = text[:-1]
    return f"{first} and {'a ' if glyph == '½' else ''}{_PART[glyph]}" if first else _PART[glyph]


def _article(word):
    return 'an' if word[:1].casefold() in 'aeio' else 'a'


def _measured(m):
    amount, to, second, how, unit, after = m['a'], m['to'], m['b'], m['how'] or '', _SPELL[m['unit'].casefold()], m['after'] or ''
    last = second or amount
    value = _value(last)
    food = re.match(r'\s+([a-z]+)', after, re.I)
    word = food[1].casefold() if food else ''
    each = m['dash'] or re.match(rf'\s+(?:\w+ )?{_PACKS}\b', after, re.I) and unit not in ('minute', 'hour', 'second') and not re.match(r'\s+of\b', after)
    each = each or re.match(rf'[^()]*\)\s*(?:\w+ )?{_PACKS}\b', m.string[m.end('unit'):], re.I)
    if unit in _LENGTH and word and word not in ('of', 'thick', 'long', 'wide', 'deep', 'apart', 'from', 'above', 'below', 'or', 'and', 'in', 'at', 'then', 'high', 'across'):
        each = True
    numbers = _number(amount) + (f' to {_number(second)}' if to else '')
    if not to and amount in _PART and not each:
        head = f"{_PART[amount]} {'' if amount == '½' else 'of '}{_article(how or unit)} {how}{unit}"
    else:
        head = f"{numbers} {how}{unit}{'' if each or value <= 1 else 's'}"
    if unit in _MEASURE and not each and word and word not in ('of', 'or', 'and', 'each', 'plus', 'to', 'at', 'for', 'in', 'per', 'into', 'until', 'over', 'on', 'from', 'more', 'then', 'if', 'about'):
        head += ' of'
    return head + after


# The dot of "tsp.", not the one that ends a sentence.
_DOT = r'(?:\.(?!\s*$|\s+(?-i:[A-Z])))?'
_MEASURED = re.compile(rf"(?<![\w.])(?P<a>{_NUM})(?:(?P<to>\s*(?:[-–—]|to)\s*)(?P<b>{_NUM}))?\s*(?P<dash>-)?\s*(?P<how>(?:heaped|level|rounded|generous|scant|large|small) )?(?P<unit>{_UNIT})(?![\w]){_DOT}(?P<after>\s+[a-z]+(?: [a-z]+)?)?", re.I)


def say(text):
    """A line of a recipe as it is read aloud: "1½ tsp cumin" is "1 and a half teaspoons of cumin"."""
    text = ' '.join((text or '').replace('\u2019', "'").replace('*', '').split())
    text = re.sub(r'\s*\((?:see )?(?:note|tip|step)s?\b[^)]*\)', '', text, flags=re.I)
    text = re.sub(r'[ ,;.-]*\bsee (?:the )?(?:recipe )?(?:notes?|tips?)(?: \d+| below| above)?(?=\s*\))', '', text, flags=re.I)
    text = re.sub(r'(?<![\d/])(?:(\d+) )?(\d)/(\d)(?![\d/])', lambda m: next(((m[1] or '') + g for g, f in _GLYPHS.items() if f == (int(m[2]), int(m[3]))), m[0]), text)
    text = re.sub(rf'(\d)\s+(?=[{_G}])', r'\1', text)
    text = re.sub(r'(?<![\d.])(\d*)\.(5|25|75)(?!\d)', lambda m: (m[1] if m[1] != '0' else '') + {'5': '½', '25': '¼', '75': '¾'}[m[2]], text)
    # One of two systems of measures is enough to hear: grams for what is given in cups, pounds or ounces.
    metric = rf'{_NUM}\s*(?:k?g|m?l|grams?)?(?:\s*(?:[-–]|to)\s*{_NUM})?\s*(?:k?g|m?l|grams?|kilos?|millilit(?:re|er)s?)'
    ranged = rf'{_NUM}(?:\s*(?:[-–]|to)\s*{_NUM})?'
    text = re.sub(rf'(?<![\w.]){ranged}\s*(?:cups?|lbs?|pounds?|oz|ounces?|quarts?|pints?|sticks?)\s*(?:\(({metric})\)|/\s*({metric})\b)', lambda m: m[1] or m[2], text, flags=re.I)
    text = re.sub(rf'({ranged}\s*(?:tb?sps?|(?:table|tea|dessert)spoons?))\s*\({metric}\)', r'\1', text, flags=re.I)
    text = re.sub(rf'({_NUM}\s*(?:k?g|m?l|cl|cm|mm))\s*/{_IMPERIAL}', r'\1', text, flags=re.I)
    text = re.sub(r'(\d\s*(?:k?g|m?l))\s*[-–]\s*(?=\d)', r'\1 to ', text)
    text = re.sub(r'(\d{3})\s*(?:[°º˚]|degrees)?\s*F\b', r'\1 Fahrenheit', text)
    text = re.sub(r'(\d{2,3})\s*(?:[°º˚]|degrees)\s*C?\b|(\d{3})\s?C\b', lambda m: f'{m[1] or m[2]} degrees', text)
    text = re.sub(r'(\d{2,3})\s*[°º˚]', r'\1 degrees', text)
    text = re.sub(r'(degrees|Fahrenheit|fan)\s*/\s*', r'\1, ', text, flags=re.I)
    text = re.sub(r'(gas (?:mark )?\d)\s*/\s*', r'\1, ', text, flags=re.I)
    text = re.sub(rf'({_NUM})\s*["\u201d](?!\w)', r'\1 inch', text)
    text = re.sub(rf'({_NUM})(?: inch| ?cm)?\s*[x×]\s*(?={_NUM}\s*-?\s*(?:inch|cm|in\b))', r'\1 by ', text)
    text = re.sub(r'(?<![\w.])(\d{1,2})\s*[x×]\s*(?=\d)', lambda m: f'{_COUNTS.get(int(m[1]), m[1])} ', text)
    text = re.sub(rf'(?<![\w.])([{_G}]|\d+[{_G}])\s*[x×]\s*(?=\d)', lambda m: f'{_number(m[1])} ', text)
    text = _MEASURED.sub(_measured, text)
    text = re.sub(rf'\b({"|".join(k for k in _SPELL if k not in ("g", "l", "min", "sec", "gm"))})\b(?!\w){_DOT}', lambda m: _SPELL[m[1].casefold()] + ('s' if m[1].casefold().endswith('s') else ''), text, flags=re.I)
    text = re.sub(rf'(?<![\w.])(\d+)\s*[-–—]\s*(?=\d+(?![\w-]))', r'\1 to ', text)
    text = re.sub(rf'(?<![\w.])([{_G}])\s+(?!(?:an?|of|the)\b)(\w+)', lambda m: f"{_PART[m[1]]} {'' if m[1] == '½' else 'of '}{_article(m[2])} {m[2]}", text)
    text = re.sub(rf'\d*[{_G}]', lambda m: _number(m[0]), text)
    text = re.sub(r'\s*&\s*', ' and ', re.sub(r'(?<=[a-z])\s*/\s*(?=[a-z])', ' or ', text, flags=re.I))
    text = re.sub(r'\s+([,.;:)])', r'\1', ' '.join(text.split()))
    return text


def length(minutes):
    hours, rest = divmod(int(minutes), 60)
    parts = [f"{hours} hour{'' if hours == 1 else 's'}"] if hours else []
    parts += [f"{rest} minute{'' if rest == 1 else 's'}"] if rest else []
    return ' and '.join(parts)


def listed(items):
    items = [i for i in items if i]
    return ', '.join(items[:-1]) + (' and ' if len(items) > 1 else '') + items[-1] if items else ''


_TIME = re.compile(rf"(?P<a>{_NUM}|\b(?:an?|{_WORDS})\b)(?:\s*(?:[-–—]|\bto\b|\bor\b)\s*(?P<b>{_NUM}|\b(?:{_WORDS})\b))?\s*-?\s*(?P<unit>hours?|hrs?|minutes?|mins?|seconds?|secs?)\b(?P<half> and a half)?", re.I)


def times(text):
    """[(seconds, what the step says)]: every length of time in a step, the shorter end of a range."""
    text = re.sub(r'(?<![\d/])(?:(\d+) )?1/2(?![\d/])', lambda m: (m[1] or '') + '½', text)
    text = re.sub(rf'(\d)\s+(?=[{_G}])', r'\1', text)
    text = re.sub(r'\bhalf an hour\b', '30 minutes', text, flags=re.I)
    found = []
    for m in _TIME.finditer(text):
        before = text[:m.start()]
        if re.search(r'\b(?:every|each|per)\s*$', before, re.I):
            continue
        unit = 3600 if m['unit'][0] in 'hH' else 60 if m['unit'][0] in 'mM' else 1

        def value(word):
            word = word.casefold()
            return 1 if word in ('a', 'an') else whole(word) if word.isalpha() else _value(word)
        seconds = round((value(m['a']) + (0.5 if m['half'] else 0)) * unit)
        words = ' '.join(m[0].split())
        if found and unit < found[-1][3] and re.fullmatch(r'\s*(?:,|and)?\s*', text[found[-1][2]:m.start()]):
            before = found.pop()  # "1 hour 30 minutes"
            found.append((before[0] + seconds, f'{before[1]} {words}', m.end(), unit))
        elif 0 < seconds <= 86400:
            found.append((seconds, words, m.end(), unit))
    return list({s: (s, w) for s, w, *_ in reversed(found)}.values())[::-1]


# ---- finding an ingredient ----

_MADE = {'stock', 'broth', 'cube', 'powder', 'paste', 'puree', 'purée', 'sauce', 'oil', 'vinegar', 'seasoning', 'extract', 'juice', 'zest', 'gravy'}
_SMALL = {'the', 'a', 'an', 'of', 'any', 'some', 'my', 'more', 'fresh', 'and', 'or', 'to', 'for', 'in'}


def _root(word):
    for end, new in (('ies', 'y'), ('oes', 'o'), ('ves', 'f')):
        if len(word) > 4 and word.endswith(end):
            return word[:-len(end)] + new
    return word[:-1] if len(word) > 3 and word.endswith('s') and not word.endswith('ss') else word


def _roots(text):
    return [_root({'chili': 'chilli', 'chilies': 'chilli', 'yogurt': 'yoghurt'}.get(w, w)) for w in re.findall(r"[^\W\d_]+", text.casefold().replace("'", ''))]


def wanted(asked, lines):
    """The ingredient lines that were asked about, by their words; by likeness when no line has them as said."""
    want = [w for w in _roots(asked) if w not in _SMALL]
    if not want:
        return []

    def has(line, alike):
        there = [w for w in _roots(line['text']) if w not in _SPELL]
        return all(any(w == t or len(w) > 3 and t.startswith(w) or alike and difflib.SequenceMatcher(None, w, t).ratio() >= 0.8 for t in there) for w in want)
    found = [i for i in lines if has(i, False)] or [i for i in lines if has(i, True)]
    # "How much beef" is not about the beef stock, unless there is nothing else with beef in it.
    return [i for i in found if not any(w in _MADE and w not in want for w in _roots(re.sub(r'\([^)]*\)', '', i['text'])))] or found


def close_enough(asked, title):
    """More than half of a dish's name: "how do I cook chicken" is not about the chicken tikka masala."""
    names = [w for w in _roots(re.sub(r'\([^)]*\)', '', title)) if w not in _SMALL | {'recipe', 'easy', 'best', 'with'}]
    said = [w for w in _roots(asked) if w not in _SMALL]
    alike = difflib.SequenceMatcher(None, ''.join(said), ''.join(names)).ratio()
    return bool(said) and (len(said) * 2 > len(names) or alike >= 0.8)


def for_people(recipe):
    """Whether "servings" are people, and not loaves or slices."""
    text = recipe.get('servings_text') or ''
    return bool(re.search(r'^\W*\d|serve|people|person|portion', text, re.I)) and not re.search(r'loaf|loaves|slice|cake|biscuit|cookie|muffin|bun|roll|scone|piece|jar', text, re.I)


# ---- the room's recipe ----

class Cookbook:
    def __init__(self, hass, runtime):
        self.hass, self.runtime = hass, runtime
        self.open = {}
        self.known = False  # HomeGuide has answered for recipes: only then is the model told of them
        self.asked = float('-inf')

    @staticmethod
    def room(p):
        return p.get('area_id') or p['id']

    def cooking(self, p):
        found = self.open.get(self.room(p))
        if found and time.time() - found.used > OPEN_FOR:
            self.open.pop(self.room(p), None)
            return None
        return found

    def bright(self, p):
        """Whether the screen is to be kept on for a recipe."""
        found = self.cooking(p)
        return bool(found) and time.time() - found.used < BRIGHT_FOR

    def client(self):
        entries = getattr(self.hass, 'config_entries', None)
        for entry in entries.async_entries(GUIDE) if entries else ():
            if client := getattr(getattr(entry, 'runtime_data', None), 'client', None):
                return client
        return None

    async def get(self, path, **params):
        client = self.client()
        if client is None:
            raise NotDone(UNREACHABLE)
        try:
            async with asyncio.timeout(WAIT):
                answer = await client.request('GET', path, params={k: str(v) for k, v in params.items()})
        except aiohttp.ClientResponseError as err:
            if err.status == 404:
                raise NotDone(TOO_OLD if path.count('/') < 4 else 'That recipe is no longer in HomeGuide.') from err
            if err.status == 409:
                raise NotDone("This recipe doesn't say how many it serves, so I can't change the amounts.") from err
            raise NotDone(UNREACHABLE) from err
        except (aiohttp.ClientError, OSError, TimeoutError, ValueError) as err:
            raise NotDone(UNREACHABLE) from err
        self.known = True
        return answer

    def offered(self):
        """Whether the model is given the recipe tool. Looked up now and then in the background, never while someone waits."""
        if not self.known and time.monotonic() - self.asked > 300 and self.client() is not None:
            self.asked = time.monotonic()

            async def look():
                try:
                    await self.get('/api/recipes')
                except NotDone:
                    pass
            self.hass.async_create_background_task(look(), 'Echo Experience recipes')
        return self.known

    def note(self, p):
        """For the model, while a recipe is open here."""
        if not self.known or not (c := self.cooking(p)):
            return ''
        title = ' '.join(re.sub(r'[^\w\s&,\'-]', ' ', c.recipe['title']).split())[:80]
        where = f'at step {c.step} of {len(c.steps)}' if c.step else 'not started yet'
        parts = [' '.join(re.sub(r'[^\w\s&,\'-]', ' ', x['title']).split())[:80] for x in c.recipe.get('linked') or [] if x.get('id')]
        where += f'. It uses the saved recipe{"s" if len(parts) > 1 else ""} {", ".join(parts[:4])}, to be opened by name' if parts else ''
        return (f'A recipe is open in this room: {title}, {where}. For any question about this dish, its ingredients, a swap, the oven or hob, storing, freezing or reheating it, or how to do a step, '
                'first call echo_recipe with operation read, then answer from it. A question about food that only says "it" or "this" is about this dish. To move on, change the servings or close it, call echo_recipe with next, servings or close.')

    def state(self, p):
        """What the screen shows."""
        c = self.cooking(p)
        if not c:
            return None
        r = c.recipe
        heat = r.get('heat') or {}
        return {'id': r['id'], 'title': r['title'], 'image': r.get('image_url') or '', 'servings': r.get('scaled_to') or r.get('servings'), 'written_for': r.get('servings'),
                'servings_text': r.get('servings_text', ''), 'prep': r.get('prep_minutes'), 'cook': r.get('cook_minutes'), 'minutes': r.get('total_minutes'),
                'ingredients': r['ingredients'], 'notes': r.get('notes') or '', 'steps': [{**s, 'times': [w for _, w in times(s['text'])]} for s in c.steps],
                'heat': {k: heat[k] for k in ('oven', 'hob', 'inside') if heat.get(k)}, 'linked': [{'id': x['id'], 'title': x['title']} for x in r.get('linked') or [] if x.get('id')],
                'step': c.step, 'page': c.page, 'used': c.used, 'parent': c.parent.recipe['title'] if c.parent else None}

    async def publish(self, p, payload=None, page=None):
        """Show the recipe. page: turn to this page; without one the screen stays at the page it is on."""
        if page and (c := self.cooking(p)):
            c.page = page
            payload = {**(payload or {}), 'page': page}
        if screen_hold := getattr(self.runtime, 'screen_hold', None):
            screen_hold.schedule(p)
        if not p.get('screenless'):
            await self.runtime.publish(p, 'recipe', {**(payload or {}), 'recipe': self.state(p)})

    # -- by rule --

    async def answer(self, p, text, context=None, origin=None):
        """What to say to a request about a recipe, or None when it is not one."""
        try:
            music = self.runtime.music_playing(p)
        except Exception:  # noqa: BLE001 - it only decides whom "next" is for
            music = False
        asked = request(text, bool(self.cooking(p)), music)
        if asked is None or self.client() is None:
            return None
        try:
            return (await self.run(p, replace(asked, aloud=bool(ALOUD.search(plain(text)))), context, origin))['message']
        except NotDone as err:
            return None if err.soft or not asked.sure else str(err)

    # -- for the model and the screen --

    async def from_args(self, p, args, context=None, origin=None, said=''):
        """said: the user's words when it comes from the model; a touch has none."""
        operation = args.get('operation')
        if operation not in OPERATIONS:
            raise ValueError('Unknown recipe operation')
        number = args.get('number')
        if operation == 'open' and args.get('id') is not None:
            await self._load(p, int(args['id']))
            return self._opened(p)
        if operation == 'read':
            c = self._here(p)
            name = str(args.get('name') or '')
            part = next((x for x in c.recipe.get('linked') or [] if x.get('id') and name and wanted(name, [{'text': x['title']}])), None)
            if part and not wanted(name, [{'text': c.recipe['title']}]):
                c = Cooking(await self.get(f"/api/recipes/{part['id']}"))
            return {'recipe': c.recipe['title'], 'serves': c.recipe.get('scaled_to') or c.recipe.get('servings_text'), 'ingredients': [i['text'] for i in c.recipe['ingredients']],
                    'steps': [s['text'] for s in c.steps][:40], **({'notes': c.recipe['notes'][:3000]} if c.recipe.get('notes') else {}), 'current_step': c.step or None,
                    'note': 'Answer the question from this recipe in one or two short sentences. If the recipe does not say, say so and answer from what you know. For other amounts call servings; never work them out.'}
        if operation == 'amount' and not args.get('name'):
            raise ValueError('Name the ingredient.')
        if operation in ('step', 'servings') and not number:
            raise ValueError('Give the number.')
        if operation == 'timer' and args.get('step') and (c := self.cooking(p)) and 1 <= int(args['step']) <= len(c.steps):
            c.step = int(args['step'])  # touched beside that step
        return await self.run(p, Ask(operation, str(args.get('name') or ''), number, aloud=bool(ALOUD.search(plain(said)))), context, origin)

    async def run(self, p, asked, context=None, origin=None):
        c = self.cooking(p)
        if c:
            c.used = time.time()
        try:
            done = await getattr(self, '_' + asked.operation)(p, asked, context, origin)
        except NotDone as err:
            if not err.soft and self.cooking(p):
                await self.publish(p)  # what is said does not take the place of the recipe
            raise
        if asked.operation in QUESTIONS and self.cooking(p):
            await self.publish(p)
        return done

    @staticmethod
    def _quiet(p, asked):
        """Whether the screen says it all."""
        return not p.get('screenless') and not asked.aloud

    def _here(self, p):
        if not (c := self.cooking(p)):
            raise NotDone(NONE_OPEN)
        return c

    async def _load(self, p, recipe_id, servings=None):
        c = self.cooking(p)
        above = c.parent if c else None
        while above:
            if above.recipe['id'] == recipe_id:  # back where it was left, with its servings
                above.used, self.open[self.room(p)] = time.time(), above
                return await self.publish(p, page=above.page)
            above = above.parent
        recipe = await self.get(f'/api/recipes/{recipe_id}', **({'servings': f'{servings:g}'} if servings else {}))
        c = self.cooking(p)
        if c and c.recipe['id'] == recipe['id']:
            c.recipe, c.step, c.used = recipe, min(c.step, len(recipe['steps'])), time.time()
            await self.publish(p)
        else:
            part = c and any(x.get('id') == recipe['id'] for x in c.recipe.get('linked') or [])
            self.open[self.room(p)] = Cooking(recipe, parent=c if part else None)
            await self.publish(p, page='overview')

    def _opened(self, p):
        c = self._here(p)
        if not p.get('screenless'):
            return {'status': 'completed', 'message': DONE}
        return self._again(p) if c.step else {'status': 'completed', 'message': f"{_name(c.recipe['title'])} is open."}

    async def _open(self, p, asked, context, origin):
        c = self.cooking(p)
        linked = [x for x in (c.recipe.get('linked') or [] if c else []) if not asked.name or wanted(asked.name, [{'text': f"{x['title']} {x.get('phrase', '')}"}])]
        if len(saved := [x for x in linked if x.get('id')]) == 1:  # the part of this dish, before any other recipe with such a name
            await self._load(p, saved[0]['id'])
            return self._opened(p)
        if not asked.name:
            raise NotDone(f"This recipe uses {listed([_name(x['title']) for x in saved])}. Say open, and the one you want." if saved else
                          f"The recipe for {_name(linked[0]['title'])} isn't saved in HomeGuide yet." if linked else "This recipe has no linked recipe." if c else NO_NAME)
        found = await self.get('/api/recipes/find', q=asked.name[:200])
        if linked and found['status'] != 'matched':
            raise NotDone(f"The recipe for {_name(linked[0]['title'])} isn't saved in HomeGuide yet.")
        recipes = found.get('recipes') or []
        if found['status'] == 'choose' and len(exact := [x for x in recipes if _roots(_name(x['title'])) == _roots(asked.name)]) == 1:
            found, recipes = {'status': 'matched'}, exact  # "classic lasagne" beside an "easy classic lasagne"
        if asked.number and (found['status'] != 'matched' or not close_enough(asked.name, recipes[0]['title'])):
            raise NotDone('', soft=True)
        if not recipes:
            raise NotDone(f"I can't find a recipe for {asked.name} in HomeGuide.")
        if found['status'] == 'choose':
            await self.publish(p, {'list': [{'id': r['id'], 'title': r['title']} for r in recipes]})
            return {'status': 'choose', 'message': f"There's {listed([_name(r['title']) for r in recipes])}. Say open, and the one you want."}
        await self._load(p, recipes[0]['id'])
        return self._opened(p)

    async def _list(self, p, asked, context, origin):
        found = (await self.get('/api/recipes', q=asked.name[:200])).get('recipes') or []
        about = f' with {asked.name}' if asked.name else ''
        if not found:
            return {'status': 'completed', 'message': f'There are no recipes{about} in HomeGuide yet.'}
        await self.publish(p, {'list': [{'id': r['id'], 'title': r['title']} for r in found[:60]]})
        if self._quiet(p, asked):
            return {'status': 'completed', 'message': f"{len(found)} recipe{'' if len(found) == 1 else 's'}{about}."}
        names, more = [_name(r['title']) for r in found[:MOST_NAMED]], len(found) - MOST_NAMED
        count = f"You have {len(found)} recipe{'' if len(found) == 1 else 's'}{about}: "
        return {'status': 'completed', 'message': count + (', '.join(names) + f', and {more} more.' if more > 0 else listed(names) + '.')}

    async def _show(self, p, asked, context, origin):
        if not self.cooking(p):
            raise NotDone(NO_NAME)
        await self.publish(p)
        return {'status': 'completed', 'message': DONE}

    async def _turn(self, p, page, **more):
        self._here(p)
        if p.get('screenless'):
            raise NotDone('There is no screen here.')
        await self.publish(p, more or None, page)
        return {'status': 'completed', 'message': DONE}

    async def _overview(self, p, asked, context, origin):
        return await self._turn(p, 'overview')

    async def _method(self, p, asked, context, origin):
        return await self._repeat(p, asked, context, origin) if p.get('screenless') else await self._turn(p, 'method')

    async def _scroll(self, p, asked, context, origin):
        return await self._turn(p, None, scroll=-1 if (asked.number or 1) < 0 else 1)

    async def _where(self, p, asked, context, origin):
        c = self._here(p)
        if p.get('screenless'):
            return await self._repeat(p, asked, context, origin)
        await self.publish(p, page='method')
        return {'status': 'completed', 'message': f'Step {c.step} of {len(c.steps)}.' if c.step else DONE}

    async def _close(self, p, asked, context, origin):
        if self._here(p).parent:  # only the part is done
            return await self._back(p, asked, context, origin)
        self.open.pop(self.room(p), None)
        if screen_hold := getattr(self.runtime, 'screen_hold', None):
            screen_hold.schedule(p)
        if not p.get('screenless'):
            await self.runtime.publish(p, 'home', {'recipe': None})
        return {'status': 'completed', 'message': DONE}

    def _again(self, p):
        c = self._here(p)
        at = f', step {c.step}' if c.step else ''
        return {'status': 'completed', 'message': f"Back to {_name(c.recipe['title'])}{at}."}

    async def _back(self, p, asked, context, origin):
        above = self._here(p).parent
        while above and asked.name and asked.operation == 'back' and not wanted(asked.name, [{'text': above.recipe['title']}]):
            above = above.parent
        if not above:
            raise NotDone('This is the only recipe that is open.', soft=bool(asked.name))
        await self._load(p, above.recipe['id'])
        return self._opened(p)

    async def _heat(self, p, asked, context, origin):
        c = self._here(p)
        if 'heat' not in c.recipe:
            raise NotDone('', soft=True)
        kinds = (asked.name,) if asked.name in ('oven', 'hob') else ('oven', 'hob', 'inside')

        def of(step):
            return [f"{'inside, ' if h['kind'] == 'inside' else ''}{say(h['text'])}" for h in step.get('heat') or [] if h['kind'] in kinds]
        # What this step sets; else what was set before it and still holds; else what is to come.
        order = [c.step, *range(c.step - 1, 0, -1), *range(c.step + 1, len(c.steps) + 1)] if c.step else range(1, len(c.steps) + 1)
        for n in order:
            if found := of(c.steps[n - 1]):
                return {'status': 'completed', 'message': f"{'Step ' + str(n) if n != c.step else 'This step'} says {', then '.join(found)}."}
        other = [say(t) for k in ('oven', 'hob') if k not in kinds for t in c.recipe['heat'].get(k, [])]
        what = {'oven': 'an oven temperature', 'hob': 'a hob setting'}.get(asked.name, 'a temperature')
        return {'status': 'completed', 'message': f"The recipe doesn't give {what}." + (f" It says {', then '.join(other)}." if other else '')}

    async def _notes(self, p, asked, context, origin):
        c = self._here(p)
        lines = [line.strip() for line in (c.recipe.get('notes') or '').split('\n') if line.strip()]
        if not lines:
            return {'status': 'completed', 'message': 'This recipe has no notes.'}
        await self.publish(p, page='notes')
        if not asked.number and self._quiet(p, asked):
            return {'status': 'completed', 'message': DONE}
        if asked.number:
            at = next((i for i, line in enumerate(lines) if re.match(rf'\W*(?:note )?{int(asked.number)}\b[.):]?\s', line, re.I)), None)
            if at is None:
                return {'status': 'completed', 'message': f'There is no note {int(asked.number)}.'}
            end = next((i for i in range(at + 1, len(lines)) if re.match(r'\W*(?:note )?\d{1,2}[.):]\s', lines[i], re.I)), len(lines))
            lines = lines[at:end]
        said, left = [], 0
        for line in lines:
            line = say(re.sub(r'^[\W_]+', '', line))
            if said and sum(map(len, said)) + len(line) > SAID_OF_NOTES:
                left += 1
            else:
                said.append(line if line[-1:] in '.!?:' else line + '.')
        more = '' if not left else ' The rest is on the screen.' if not p.get('screenless') else ' There is more in HomeGuide.'
        return {'status': 'completed', 'message': ' '.join(said) + more}

    async def _go(self, p, step, asked):
        c = self._here(p)
        c.step = step
        await self.publish(p, page='method')
        if self._quiet(p, asked):
            return {'status': 'completed', 'message': DONE}
        here = c.steps[step - 1]
        new_part = here.get('group') and (step == 1 or c.steps[step - 2].get('group') != here['group'])
        last = ', the last one' if step == len(c.steps) > 1 else ''
        return {'status': 'completed', 'message': f"Step {step}{last}. {say(here['group']).rstrip(':.') + '. ' if new_part else ''}{say(here['text'])}"}

    async def _next(self, p, asked, context, origin):
        c = self._here(p)
        if c.step >= len(c.steps):
            await self.publish(p, page='method')
            return {'status': 'completed', 'message': FINISHED}
        return await self._go(p, c.step + 1, asked)

    async def _previous(self, p, asked, context, origin):
        return await self._go(p, max(1, self._here(p).step - 1), asked)

    async def _repeat(self, p, asked, context, origin):
        return await self._go(p, max(1, self._here(p).step), replace(asked, aloud=True))

    async def _first(self, p, asked, context, origin):
        self._here(p)
        return await self._go(p, 1, asked)

    async def _last(self, p, asked, context, origin):
        return await self._go(p, len(self._here(p).steps), asked)

    async def _step(self, p, asked, context, origin):
        most = len(self._here(p).steps)
        if not 1 <= int(asked.number) <= most:
            raise NotDone(f"This recipe has {most} step{'' if most == 1 else 's'}.")
        return await self._go(p, int(asked.number), asked)

    async def _ingredients(self, p, asked, context, origin):
        c, said, group = self._here(p), [], ''
        await self.publish(p, page='ingredients')
        if self._quiet(p, asked):
            return {'status': 'completed', 'message': DONE}
        for line in c.recipe['ingredients']:
            if line.get('group') and line['group'] != group:
                said.append(f"{say(line['group']).rstrip(':.')}:")
            group = line.get('group')
            said.append(say(line['text']).rstrip('.') + '.')
        return {'status': 'completed', 'message': ' '.join(said)}

    async def _amount(self, p, asked, context, origin):
        c = self._here(p)
        found = wanted(asked.name, c.recipe['ingredients'])
        if not found:
            raise NotDone(f"The recipe doesn't list {asked.name}.")
        said = []
        for line in found[:4]:
            part = f" for {say(re.sub(r'^for ', '', line['group'], flags=re.I)).rstrip(':.')}" if line.get('group') and len(found) > 1 else ''
            said.append(say(line['text']).rstrip('.') + part)
        text = ', and '.join(said) + '.'
        if any(i.get('scaled') is False and re.search(rf'[\d{_G}]', i['text']) for i in found):
            text += ' That is for the recipe as it is written.'
        return {'status': 'completed', 'message': text[:1].upper() + text[1:]}

    async def _needs(self, p, asked, context, origin):
        if not wanted(asked.name, self._here(p).recipe['ingredients']):
            raise NotDone('', soft=True)
        found = await self._amount(p, asked, context, origin)
        return {**found, 'message': f"Yes. {found['message']}"}

    async def _servings(self, p, asked, context, origin):
        c = self._here(p)
        written = c.recipe.get('servings')
        if not written:
            raise NotDone("This recipe doesn't say how many it serves, so I can't change the amounts.")
        to = written if not asked.number else (c.recipe.get('scaled_to') or written) * asked.number if asked.name else asked.number
        if not 0.25 <= to <= 200:
            raise NotDone("I can't change the amounts that far.")
        await self._load(p, c.recipe['id'], None if to == written else to)
        if self._quiet(p, asked):  # the screen has the new amounts, and that those in the steps are not changed
            return {'status': 'completed', 'message': DONE}
        if to == written:
            return {'status': 'completed', 'message': 'The amounts are as the recipe has them.'}
        what = f'for {to:g}' if for_people(c.recipe) else f'{to / written:.3g} times the recipe'
        return {'status': 'completed', 'message': f'The ingredients are now {what}. Amounts inside the steps are still the original ones.'}

    async def _times(self, p, asked, context, origin):
        r = self._here(p).recipe
        parts = [f'{length(r[k])} to {w}' for k, w in (('prep_minutes', 'prepare'), ('cook_minutes', 'cook')) if r.get(k)]
        serves = r.get('scaled_to') or r.get('servings')
        said = f"It takes {length(r['total_minutes'])}{': ' + listed(parts) if len(parts) > 1 else ''}." if r.get('total_minutes') else "The recipe doesn't say how long it takes."
        return {'status': 'completed', 'message': said + (f' It serves {serves:g}.' if serves and for_people(r) else '')}

    async def _timer(self, p, asked, context, origin):
        c = self._here(p)
        found = times(c.steps[c.step - 1]['text']) if c.step else []
        if asked.number and int(asked.number) <= len(found):  # touched on the screen
            found = [found[int(asked.number) - 1]]
        if not found:
            raise NotDone(NO_TIME)
        if len({s for s, _ in found}) > 1:
            return {'status': 'choose', 'message': f'This step says {listed([say(w) for _, w in found])}. Say set a timer for the one you want.'}
        seconds, words = found[0]
        sending()
        await self.runtime.execute(p, 'timer', {'operation': 'start', 'name': f'Step {c.step}', 'seconds': seconds}, context, origin, recipe_step=True)
        await self.publish(p)
        exact = f"{length(seconds / 60)}" if seconds % 60 == 0 else f'{seconds} seconds'
        ranged = re.search(r'\d\s*(?:[-–—]|to|or)\s*\d', words)
        return {'status': 'completed', 'message': f'Timer set for {exact}.' + (f' The recipe says {say(words)}.' if ranged and not self._quiet(p, asked) else '')}
