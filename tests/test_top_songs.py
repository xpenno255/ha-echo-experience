"""Someone's most popular songs, and an artist nobody named."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock
import test_experience
from custom_components.echo_experience import top_songs
from custom_components.echo_experience.local_music import music_request
from custom_components.echo_experience.music import artist_unsaid


class PhraseTest(unittest.TestCase):
    def test_asked_for(self):
        for said, wanted in {
            "Play top songs by Guns N' Roses.": ("guns n' roses", 25, False),
            'Alexa, play the top ten songs by Queen in the kitchen, please.': ('queen', 10, False),
            'play Guns N Roses top songs': ('guns n roses', 25, False),
            "play Queen's top ten": ('queen', 10, False),
            'shuffle the most popular tracks by Metallica': ('metallica', 25, True),
            'put on some of the biggest hits of The 1975': ('the 1975', 25, False),
            'play the best song by Oasis': ('oasis', 1, False),
        }.items():
            self.assertEqual(top_songs.request(said), wanted, said)

    def test_not_asked_for(self):
        for said in ('play the best songs of the eighties', 'play the best songs of 2010', "play today's top hits",
                     'play the UK top 40', 'play my top songs', 'play top songs', 'play Greatest Hits by Queen',
                     'play Greatest Hits Radio', 'play Best Song Ever by One Direction', 'play Queen',
                     'play the playlist Top Songs by Queen', 'play Top of the World by The Carpenters', ''):
            self.assertIsNone(top_songs.request(said), said)

    def test_greatest_hits_only_when_there_is_no_such_album(self):
        self.assertEqual(top_songs.request("play Queen's greatest hits", greatest=True), ('queen', 25, False))
        self.assertIsNone(top_songs.request('play Greatest Hits Radio', greatest=True))

    def test_name_between_the_words_needs_the_model(self):
        self.assertEqual(top_songs.asked('play the top five Queen songs', {'media_type': 'artist', 'query': 'Queen'}), ('queen', 5, False))
        self.assertIsNone(top_songs.asked('play the best rock songs', {'media_type': 'playlist', 'query': 'Rock'}))
        self.assertIsNone(top_songs.asked('play the best rock songs', {'query': 'Classic hits'}))

    def test_whose_spelling(self):
        self.assertEqual(top_songs.performer({'artist': "Guns N' Roses", 'query': 'top songs'}, 'guns n roses'), "Guns N' Roses")
        self.assertEqual(top_songs.performer({'query': 'Queen'}, 'queen and set the volume to 20'), 'Queen')
        self.assertEqual(top_songs.performer({'artist': 'Someone Else'}, 'queen'), 'queen')

    def test_left_to_the_model_by_the_rules(self):
        self.assertIsNone(music_request('play top hits by queen'))
        self.assertIsNotNone(music_request('play greatest hits by queen'))

    def test_artist_unsaid(self):
        self.assertTrue(artist_unsaid('Alexa, play Private Album in here, please.', 'Private Album'))
        self.assertFalse(artist_unsaid('play Private Album by Private Band', 'Private Album'))
        self.assertFalse(artist_unsaid('', 'Private Album'))
        self.assertFalse(artist_unsaid('play the Private Band one, Private Album', 'Private Album'))


class ResolveTest(unittest.IsolatedAsyncioTestCase):
    def backend(self, tracks):
        return SimpleNamespace(catalog=AsyncMock(return_value=[]), advise=None, top_tracks=AsyncMock(return_value=tracks))

    async def test_order_count_and_repeats(self):
        search = AsyncMock(return_value={'artists': [{'uri': 'library://artist/1', 'name': 'Private Band'}]})
        backend = self.backend([{'uri': 'library://track/1', 'name': 'One'}, {'uri': 'library://track/2', 'name': 'One (Remastered)'},
                                {'uri': 'library://track/3', 'name': 'Gone', 'available': False},
                                {'uri': 'library://track/4', 'name': 'Two'}, {'uri': 'library://track/5', 'name': 'Three'}])
        found = await top_songs.resolve(search, backend, 'private band', 2)
        self.assertEqual(found['tracks'], ['library://track/1', 'library://track/4'])
        self.assertEqual(found['media_type'], 'artist')
        backend.top_tracks.assert_awaited_once_with('library://artist/1')

    async def test_no_list_is_said(self):
        search = AsyncMock(return_value={'artists': [{'uri': 'library://artist/1', 'name': 'Private Band'}]})
        found = await top_songs.resolve(search, self.backend([]), 'private band', 25)
        self.assertEqual((found['status'], found['say']), ('not_found', 'I have no list of top songs for Private Band.'))

    async def test_unknown_artist_is_said(self):
        found = await top_songs.resolve(AsyncMock(return_value={}), self.backend([]), 'Private Band', 25)
        self.assertEqual(found['say'], "I couldn't find any songs by Private Band.")
