"""Select one household manual for a cooking question using HomeGuide's own catalogue."""

import re

from ..recipes import RECIPE
from . import twofold

QUESTION = re.compile(r"\b(?:how|what|which|can i|can we|should i|do i need|is it safe|cooking time)\b")
COOKING = re.compile(r"\b(?:cook(?:ing)?|bake|baking|roast|grill|steam|reheat|defrost|preheat|brew|air ?fr(?:y|ying))\b")
KITCHEN = re.compile(r"\b(?:air ?fryer|microwave|coffee|oven|cooker|grill|toaster)\b")
PREPARATION = re.compile(r"\b(?:make|how long|how hot|how many minutes|temp(?:erature)?|wattage|settings?)\b")
OTHER = re.compile(r"\b(?:web|internet|google|online|timer|alarm|time left|remaining|currently|right now|"
                   r"how long (?:has|until|since)|turn (?:on|off)|switch (?:on|off))\b")


def words(text):
    return " ".join(re.findall(r"[^\W_]+", text.casefold()))


def lookup(text, tools):
    """Leave explicit searches, mixed requests and ambiguous appliances to the normal tool selection."""
    said = words(text)
    if (RECIPE.search(said) or OTHER.search(said) or not QUESTION.search(said)
            or not (COOKING.search(said) or PREPARATION.search(said)) or twofold.more(text, 1)):
        return None
    found = set()
    for tool in tools:
        if tool.name.split("__")[-1] != "echo_guide":
            continue
        for item in getattr(getattr(tool, "tool", tool), "appliances", ()):
            names = [item["id"], item["name"], item.get("model"), *(item.get("aliases") or ())]
            if any(name and f" {words(name)} " in f" {said} " for name in names):
                if not COOKING.search(said) and not KITCHEN.search(words(item["name"])):
                    return None
                found.add((tool.name, item["id"]))
    if len(found) == 1:
        name, appliance = found.pop()
        return name, {"appliance_id": appliance, "query": text}
    return None
