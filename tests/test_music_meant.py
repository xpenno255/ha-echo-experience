"""Music that was not found, asked of an AI task."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, Mock, patch
from types import SimpleNamespace as NS

import test_experience
from custom_components.echo_experience import music_meant
from custom_components.echo_experience.voice import model

SONG = {'name': 'Supermassive Black Hole', 'uri': 'library://track/7', 'artists': [{'name': 'Muse'}]}
SAID = 'play the Muse song from Twilight'


def answer(*rows, before='It was in the film.\n'):
    return {'data': before + json.dumps({'candidates': [dict(zip(('kind', 'title', 'artist'), r)) for r in rows]})}


def house(reply):
    call = AsyncMock(side_effect=reply) if callable(reply) or isinstance(reply, Exception) else AsyncMock(return_value=reply)
    return NS(services=NS(async_call=call))


async def library(fields):
    if not fields['library_only']:
        raise AssertionError('only the library may be searched')
    return {'tracks': [SONG]} if fields['media_type'] == ['track'] else {}


class ReadingTest(unittest.TestCase):
    def test_an_answer_can_hold_anything(self):
        good = ('track', 'Thriller', 'Michael Jackson')
        self.assertEqual(music_meant.candidates(answer(good)['data']), [good])
        self.assertEqual(music_meant.candidates('```json\n' + answer(good, before='')['data'] + '\n```'), [good])
        self.assertEqual(music_meant.candidates(answer(('artist', 'Muse', 'Muse'))['data']), [('artist', 'Muse', '')])
        self.assertEqual(len(music_meant.candidates(answer(*[good] * 9)['data'])), 3)
        for bad in (('playlist', 'Mix', 'Me'), ('track', 'Thriller', ''), ('track', 'Thriller', None), ('track', '', 'Muse'), ('track', 5, 'Muse'),
                    ('track', 'library://track/1', 'Muse'), ('track', 'a' * 400, 'Muse')):
            self.assertEqual(music_meant.candidates(answer(bad)['data']), [], bad)
        for text in (None, {}, '', 'no idea', '{"candidates": 5}', '{"candidates": [5, null]}', '{"candidates": [', '[]'):
            self.assertEqual(music_meant.candidates(text), [], text)


class ResolveTest(unittest.IsolatedAsyncioTestCase):
    async def resolve(self, hass, search=library, cache=None):
        return await music_meant.resolve(hass, search, 'ai_task.big', SAID, None, {} if cache is None else cache)

    async def test_the_first_one_in_the_library_is_played_and_said(self):
        hass = house(answer(('track', 'Decode', 'Paramore'), ('track', 'Supermassive black hole', 'Muse')))
        found = await self.resolve(hass)
        self.assertEqual((found['match']['uri'], found['media_type']), (SONG['uri'], 'track'))
        self.assertEqual(found['say'], 'Playing Supermassive Black Hole by Muse.')
        sent = hass.services.async_call.call_args
        self.assertEqual(sent.args[:2], ('ai_task', 'generate_data'))
        self.assertTrue(sent.args[2]['instructions'].endswith(json.dumps(SAID)))

    async def test_an_album_named_after_its_artist(self):
        async def albums(fields):
            return {'albums': [{'name': 'Metallica', 'uri': 'library://album/3', 'artists': [{'name': 'Metallica'}]}]}
        found = await self.resolve(house(answer(('album', 'The Black Album', 'Jay-Z'), ('album', 'Metallica', 'Metallica'))), albums)
        self.assertEqual((found['match']['uri'], found['say']), ('library://album/3', 'Playing the album Metallica.'))

    async def test_nothing_similar_is_played(self):
        for row in (('track', 'Supermassive Black Holes', 'Muse'), ('track', 'Supermassive Black Hole', 'Queen'), ('album', 'Supermassive Black Hole', 'Muse')):
            self.assertIsNone(await self.resolve(house(answer(row))), row)

    async def test_no_answer_is_as_if_it_was_not_asked(self):
        async def slow(*a, **k):
            await asyncio.sleep(5)
        with patch.object(music_meant, 'LIMIT', .01):
            self.assertIsNone(await self.resolve(house(slow)))
        self.assertIsNone(await self.resolve(house(RuntimeError('down'))))
        self.assertIsNone(await self.resolve(house(None)))
        self.assertIsNone(await self.resolve(house(answer(('track', 'Thriller', 'Michael Jackson'))), AsyncMock(side_effect=RuntimeError)))

    async def test_a_new_search_is_stopped_with_the_request(self):
        async def cancelled(*a, **k):
            raise asyncio.CancelledError
        with self.assertRaises(asyncio.CancelledError):
            await self.resolve(house(cancelled))

    async def test_the_same_words_are_asked_once(self):
        hass, cache = house(answer()), {}
        for _ in range(2):
            self.assertIsNone(await self.resolve(hass, cache=cache))
        self.assertEqual(hass.services.async_call.await_count, 1)
        with patch.object(music_meant.time, 'monotonic', return_value=cache['meant'][1] + 61):
            await self.resolve(hass, cache=cache)
        self.assertEqual(hass.services.async_call.await_count, 2)


class PageTest(unittest.TestCase):
    def test_off_until_it_is_chosen(self):
        hass = NS(services=NS(has_service=Mock(return_value=True)))
        for page, wanted in ((None, None), ({}, None), ({'music_ai': ''}, None), ({'music_ai': 'ai_task.big'}, 'ai_task.big')):
            with patch.object(model, 'page', return_value=page):
                self.assertEqual(model.asks_about_music(hass), wanted)
        hass.services.has_service.return_value = False
        with patch.object(model, 'page', return_value={'music_ai': 'ai_task.big'}):
            self.assertIsNone(model.asks_about_music(hass))


class RequestTest(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = test_experience.RuntimeTest.asyncSetUp

    async def ask(self, args, *, entity='ai_task.big', said=SAID, owned=()):
        p = self.profiles[1]
        p.update(music_assistant_entry='ma')
        asked = []

        async def call(domain, service, data=None, **kwargs):
            if (domain, service) == ('music_assistant', 'search'):
                named = [t for t in owned if t['name'].casefold() == data['name'].casefold()]
                return {'tracks': named or ([SONG] if data['name'].casefold() == 'supermassive black hole' else [])} if data['media_type'] == ['track'] else {}
            if domain == 'ai_task':
                asked.append(data)
                return answer(('track', 'Supermassive Black Hole', 'Muse'))
        self.hass.services.async_call = AsyncMock(side_effect=call)
        module = test_experience.module
        with patch.object(module.model, 'asks_about_music', return_value=entity), patch.object(module, 'user_said', return_value=said):
            result = await self.runtime.music(p, {'action': 'play', 'media_type': 'track', **args})
        played = [c.args[2]['media_id'] for c in self.hass.services.async_call.call_args_list if c.args[:2] == ('music_assistant', 'play_media')]
        return result, played, asked

    async def test_what_was_meant_is_played_and_said(self):
        result, played, asked = await self.ask({'query': 'Twilight', 'artist': 'Muse'})
        self.assertEqual((played, len(asked)), ([SONG['uri']], 1))
        self.assertEqual((result['status'], result['say']), ('request_accepted', 'Playing Supermassive Black Hole by Muse.'))

    async def test_a_song_that_is_found_is_never_sent(self):
        mine = {'name': 'Twilight', 'uri': 'library://track/1', 'artists': [{'name': 'Muse'}]}
        result, played, asked = await self.ask({'query': 'Twilight', 'artist': 'Muse'}, owned=[mine])
        self.assertEqual((played, asked), ([mine['uri']], []))
        self.assertNotIn('say', result)

    async def test_off_or_without_the_words_nothing_is_asked(self):
        for more in ({'entity': None}, {'said': ''}):
            result, played, asked = await self.ask({'query': 'Twilight', 'artist': 'Muse'}, **more)
            self.assertEqual((result['status'], played, asked), ('not_found', [], []), more)


if __name__ == '__main__':
    unittest.main()
