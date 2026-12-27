"""The language model's page, the tools that came with it, and the sound for a finished action."""
import asyncio
import json
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

import test_relay  # noqa: F401 - loads the integration as a package
from homeassistant.components import conversation
from custom_components.echo_experience import brief
from custom_components.echo_experience.music_backend import MusicBackend
from custom_components.echo_experience.voice import llm, model, tools
from custom_components.echo_experience.voice.turn import Owner, Turn

PAGE = {"url": "http://server/v1", "model": "small", "prompt": "Be brief.", "search_url": "http://search", "search_results": 2,
        "action_sound": "quiet", "temperature": 0.0, "max_tokens": 500, "extra": '{"top_k": 5}'}


def home(page=None, **entries):
    mine = NS(subentries={"r": NS(subentry_type="room", data={"area_id": "study"}), **({"m": NS(subentry_type="model", data=page)} if page else {})})
    found = {"echo_experience": [mine], **entries}
    return NS(data={}, config_entries=NS(async_entries=lambda domain: found.get(domain, [])), services=NS(async_call=AsyncMock()))


class Answers:
    """An aiohttp session that gives these answers in turn."""

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def get(self, url, **kwargs):
        self.asked.append((url, kwargs))
        answer = self.answers.pop(0)

        class Open:
            async def __aenter__(_):
                if isinstance(answer, Exception):
                    raise answer
                status, body = answer
                return NS(status=status, json=AsyncMock(return_value=body), raise_for_status=Mock())

            async def __aexit__(_, *a):
                return False

        return Open()


class SumTest(unittest.TestCase):
    def test_sums(self):
        for text, wanted in {
            "(0.15 * 240) + 6": "42", "15% * 240 + 6": "42", "15% of 240": "36", "20 percent of 50": "10", "17 % 5": "2", "0.1 + 0.2": "0.3", "7 / 2": "3.5",
            "2 ^ 10": "1024", "2**0.5": "1.41421356237", "avg(12, 15, 30)": "19", "max(3, 9.5)": "9.5", "round(10/3, 2)": "3.33", "1,250 * 4": "5000", "12 \u00d7 3 \u00f7 4": "9",
            "sqrt(81)": "9", "-5 + 2": "-3", "min(1200, 30)": "30", "2**100": "1.26765e+30",
        }.items():
            self.assertEqual(tools.evaluate(text), wanted, text)

    def test_nothing_else_is_run(self):
        for text in ("__import__('os')", "open('x')", "a + 1", "(1).real", "[1, 2]", "'a' * 9", "1 if 1 else 2", "sum([1])", "", "2 +", "True + 1", "lambda: 1", "9**9**9**9", "(-8)**0.5",
                     "1/0", "9" * 300, "sqrt(4, b=1)", "round(1.5, 1, 2)", "10.0**400"):
            self.assertIn("error", asyncio.run(tools.Calculate().call({"expression": text})), text)


class DateTest(unittest.TestCase):
    def test_days(self):
        with patch.object(tools.dt_util, "now", return_value=__import__("datetime").datetime(2026, 12, 26, 23, 0)):
            ask = lambda **a: asyncio.run(tools.DayInfo().call(tools.DayInfo.parameters(a)))
            self.assertEqual(ask(day=4, month=7, year=2027), {"date": "4 July 2027", "day": "Sunday", "when": "in 190 days"})
            # Gone by this year: the coming one is given too, or its distance is read out as days to come.
            self.assertEqual(ask(day="1", month="3", year=None), {
                "date": "1 March 2026", "day": "Sunday", "when": "300 days ago",
                "next_time": {"date": "1 March 2027", "day": "Monday", "when": "in 65 days"}})
            self.assertEqual(ask(day=1, month=3, year=2026), ask(day=1, month=3))
            self.assertEqual(ask(day=4, month=7, year=1990)["when"], "13324 days ago")
            self.assertNotIn("next_time", ask(day=4, month=7, year=1990))
            self.assertEqual([ask(day=d, month=12)["when"] for d in (25, 26, 27)], ["yesterday", "today", "tomorrow"])
            self.assertEqual(ask(day=29, month=2)["date"], "29 February 2028")
            self.assertIn("error", ask(day=29, month=2, year=2027))
            self.assertIn("error", ask(day=30, month=2))


class SearchTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tools.SearchWeb.found.clear()

    async def search(self, *answers, times=1, query="Capital of France"):
        web = Answers(*answers)
        with patch.object(tools, "async_get_clientsession", return_value=web):
            for _ in range(times):
                out = await tools.SearchWeb(None, "http://search", 2).call({"query": query})
        return out, web

    async def test_best_first_clean_and_kept(self):
        rows = [{"title": "low", "content": "c", "url": "u1", "score": 0.1}, {"title": "A &amp; B", "content": "<b>Paris</b>\n is  it", "url": "u2", "score": 9}, {"title": None, "url": "u3", "score": 1}]
        out, web = await self.search((200, {"results": rows}), times=3)
        self.assertEqual(out, {"results": [{"title": "A & B", "content": "Paris is it", "url": "u2"}, {"title": "", "content": "", "url": "u3"}]})
        self.assertEqual(web.asked, [("http://search", {"params": {"format": "json", "q": "Capital of France"}, "headers": {"Accept": "application/json"}})])

    async def test_failures_are_told_and_not_kept(self):
        for bad in ((500, {}), TimeoutError(), OSError("down"), (200, ["odd"])):
            with self.assertLogs(tools.__name__, "WARNING"):
                self.assertIn("error", (await self.search(bad))[0])
        self.assertEqual((await self.search((200, {"results": []})))[0], {"results": "No results found"})
        self.assertFalse(tools.SearchWeb.found)

    async def test_kept_ones_do_not_pile_up(self):
        for n in range(tools.KEPT + 5):
            await self.search((200, {"results": [{"title": "t"}]}), query=str(n))
        self.assertEqual(len(tools.SearchWeb.found), tools.KEPT)


class PageTest(unittest.IsolatedAsyncioTestCase):
    def test_settings(self):
        got = model.settings(home(PAGE))
        self.assertEqual((got.url, got.key, got.model, got.apis, got.extra, got.max_tokens), ("http://server/v1", "none", "small", ["echo_experience"], {"top_k": 5}, 500))
        self.assertEqual([t.name for t in got.tools], ["search_web", "calculate", "calendar_day_info"])
        self.assertEqual([t.name for t in model.settings(home({**PAGE, "search_url": None})).tools], ["calculate", "calendar_day_info"])

    def test_without_a_page_the_fork_is_used(self):
        fork = NS(data={"base_url": "http://old/v1/"}, subentries={"a": NS(subentry_type="conversation", title="Echo Home", data={"chat_model": "m", "prompt": "P", "llm_hass_api": ["x"]})})
        got = model.settings(home(extended_openai_conversation=[fork]))
        self.assertEqual((got.url, got.model, got.apis, got.tools), ("http://old/v1", "m", ["x"], []))
        self.assertIsNone(model.settings(home()))

    async def test_what_is_wrong_is_said_at_its_field(self):
        async def ask(change, *answers):
            with patch.object(model, "async_get_clientsession", return_value=Answers(*answers)):
                return await model.problem(None, {**PAGE, **change})
        good = (200, {"data": [{"id": "small"}]})
        self.assertEqual(await ask({}, good), {})
        self.assertEqual(await ask({"model": "big"}, good), {"model": "no_model"})
        self.assertEqual(await ask({}, OSError()), {"url": "no_server"})
        self.assertEqual(await ask({}, (401, {})), {"key": "bad_key"})
        self.assertEqual(await ask({"extra": "[1]"}), {"extra": "bad_extra"})
        self.assertEqual(await ask({"extra": "{"}), {"extra": "bad_extra"})
        self.assertEqual(await ask({"search_url": "search"}), {"search_url": "bad_url"})

    async def test_the_music_helper(self):
        asked = []

        async def ask(client, settings, messages, specs, *, tools):
            asked.append((settings, messages, specs, tools))
            return llm.Message('{"confidence":"low"}', [])

        hass = home(PAGE)
        with patch.object(llm.Client, "ask", ask):
            self.assertEqual(await MusicBackend(hass, "e", None, None, {}).advise({"task": "correct", "query": "M\u00f6tley"}), '{"confidence":"low"}')
        settings, messages, specs, allowed = asked[0]
        self.assertEqual((settings.max_tokens, settings.url, specs, allowed), (model.MUSIC_TOKENS, "http://server/v1", [], False))
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        self.assertEqual(json.loads(messages[1]["content"]), {"task": "correct", "query": "M\u00f6tley"})
        hass.services.async_call.assert_not_awaited()
        with patch.object(llm.Client, "ask", AsyncMock(side_effect=llm.Unreachable)), self.assertLogs(level="WARNING"):
            self.assertEqual(await MusicBackend(hass, "e", None, None, {}).advise({}), "")
        # Without a page: the agent in the file, or nobody.
        self.assertEqual(await MusicBackend(home(), "e", None, None, {}).advise({}), "")
        hass = home()
        hass.services.async_call.return_value = {"response": {"speech": {"plain": {"speech": "x"}}}}
        self.assertEqual(await MusicBackend(hass, "e", "conversation.helper", None, {}).advise({}), "x")


