"""Resolution must tolerate speech formatting without silently playing a cover."""
import unittest
from unittest.mock import AsyncMock
import test_experience
from custom_components.echo_experience.music import resolve_music, resolve_other_kind, key, library_station, artist_args, words

from custom_components.echo_experience.music_fallback import resolve_with_fallback


def track(uri='library://track/339', artist='Guns N’ Roses', album='Appetite for Destruction', version=''):
    return {'uri':uri, 'name':'Sweet Child O’ Mine', 'artists':[{'name':artist}],
            'album':{'name':album}, 'version':version}


class ResolverTest(unittest.IsolatedAsyncioTestCase):
    def test_artist_without_a_query(self):
        wanted={'action':'play','media_type':'artist','query':'Private Band'}
        for args in ({'media_type':'artist'},{'media_type':'artist','query':'Music'},{'query':''},{}):
            self.assertEqual(artist_args({'action':'play','artist':'Private Band',**args}),wanted,args)
        for args in ({'media_type':'track','artist':'X'},{'media_type':'track','artist':'X','query':'Music'},{'artist':'X','query':'Music'},
                     {'artist':'X','album':'Y'},{'media_type':'artist','query':'Y','artist':'X'},{'media_type':'artist'}):
            self.assertEqual(artist_args(args),args)

    async def test_punctuation_case_and_spoken_alias(self):
        for title, artist in [('sweet child o mine','Guns N Roses'),
                              ("Sweet Child O' Mine", "Guns N' Roses"),
                              ('Sweet Child of Mine','Guns and Roses')]:
            with self.subTest(title=title):
                search=AsyncMock(return_value={'tracks':[track()]})
                result=await resolve_music(search,title,'track',artist)
                self.assertEqual(result['match']['uri'],'library://track/339')

    async def test_an_album_that_was_not_called_one(self):
        album={'uri':'library://album/2','name':'Appetite for Destruction','artists':[{'name':"Guns N' Roses"}]}
        async def catalog(fields):
            return {'albums':[album],'tracks':[track()]}
        async def find(spoken,query='Appetite for Destruction',kind='track',artist="Guns N' Roses",**more):
            result=await resolve_with_fallback(catalog,AsyncMock(return_value=[]),None,query,kind,artist,spoken=spoken,**more)
            return result['status'],result.get('media_type'),result.get('match',{}).get('uri')
        said="play Appetite for Destruction by Guns N' Roses"
        self.assertEqual(await find(said),('matched','album','library://album/2'))
        self.assertEqual(await find("play Sweet Child O' Mine",query="Sweet Child O' Mine",kind='album'),('matched','track','library://track/339'))
        # A song of that name comes first, and nobody gets a kind they did not ask for or another band's record.
        self.assertEqual((await find("play Sweet Child O' Mine",query="Sweet Child O' Mine"))[2],'library://track/339')
        self.assertEqual((await find("play the song Appetite for Destruction by Guns N' Roses"))[0],'not_found')
        self.assertEqual((await find(said,artist='Somebody Else'))[0],'not_found')
        self.assertEqual((await find(''))[0],'not_found')
        self.assertIsNone(await resolve_other_kind(catalog,'Appetite for Destruction','track',said,album='Greatest Hits'))
        self.assertIsNone(await resolve_other_kind(catalog,'Appetite for Destruction','artist',said))

    async def test_an_album_with_songs_added_to_its_name(self):
        performer=[{'name':'Michael Bubl\u00e9'}]
        async def search(data):
            return {'albums':[{'uri':'library://album/3','name':'Christmas','artists':performer}],'tracks':[{'uri':'library://track/4','name':'Love','artists':performer}]}
        async def find(query,artist='Michael Bubl\u00e9'):
            result=await resolve_music(search,query,'artist',artist)
            return result['status'],result.get('media_type'),result.get('match',{}).get('uri')
        self.assertEqual(await find('Christmas songs'),('matched','album','library://album/3'))
        for query,artist in (('Love songs','Michael Bubl\u00e9'),('Christmas songs','Somebody Else'),('Songs','Michael Bubl\u00e9')):
            self.assertEqual((await find(query,artist))[0],'not_found',query)

    async def test_artist_and_title_given_as_one_name(self):
        def item(kind,number,name,artist):
            return {'uri':f'library://{kind}/{number}','name':name,'artists':[{'name':artist}]}
        albums=[item('album',1,'Christmas','Michael Bubl\u00e9'),item('album',2,'Christmas','Somebody Else'),item('album',3,'Black Sabbath','Black Sabbath'),item('album',4,'Christmas Hits','Michael')]
        tracks=[item('track',5,'Home','Michael Bubl\u00e9')]
        artists=[{'name':n,'uri':'library://artist/'+n} for n in ('Michael Bubl\u00e9','Somebody Else','Black Sabbath','Michael')]
        asked=[]
        async def search(data):
            # As Music Assistant does: a name is looked for whole, not word by word.
            asked.append(data)
            by=data.get('artist')
            pick=lambda rows:[r for r in rows if data['name'].casefold() in r['name'].casefold() and (not by or by.casefold()==r['artists'][0]['name'].casefold())]  # noqa: E731
            return {'albums':pick(albums) if 'album' in data['media_type'] else [],'tracks':pick(tracks) if 'track' in data['media_type'] else [],
                    'artists':[a for a in artists if data['name'].casefold()==words(a['name'])] if 'artist' in data['media_type'] else []}
        async def find(query,kind='album',artist='',album='',spoken='play the album Michael Bubl\u00e9 Christmas'):
            result=await resolve_with_fallback(search,AsyncMock(return_value=[]),None,query,kind,artist,album,spoken=spoken)
            return result.get('match',{}).get('uri')
        # The four ways in which the language model sent one and the same request.
        for args in (('Michael Bubl\u00e9 Christmas','album'),('Michael Bubl\u00e9 Christmas','album','Michael Bubl\u00e9'),('Michael Bubl\u00e9 Christmas','album','','Christmas'),('Christmas by Michael Bubl\u00e9','album')):
            self.assertEqual(await find(*args),'library://album/1',args)
        self.assertEqual(await find('Michael Bubl\u00e9 Christmas','track',spoken='play Michael Bubl\u00e9 Christmas'),'library://album/1')
        self.assertEqual(await find('Michael Bubl\u00e9 Home','track',spoken='play Michael Bubl\u00e9 Home'),'library://track/5')
        for query,artist in (("Michael Bubl\u00e9's Christmas",''),('Michael Bubl\u00e9\u2019s Christmas',''),("Michael Bubl\u00e9's Christmas",'Michael Bubl\u00e9'),("Black Sabbath's Black Sabbath",'')):
            self.assertEqual(await find(query,'album',artist),'library://album/3' if 'Black' in query else 'library://album/1',query)
        self.assertIsNone(await find("Mariah Carey's Christmas",'album'))
        # Every word has to be accounted for, by an artist of that name and a title of that name.
        for query,artist in (('Michael Bubl\u00e9 Christmas Party',''),('Michael Bolton Christmas',''),('Michael Bubl\u00e9',''),('Michael Bubl\u00e9 Christmas','Mariah Carey')):
            self.assertIsNone(await find(query,'album',artist),query)
        self.assertIsNone(await find('Michael Bubl\u00e9 Christmas','track',spoken='play the song Michael Bubl\u00e9 Christmas'))
        asked.clear()
        self.assertEqual(await find('Christmas','album','Michael Bubl\u00e9'),'library://album/1')
        self.assertEqual(len(asked),1)  # nothing more to look up when the name is found as given

    async def test_alias_retries_normalized_search(self):
        search=AsyncMock(side_effect=[{'tracks':[]},{'tracks':[track()]}])
        result=await resolve_music(search,'Sweet Child of Mine','track','Guns and Roses')
        self.assertEqual(result['status'],'matched')
        data=search.call_args.args[0]
        self.assertEqual((data['name'],data['artist']),('sweet child o mine','guns n roses'))

    async def test_album_number(self):
        item={'uri':'library://album/25','name':'Use Your Illusion II','artists':[{'name':'Guns N’ Roses'}]}
        search=AsyncMock(side_effect=[{'albums':[]},{'albums':[item]}])
        result=await resolve_music(search,'Use Your Illusion two','album','Guns and Roses')
        self.assertEqual(result['match']['uri'],'library://album/25')
        self.assertEqual(search.call_args.args[0]['name'],'use your illusion ii')

    async def test_cover_rejected_when_artist_specified(self):
        search=AsyncMock(return_value={'tracks':[track(artist='Another Band')]})
        result=await resolve_music(search,'Sweet Child O Mine','track','Guns N Roses')
        self.assertEqual(result['status'],'not_found')

    async def test_two_artists_require_clarification(self):
        search=AsyncMock(return_value={'tracks':[track(),track('library://track/2',artist='Another Band')]})
        result=await resolve_music(search,'Sweet Child O Mine','track')
        self.assertEqual(result['status'],'needs_clarification')
        self.assertEqual(len(result['choices']),2)

    async def test_album_and_version_are_respected(self):
        search=AsyncMock(return_value={'tracks':[track(),track('library://track/2',album='Live Era',version='Live')]})
        result=await resolve_music(search,'Sweet Child O Mine','track','Guns N Roses')
        self.assertEqual(result['match']['uri'],'library://track/339')
        result=await resolve_music(search,'Sweet Child O Mine','track','Guns N Roses','Live Era','live')
        self.assertEqual(result['match']['uri'],'library://track/2')

    async def test_provider_fallback_only_after_library(self):
        async def search(data):
            return {'tracks':[] if data['library_only'] else [track()]}
        result=await resolve_music(search,'Sweet Child O Mine','track','Guns N Roses')
        self.assertEqual(result['status'],'matched')

    async def test_artist_type_with_song_and_performer_recovers(self):
        async def search(data):
            return {'tracks': [track()]} if data['media_type'] == ['track'] else {'albums': []}
        result=await resolve_music(search,'Sweet Child of Mine','artist',"Guns N' Roses")
        self.assertEqual(result['status'],'matched')
        self.assertEqual(result['media_type'],'track')
        self.assertEqual(result['match']['uri'],'library://track/339')

    async def test_conflicting_type_does_not_choose_song_over_album(self):
        async def search(data):
            if data['media_type'] == ['track']:return {'tracks':[track()]}
            return {'albums':[{'uri':'library://album/other','name':'Sweet Child O Mine','artists':[{'name':'Guns N Roses'}]}]}
        result=await resolve_music(search,'Sweet Child O Mine','artist','Guns N Roses')
        self.assertEqual(result['status'],'needs_clarification')
        self.assertEqual({c['media_type'] for c in result['choices']},{'track','album'})

    async def test_artist_with_redundant_filter_is_valid(self):
        search=AsyncMock(return_value={'artists':[{'uri':'library://artist/3','name':'Guns N’ Roses'}]})
        result=await resolve_music(search,'Guns and Roses','artist','Guns N Roses')
        self.assertEqual(result['status'],'matched')
        self.assertNotIn('artist',search.call_args.args[0])

    async def test_unknown_type_does_not_guess(self):
        search=AsyncMock()
        self.assertEqual((await resolve_music(search,'Something',None))['status'],'needs_clarification')
        search.assert_not_called()

    def test_no_substring_or_unsafe_fuzzy_matching(self):
        self.assertNotEqual(key('Hello','track'),key('Hello Again','track'))
        self.assertEqual(key('AC/DC','artist'),key('AC DC','artist'))
        self.assertEqual(key('Beyoncé','artist'),key('Beyonce','artist'))
        self.assertNotEqual(key('Guns','artist'),key('Guns N Roses','artist'))


