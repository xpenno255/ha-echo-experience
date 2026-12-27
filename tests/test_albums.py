"""Use the original Echo Home tool calls with playback mocked out."""
from datetime import date
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from homeassistant.components.conversation.chat_log import current_chat_log
import test_experience
from custom_components.echo_experience.albums import album_args, latest

ARTIST = {'name': 'Royal Blood', 'uri': 'library://artist/1'}
ALBUM = dict(name='Dead Company', artists=[ARTIST], uri='library://album/2', year=2026, album_type='album')
OLDER = dict(ALBUM, name='Older', uri='library://album/1', year=2023)


class AlbumTest(IsolatedAsyncioTestCase):
    asyncSetUp = test_experience.RuntimeTest.asyncSetUp

    def test_recent_phrases_and_filters(self):
        for text in ("Play Royal Blood's latest album", 'Play the most recent album by Royal Blood.',
                     'Play the newest studio album from Royal Blood', 'Play the latest Royal Blood album'):
            args, recent = album_args({'query': 'Royal Blood'}, text)
            self.assertTrue(recent)
            self.assertEqual(args['artist'], 'Royal Blood')
        with self.assertRaises(ValueError):
            album_args({}, 'Play the latest album')
        track = dict(media_type='track', query='Title', album='Dead Company')
        self.assertEqual(album_args(track, 'Play Title from Dead Company'), (track, False))

    def test_latest_that_nobody_said(self):
        invented = dict(media_type='album', query='latest', artist='Royal Blood')
        for text in ('Alexa, stick the Royal Blood Dead Company album on in here.', "Put Royal Blood's Dead Company album on",
                     'Could we have the album Royal Blood Dead Company on while I cook.', 'Play the album Dead Company by Royal Blood',
                     'I want the album Royal Blood Dead Company please'):
            args, recent = album_args(invented, text)
            self.assertEqual((args['query'], recent), ('dead company', False), text)
        for text in ('Play an album by Royal Blood', 'Put the Royal Blood album on', 'Play the album by Royal Blood please'):
            self.assertEqual(album_args(invented, text), (invented, False), text)
        self.assertEqual(album_args(invented, 'Play something new by Royal Blood off an album')[0]['query'], 'latest')
        self.assertTrue(album_args(invented, '')[1])

    def test_album_type_edition_dates_and_ties(self):
        def resolve(*items):
            return latest([OLDER, *items], 'Royal Blood', date(2026, 12, 13))
        for extra in [dict(album_type=t) for t in ('single', 'ep', 'live', 'compilation', 'unknown')] + [
                dict(year=2027), dict(version='Deluxe'), dict(available=False), dict(artists=[dict(name='Other')])]:
            self.assertEqual(resolve({**ALBUM, **extra})['match']['name'], 'Older')
        self.assertEqual(resolve(dict(ALBUM, year=None))['status'], 'not_found')
        self.assertEqual(resolve(dict(ALBUM, year=2023))['status'], 'needs_clarification')
        same_year = dict(ALBUM, name='Earlier', uri='third', metadata={'release_date':'2026-01-01'})
        self.assertEqual(resolve(same_year, dict(ALBUM, metadata={'release_date':'2026-04-01'}))['match']['name'],
                         'Dead Company')

    async def request(self, text, args, albums):
        p = self.profiles[1]
        p.update(area_id='study', music_assistant_entry='study-ma')
        self.runtime.assist_areas = {'study'}
        async def service(domain, action, fields, **kwargs):
            if action == 'search':
                return {'artists':[ARTIST], 'albums':[ALBUM]}
        self.hass.services.async_call.side_effect = service
        with current_chat_log.set(NS(content=[NS(role='user', content=text)])), patch.object(
                test_experience.module.MusicBackend, 'catalog', AsyncMock(return_value=albums)):
            return await self.runtime.music(p, {'action':'play', 'media_type':'album', **args})

    async def test_dead_company_without_query(self):
        await self.request('Play the album Dead Company by Royal Blood.',
                           dict(album='Dead Company', artist='Royal Blood'), [])
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['media_id'], ALBUM['uri'])

    async def test_missing_release_qualifier_in_model_call(self):
        await self.request('Play the most recent album by Royal Blood.', dict(query='Royal Blood'), [OLDER, ALBUM])
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['media_id'], ALBUM['uri'])

    async def test_no_albums_no_queue_change(self):
        await self.request('Play the latest album by Royal Blood.', dict(query='Royal Blood'), [])
        self.assertTrue(all(c.args[1] == 'search' for c in self.hass.services.async_call.call_args_list))