class OwnToolTest(unittest.IsolatedAsyncioTestCase):
    async def test_a_sum_is_not_taken_for_a_change(self):
        hass = NS(config=NS(location_name="Home"), data={}, async_create_background_task=lambda coro, name: asyncio.ensure_future(coro))
        brain, settings = llm.Brain(hass, Owner(hass)), llm.Settings("", "", "", "", [], {}, tools=tools.general(None, None, 5))
        asked = []

        async def ask(settings, sent, specs, *, tools, heard=None, first=None):
            asked.append((sent, [s["name"] for s in specs]))
            if len(asked) == 1:
                return llm.Message("", [("1", "calculate", {"expression": "two plus two"})])
            if len(asked) == 2:
                return llm.Message("", [("2", "calculate", {"expression": "2 + 2"})])
            return llm.Message("Four.", [])

        brain.client.ask = ask
        turn = Turn(profile={"id": "study"}, heard="d", satellite="s", acts="d", raw="x", text="x")
        log = conversation.ChatLog(hass, "c")
        log.async_add_user_content(conversation.UserContent(content="x"))
        with patch.object(llm, "exposed", lambda h: []), patch.object(llm.template, "Template", lambda text, h: NS(async_render=lambda v, parse_result: "P")):
            self.assertEqual(await brain.answer("conversation.echo", turn, NS(text="x", as_llm_context=lambda n: NS(context=None)), log, settings, stream=False), "Four.")
        self.assertEqual(asked[0][1], ["execute_services", "calculate", "calendar_day_info"])
        self.assertIn('"value": "4"', asked[2][0][-1]["content"])
        self.assertEqual((turn.claims, turn.tools), ([], ["calculate", "calculate"]))


