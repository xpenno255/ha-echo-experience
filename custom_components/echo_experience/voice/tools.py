"""The assistant's general tools: a web search, sums and dates. They only look things up; nothing here changes the house."""

import ast
from datetime import date
import html
import logging
import operator
import re
import time

import asyncio
import voluptuous as vol

from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

_LOGGER = logging.getLogger(__name__)
SEARCH_LIMIT = 4
KEEP = 7200
KEPT = 100


def _clean(text):
    return " ".join(re.sub(r"<[^>]+>", "", html.unescape(str(text or ""))).split())


class SearchWeb:
    """The first results of a SearXNG server, best first. The same question within two hours is not sent again."""

    name = "search_web"
    description = "Search the web to lookup information and answer user queries. You should use this tool to access additional information about the world"
    parameters = vol.Schema({vol.Required("query", description="The query to search for"): str})
    found = {}

    def __init__(self, hass, url, results):
        self.hass, self.url, self.results = hass, url, results

    async def call(self, args):
        key = (self.url, self.results, args["query"].casefold())
        now = time.monotonic()
        if (kept := self.found.get(key)) and now - kept[0] < KEEP:
            return kept[1]
        try:
            async with asyncio.timeout(SEARCH_LIMIT):
                async with async_get_clientsession(self.hass).get(
                    self.url, params={"format": "json", "q": args["query"]}, headers={"Accept": "application/json"}
                ) as response:
                    if response.status != 200:
                        raise ValueError(f"answer {response.status}")
                    rows = (await response.json(content_type=None)).get("results") or []
        except Exception as err:  # noqa: BLE001 - whatever went wrong, the model is told and says so
            _LOGGER.warning("The web search failed (%s: %s)", type(err).__name__, err)
            return {"error": "The web search is not working at the moment."}
        # SearXNG groups its results, so its order is not that of relevance.
        rows = sorted(rows, key=lambda row: row.get("score") or 0, reverse=True)[: self.results]
        if not rows:
            return {"results": "No results found"}
        answer = {"results": [{"title": _clean(r.get("title")), "content": _clean(r.get("content")), "url": r.get("url")} for r in rows]}
        self.found[key] = (now, answer)
        while len(self.found) > KEPT:
            self.found.pop(next(iter(self.found)))
        return answer


OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.Mod: operator.mod,
             ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos}
FUNCTIONS = {"min": min, "max": max, "round": round, "abs": abs, "sum": lambda *n: sum(n), "sqrt": lambda n: n ** 0.5,
             "avg": lambda *n: sum(n) / len(n), "average": lambda *n: sum(n) / len(n)}


def evaluate(text):
    """A sum as the model writes it. Numbers, the signs above and the few functions above; nothing else is run."""
    text = text.replace("\u00d7", "*").replace("\u00f7", "/").replace("\u2212", "-").replace("^", "**")
    text = re.sub(r"(?<=\d),(?=\d{3}\b)(?![^()]*\))", "", text)
    text = re.sub(r"(\d+(?:\.\d+)?)\s*(?:%|percent)\s*of\b", r"\1/100*", text)
    text = re.sub(r"(\d+(?:\.\d+)?)\s*(?:%(?!\s*[\d(])|percent\b)", r"(\1/100)", text)
    if len(text) > 200:
        raise ValueError("too long")

    def work(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return node.value
        if isinstance(node, ast.UnaryOp) and type(node.op) in OPERATORS:
            return OPERATORS[type(node.op)](work(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
            left, right = work(node.left), work(node.right)
            if isinstance(node.op, ast.Pow):
                left = float(left)  # a whole number to a large power would take for ever; this overflows at once
            return OPERATORS[type(node.op)](left, right)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS and node.args and not node.keywords:
            return FUNCTIONS[node.func.id](*(work(a) for a in node.args))
        raise ValueError("not a sum")

    value = work(ast.parse(text.strip(), mode="eval").body)
    if isinstance(value, complex) or value != value or abs(value) == float("inf"):
        raise ValueError("no answer")
    return f"{value:.12g}" if abs(value) < 1e12 else f"{value:.6g}"


class Calculate:
    name = "calculate"
    description = ("Work out a sum. Give the whole sum in figures. It may use + - * / % ** and parentheses, "
                   "and min(), max(), avg(), round() and sqrt(). For a percentage write 0.15 * 240.")
    parameters = vol.Schema({vol.Required("expression", description="The sum, for example (12 + 7.5) * 3"): str})

    async def call(self, args):
        try:
            return {"value": evaluate(args["expression"])}
        except ZeroDivisionError:
            return {"error": "That divides by zero."}
        except (ValueError, SyntaxError, TypeError, OverflowError, RecursionError, MemoryError):
            return {"error": "That sum could not be worked out. Write it in figures and signs only."}


class DayInfo:
    name = "calendar_day_info"
    description = "Get information about a specific date: what day of the week it falls on and how many days away it is."
    parameters = vol.Schema({
        vol.Required("day", description="The day of the month (1-31)."): vol.Coerce(int),
        vol.Required("month", description="The month (1-12, where 1 is January and 12 is December)."): vol.Coerce(int),
        vol.Optional("year", description="The year (optional, defaults to the current year)."): vol.Any(None, vol.Coerce(int)),
    })

    async def call(self, args):
        today = dt_util.now().date()
        wanted = args.get("year") or today.year
        try:
            day = date(wanted, args["month"], args["day"])
        except ValueError:
            # 29 February, asked for without a year
            day = None if args.get("year") else _next(today, args["month"], args["day"])
            if day is None:
                return {"error": "There is no such date."}
        out = _about(day, today)
        # A day that has gone by this year is nearly always meant as the coming one.
        if day.year == today.year and day < today and (coming := _next(today, args["month"], args["day"])):
            out["next_time"] = _about(coming, today)
        return out


def _about(day, today):
    days = (day - today).days
    when = {0: "today", 1: "tomorrow", -1: "yesterday"}.get(days) or (f"in {days} days" if days > 0 else f"{-days} days ago")
    return {"date": f"{day.day} {day:%B %Y}", "day": f"{day:%A}", "when": when}


def _next(today, month, number):
    for year in range(today.year, today.year + 9):
        try:
            if (day := date(year, month, number)) >= today:
                return day
        except ValueError:
            continue
    return None


def general(hass, search_url, search_results):
    """The tools to offer: the search only when a server for it is set."""
    return [*([SearchWeb(hass, search_url, int(search_results or 5))] if search_url else []), Calculate(), DayInfo()]
