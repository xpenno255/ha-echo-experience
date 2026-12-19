"""Recognize one complete, unitless calculation in Echo Home."""

import re
from decimal import Decimal, localcontext

from .core import NUMBER_ONES, NUMBER_TENS

ONES = "|".join(list(NUMBER_ONES)[1:10])
DIGIT = f"zero|{ONES}"
SMALL = rf"(?:{'|'.join(NUMBER_ONES)}|(?:{'|'.join(NUMBER_TENS)})(?:[ -](?:{ONES}))?)"
SPOKEN = rf"(?:(?:{ONES}) hundred(?: (?:and )?{SMALL})?|{SMALL})(?: point (?:{DIGIT})(?: (?:{DIGIT})){{0,5}})?"
FIGURES = r"(?:[0-9]{1,12}(?:\.[0-9]{1,6})?|\.[0-9]{1,6})"
NUMBER = rf"(?:(?:minus |negative |-)?(?:{FIGURES}|{SPOKEN}))"
PERCENT = r"(?:%|percent|per cent)"
PREFIX = re.compile(r"^(?:what's|what is|how much is|calculate|work out|what does) ")
INFIX = re.compile(
    rf"({NUMBER})( plus | minus | times | multiplied by | divided by | over |"
    rf" ?{PERCENT} of | ?[+*/x\-\u00d7\u00f7] ?)({NUMBER})"
)
COMMANDS = (
    (re.compile(rf"add ({NUMBER}) (?:and|to) ({NUMBER})"), "+"),
    (re.compile(rf"subtract ({NUMBER}) from ({NUMBER})"), "from"),
    (re.compile(rf"multiply ({NUMBER}) by ({NUMBER})"), "*"),
    (re.compile(rf"divide ({NUMBER}) by ({NUMBER})"), "/"),
)


def number(text):
    negative = text.startswith(("minus ", "negative ", "-"))
    text = re.sub(r"^(?:minus |negative |-)", "", text)
    if re.fullmatch(FIGURES, text):
        value = Decimal(text)
    else:
        whole, _, fraction = text.partition(" point ")
        total = 0
        for word in whole.replace("-", " ").split():
            if word == "hundred":
                total *= 100
            elif word != "and":
                total += NUMBER_ONES[word] if word in NUMBER_ONES else NUMBER_TENS[word]
        digits = "".join(str(NUMBER_ONES[w]) for w in fraction.split())
        value = Decimal(f"{total}.{digits}")
    return -value if negative else value


def calculate(left, op, right):
    a, b = number(left), number(right)
    if op in ("+", "plus"):
        return a + b
    if op in ("-", "minus"):
        return a - b
    if op == "from":
        return b - a
    if op in ("*", "x", "\u00d7", "times", "multiplied by"):
        return a * b
    if op.endswith(" of"):
        return a * b / 100
    if op in ("/", "\u00f7", "divided by", "over") and b:
        return a / b
    return None


def answer(words):
    """Accept only full matches. Anything ambiguous stays with the normal agent."""
    if len(words) > 180:
        return None
    words = words.replace("\u2212", "-")
    expr = PREFIX.sub("", words)
    if words.startswith("what does ") and not expr.endswith(" equal"):
        return None
    if match := INFIX.fullmatch(expr.removesuffix(" equal")):
        left, op, right = match.groups()
        # Avoid reading bare dates, ranges and dimensions as questions.
        if op == "-" and left[-1].isalpha() and right[0].isalpha():
            return None
        if op in ("-", "/", "x") and words == expr:
            return None
        op = op.strip()
    else:
        for pattern, op in COMMANDS:
            if match := pattern.fullmatch(words):
                left, right = match.groups()
                break
        else:
            return None
    with localcontext() as context:
        context.prec = 42
        value = calculate(left, op, right)
        if value is None or abs(value) >= 10**15:
            return None
        rounded = round(value, 6)
        if value and not rounded:
            return None
        text = format(rounded, "f").rstrip("0").rstrip(".") if rounded else "0"
        return f"About {text}." if rounded != value else f"{text}."