class ClaimTest(unittest.IsolatedAsyncioTestCase):
    async def say(self, *replies, text="x"):
        hass = NS(config=NS(location_name="Home"), data={}, async_create_background_task=lambda coro, name: asyncio.ensure_future(coro))
        brain, settings = llm.Brain(hass, Owner(hass)), llm.Settings("", "", "", "", [], {}, tools=tools.general(None, None, 5))
        self.asked, replies = [], list(replies)

        async def ask(settings, sent, specs, *, tools, heard=None, first=None):
            self.asked.append((sent[-1]["content"], tools))
            reply = replies.pop(0)
            return llm.Message(reply, []) if isinstance(reply, str) else llm.Message("", [("1", *reply)])

        brain.client.ask = ask
        turn = Turn(profile={"id": "study"}, heard="d", satellite="s", acts="d", raw=text, text=text)
        log = conversation.ChatLog(hass, "c")
        log.async_add_user_content(conversation.UserContent(content=text))
        with patch.object(llm, "exposed", lambda h: []), patch.object(llm.template, "Template", lambda text, h: NS(async_render=lambda v, parse_result: "P")):
            return await brain.answer("conversation.echo", turn, NS(text=text, as_llm_context=lambda n: NS(context=None)), log, settings, stream=False)

    async def test_what_was_not_done_is_not_said_to_be(self):
        with self.assertLogs(level="WARNING"):
            self.assertEqual(await self.say("I've updated your alarm to skip this Tuesday.", "I have moved it."), llm.NOT_DONE)
        self.assertEqual(self.asked, [("x", True), (llm.NOTHING_DONE, True)])
        with self.assertLogs(level="WARNING"):
            self.assertEqual(await self.say("I have turned on the boost.", ("calculate", {"expression": "2 + 2"}), "Four."), "Four.")
        with self.assertLogs(level="WARNING"):
            self.assertEqual(await self.say("I\u2019ll set that now.", "I cannot do that."), "I cannot do that.")

    async def test_the_rest_of_a_longer_request(self):
        said = {"echo_power": "OK.", "echo_music": "Stopped."}
        text = "Turn off the lights and tell me a joke"
        with patch.object(llm.answers, "sentence", lambda name, *_: said.get(name)):
            self.assertEqual(await self.say(("echo_power", {}), "A horse walks into a bar.", text=text), "A horse walks into a bar.")
            self.assertEqual(self.asked, [(text, True), (llm.MORE, True)])
            # A finished call is not made again, and nothing is claimed that no tool did.
            for reply in (("echo_power", {}), "I have added milk to the list.", ""):
                self.assertEqual(await self.say(("echo_power", {}), reply, text="Turn off the lights and add milk to the list"), llm.twofold.REST)
            self.assertEqual(await self.say(("echo_power", {}), ("echo_music", {"action": "stop"}), text="Turn off the lights and stop the jazz"), "Stopped.")
            self.assertEqual(await self.say(("echo_power", {}), ("calculate", {"expression": "2 + 2"}), "Four.", text="Turn off the lights and work out two and two"), "Four.")
            for text in ("Turn off the lights", "Play Simon and Garfunkel"):
                self.assertEqual(await self.say(("echo_power", {}), text=text), "OK.")

    async def test_other_ways_to_claim(self):
        for claim in ('Your alarm is set for 7 AM.', 'I set it for 7 AM.', "I've snoozed it for 10 minutes.", 'Done.', 'The lights have been turned off.', 'I turned off the lights.'):
            with self.assertLogs(level="WARNING"):
                self.assertEqual(await self.say(claim, claim), llm.NOT_DONE, claim)
        # Looking something up does not make the rest done.
        text = "Turn off the lights and work out two and two"
        with self.assertLogs(level="WARNING"):
            self.assertEqual(await self.say(("calculate", {"expression": "2 + 2"}), ("calculate", {"expression": "2 + 3"}), "Four. I've turned off the lights.", text=text), llm.NOT_DONE)

    async def test_the_same_call_in_other_words_is_not_made_again(self):
        with patch.object(llm.answers, "sentence", lambda name, *_: "OK."):
            self.assertEqual(await self.say(("echo_timer", {"operation": "add", "seconds": 300}), ("echo_timer", {"operation": "add", "seconds": 300, "name": None}),
                                            text="Turn off the lights and add five minutes to my timer"), "OK. " + llm.twofold.REST if False else llm.twofold.REST)

    async def test_a_date_that_was_looked_up_can_still_be_used(self):
        with self.assertLogs(level="WARNING"):
            self.assertEqual(await self.say(("calculate", {"expression": "2 + 2"}), "I have noted that. I will not set an alarm for that day.", ("calculate", {"expression": "3 + 3"}), "Six."), "Six.")
        self.assertEqual([tools for _, tools in self.asked], [True, True, True, False])

    async def test_plain_answers_are_left_alone(self):
        for text in ("Paris is the capital of France.", "The lights are on.", "I can only boost it for one hour.", "I will not be able to do that.", "I have no list of that.",
                     "I am sorry, I cannot turn that off.", "You're welcome.", "I'll be here.", "The TV has been on since 6 PM.", "Yes, the heating has been on since this morning.", "I turned them off earlier."):
            self.assertEqual(await self.say(text), text)
            self.assertEqual(len(self.asked), 1)


class SoundTest(unittest.IsolatedAsyncioTestCase):
    async def test_which_level(self):
        said = []

        class Processor:
            _streamed_response_text = False

            async def text_to_speech(self, tts_input, override_media_path=None):
                said.append((tts_input, type(tts_input), override_media_path and override_media_path.name))

        module = NS(_DefaultPipelineProcessor=Processor)
        with patch.dict("sys.modules", {"homeassistant.components.assist_pipeline.default_pipeline": module}):
            brief.install()
            once = Processor.text_to_speech
            brief.install()
        self.assertIs(Processor.text_to_speech, once)

        async def play(hass, answer, streamed=False):
            speaker = Processor()
            speaker.host, speaker._streamed_response_text = NS(hass=hass), streamed
            await speaker.text_to_speech(answer)
            return said.pop()

        old = home()
        old.data[brief.FORK_LEVEL] = "loud"
        self.assertEqual(await play(home(PAGE), brief.reply("OK.")), ("OK.", str, "brief_quiet.mp3"))
        self.assertEqual(await play(old, brief.reply("OK.")), ("OK.", str, "brief_loud.mp3"))
        self.assertEqual(await play(home(), brief.reply("OK.")), ("OK.", str, None))
        self.assertEqual(await play(home({**PAGE, "action_sound": "off"}), brief.reply("OK.")), ("OK.", str, None))
        self.assertEqual(await play(home(PAGE), brief.reply("Volume 30.")), ("Volume 30.", str, None))
        self.assertEqual(await play(home(PAGE), brief.reply("OK."), streamed=True), ("OK.", str, None))

    def test_the_sounds_are_there(self):
        folder = brief.Path(brief.__file__).parent / "voice" / "sounds"
        self.assertEqual({p.name for p in folder.iterdir()}, {f"brief_{name}.mp3" for name in brief.LEVELS})


if __name__ == "__main__":
    unittest.main()