class PlaybackTest(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = test_experience.RuntimeTest.asyncSetUp
    async def test_resolved_uri_used_on_correct_speaker(self):
        p=self.profiles[1];p['music_assistant_entry']='bedroom-ma'
        self.hass.services.async_call.return_value={'tracks':[track()]}
        result=await self.runtime.music(p,{'action':'play','query':'Sweet Child of Mine','artist':'Guns and Roses','media_type':'track'})
        calls=self.hass.services.async_call.call_args_list
        search=next(c for c in calls if c.args[:2]==('music_assistant','search'))
        play=next(c for c in calls if c.args[:2]==('music_assistant','play_media'))
        self.assertEqual(search.args[2]['config_entry_id'],'bedroom-ma')
        self.assertEqual(play.args[2]['entity_id'],'media_player.bedroom')
        self.assertEqual(play.args[2]['media_id'],'library://track/339')
        self.assertEqual(result['status'],'request_accepted')

    async def test_ambiguous_play_does_not_change_queue(self):
        p=self.profiles[0];p['music_assistant_entry']='kitchen-ma'
        self.hass.services.async_call.return_value={'tracks':[track(),track('library://track/2',artist='Another Artist')]}
        result=await self.runtime.music(p,{'action':'play','query':'Sweet Child O Mine','media_type':'track'})
        self.assertEqual(result['status'],'needs_clarification')
        self.assertFalse(any(c.args[:2]==('music_assistant','play_media') for c in self.hass.services.async_call.call_args_list))

    async def test_search_never_plays(self):
        p=self.profiles[0];p['music_assistant_entry']='kitchen-ma'
        self.hass.services.async_call.return_value={'tracks':[track()]}
        result=await self.runtime.music(p,{'action':'search','query':'Sweet Child O Mine','media_type':'track'})
        self.assertEqual(result['status'],'matched')
        self.assertTrue(all(c.args[:2]==('music_assistant','search') for c in self.hass.services.async_call.call_args_list))

    async def test_actual_failed_play_arguments_recover_correct_type(self):
        p=self.profiles[0];p['music_assistant_entry']='kitchen-ma'
        async def service(domain, action, data, **kwargs):
            if action=='search':
                return {'tracks':[track()]} if data['media_type']==['track'] else {'albums':[]}
        self.hass.services.async_call.side_effect=service
        await self.runtime.music(p,{'action':'play','artist':"Guns N' Roses",'media_type':'artist','query':'Sweet Child of Mine'})
        call=next(c for c in self.hass.services.async_call.call_args_list if c.args[:2]==('music_assistant','play_media'))
        self.assertEqual(call.args[2]['media_id'],'library://track/339')
        self.assertEqual(call.args[2]['media_type'],'track')
        self.assertEqual(call.args[2]['entity_id'],'media_player.kitchen')

    async def test_radio_path_preserved(self):
        await self.runtime.music(self.profiles[0],{'action':'play','query':'BBC Radio 2','media_type':'radio'})
        call=next(c for c in self.hass.services.async_call.call_args_list if c.args[:2]==('music_assistant','play_media'))
        self.assertEqual(call.args[2]['media_id'],'BBC Radio 2')


class StationTest(unittest.IsolatedAsyncioTestCase):
    """A saved station is found by its exact name, with or without a spoken "radio"; nothing else ever matches."""
    async def test_exact_name_with_or_without_spoken_radio(self):
        smooth={'uri':'library://radio/2','name':'Smooth Relax'}
        for query in ['Smooth Relax','smooth relax','Smooth Relax radio','smooth relax station']:
            with self.subTest(query=query):
                search=AsyncMock(side_effect=lambda f:{'radio':[smooth]} if f['name'].lower()=='smooth relax' else {'radio':[]})
                self.assertEqual((await library_station(search,query))['uri'],'library://radio/2')
                self.assertTrue(all(c.args[0]['library_only'] and c.args[0]['media_type']==['radio'] for c in search.call_args_list))
        search=AsyncMock(return_value={'radio':[{'uri':'library://radio/1','name':'Absolute Radio'}]})
        self.assertEqual((await library_station(search,'absolute radio'))['uri'],'library://radio/1')

    async def test_near_misses_and_empty_results_are_none(self):
        search=AsyncMock(return_value={'radio':[{'uri':'library://radio/2','name':'Smooth Relax'}]})
        self.assertIsNone(await library_station(search,'Smooth Radio'))
        self.assertIsNone(await library_station(search,'Relax'))
        self.assertIsNone(await library_station(AsyncMock(return_value={}),'Smooth Relax'))
        self.assertIsNone(await library_station(AsyncMock(return_value=None),'Smooth Relax'))
