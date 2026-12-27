"""Read-only Music Assistant catalog and a tool-free music advisor."""
import asyncio
import json
import logging
import time
from contextlib import nullcontext

from .voice import model

_LOGGER = logging.getLogger(__name__)


class MusicBackend:
    def __init__(self, hass, entry_id, agent_id, context, cache, timing=None):
        self.hass, self.entry_id, self.agent_id = hass, entry_id, agent_id
        self.context, self.cache = context, cache
        self.timing = timing

    async def catalog(self, kind, artist_uri=None):
        cache_key = (self.entry_id, kind, artist_uri)
        if kind == 'releases':
            cache_key += (getattr(self.context, 'user_id', None),)
        cached = self.cache.get(cache_key)
        if cached and time.monotonic() - cached[0] < 300:
            if self.timing:
                fields = self.timing.fields
                fields['catalog_hits'] = fields.get('catalog_hits', 0) + 1
            return cached[1]
        with self.timing.stage('catalog') if self.timing else nullcontext():
            return await self._fetch(kind, artist_uri, cache_key)

    async def top_tracks(self, artist_uri):
        """An artist's songs as Music Assistant ranks them, most popular first; empty when it has no ranking."""
        with self.timing.stage('catalog') if self.timing else nullcontext():
            try:
                async with asyncio.timeout(8):
                    from homeassistant.components.music_assistant.helpers import get_music_assistant_client
                    client = get_music_assistant_client(self.hass, self.entry_id)
                    provider, _, item_id = artist_uri.partition('://artist/')
                    return await client.send_command(
                        'music/artists/top_tracks', item_id=item_id, provider_instance_id_or_domain=provider) or []
            except Exception:
                _LOGGER.warning('Music Assistant gave no top songs', exc_info=True)
                return []

    async def _fetch(self, kind, artist_uri, cache_key):
        try:
            async with asyncio.timeout(4):
                from homeassistant.components.music_assistant.helpers import get_music_assistant_client
                client = get_music_assistant_client(self.hass, self.entry_id)
                if kind == 'artist':
                    result = await client.music.get_library_artists(limit=1000)
                elif kind == 'releases':
                    from homeassistant.components.music_assistant import helpers
                    options = {}
                    if hasattr(helpers, 'user_from_context'):
                        options['user'] = helpers.user_from_context(self.context)
                    artist = await client.music.get_item_by_uri(artist_uri, **options)
                    result = await client.music.get_artist_albums(artist.item_id, artist.provider, **options)
                else:
                    artist = await client.music.get_item_by_uri(artist_uri)
                    method = client.music.get_artist_albums if kind == 'album' else client.music.get_artist_tracks
                    result = await method(artist.item_id, artist.provider, in_library_only=True)
                items = [item.to_dict() for item in result[:2000]]
                self.cache[cache_key] = (time.monotonic(), items)
                return items
        except Exception:
            _LOGGER.warning('Music catalog lookup unavailable for %s', kind, exc_info=True)
            return []

    async def advise(self, payload):
        if not self.agent_id and model.page(self.hass) is None:
            return ''
        with self.timing.stage('advisor') if self.timing else nullcontext():
            return await self._advise(payload)

    async def _advise(self, payload):
        try:
            if model.page(self.hass) is not None:
                return await model.advise(self.hass, payload)
            result = await self.hass.services.async_call('conversation', 'process', {
                'agent_id': self.agent_id, 'text': json.dumps(payload, ensure_ascii=False),
                'language': 'en',
            }, blocking=True, return_response=True, context=self.context)
            return result.get('response', {}).get('speech', {}).get('plain', {}).get('speech', '')
        except Exception:
            _LOGGER.warning('Music name advisor unavailable', exc_info=True)
            return ''
