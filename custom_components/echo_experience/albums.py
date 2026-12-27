"""Resolve album requests using the original words and Music Assistant metadata."""
from datetime import date
import re

from .music import key, prefer_editions, resolve_music, summary, words


RECENT = r'(?:latest|newest|most recent|last|new)'
LATEST = ('latest', 'newest', 'most recent', 'latest album')


def title_said(text, artist):
    """The album title in the user's own words, next to this artist: "the Michael Bublé Christmas album" is "christmas"."""
    said, by = words(text), re.escape(words(artist))
    if not by:
        return ''
    found = (re.search(rf'\b{by}s? (.+?) album\b', said) or re.search(rf'\balbum (?:called )?(.+?) by {by}\b', said)
             or re.search(rf'\balbum (?:called )?{by}s? (.+)$', said))
    title = re.sub(r' (?:please|on(?: (?:please|now|in here|while .+))?)$', '', found[1]) if found else ''
    return '' if title in ('', 'on', 'please', 'now') else title


def album_args(args, text):
    """Recover dropped release qualifiers and misplaced titles from voice tools."""
    args = dict(args)
    spoken = text.strip().rstrip('.?!, ').removesuffix(' please')
    recent = re.search(r'\b' + RECENT + r' (?:studio )?album\b', spoken, re.I)
    inline = re.fullmatch(r'(?:.*?\b(?:play|shuffle|find|put on) )?(?:the )?' + RECENT +
                          r' (.+?) (?:studio )?album', spoken, re.I)
    if recent:
        by = re.fullmatch(r'\s+(?:by|from|of)\s+(.+)', spoken[recent.end():], re.I)
        possessive = re.search(r"(?:\b(?:play|shuffle|find|put on) )(.+?)['\u2019]s +$", spoken[:recent.start()], re.I)
        artist = by[1] if by else possessive[1] if possessive else args.get('artist', '')
        if args.get('media_type') == 'track' and re.search(r'\b(?:from|on|off) (?:the )?$', spoken[:recent.start()], re.I):
            raise ValueError('Say the song title and artist.')
    elif inline:
        artist = inline[1]
        recent = True
    if recent:
        if not artist or args.get('artist') and key(args['artist'], 'artist') != key(artist, 'artist'):
            raise ValueError('Say the latest album by one artist.')
        args.update(media_type='album', artist=artist, query='latest')
    if args.get('media_type') == 'album':
        title = args.pop('album', '').strip()
        if title and not args.get('query', '').strip():
            args['query'] = title
        if not recent and args.get('artist') and words(args.get('query', '')) in LATEST:
            if not text:
                recent = True
            elif not re.search(r'\b' + RECENT + r'\b', spoken, re.I) and (said := title_said(spoken, args['artist'])):
                # The model asked for the latest album although nobody said so. The title is in the user's words.
                args['query'] = said
    return args, bool(recent)


def latest(items, artist, today):
    """Compare original studio releases, never library insertion or search rank."""
    unavailable = {'status': 'not_found', 'message': 'I could not verify the latest studio album. Say its title.'}
    releases = []
    dates = {}
    for item in items:
        if not any(key(a['name'], 'artist') == key(artist, 'artist') for a in item.get('artists', [])):
            continue
        if item.get('album_type') != 'album' or item.get('available') is False or not item.get('uri'):
            continue
        label = words(item['name'] + ' ' + (item.get('version') or ''))
        if re.search(r'\b(live|remaster(?:ed)?|anniversary|deluxe|expanded|karaoke|remix|greatest hits|best of)\b', label):
            continue
        raw = (item.get('metadata') or {}).get('release_date')
        try:
            released = date.fromisoformat(str(raw)[:10]) if raw else None
            year = int(item.get('year') or (released and released.year))
            if not 1000 <= year <= 9999:
                return unavailable
        except (ValueError, TypeError):
            return unavailable
        if year > today.year or released and released > today:
            continue
        dates[item['uri']] = (year, released if released and released.year == year else None)
        releases.append(item)
    if not releases:
        return unavailable
    albums = prefer_editions(releases, 'album')
    year = max(dates[i['uri']][0] for i in albums)
    newest = [i for i in albums if dates[i['uri']][0] == year]
    if len(newest) > 1 and all(dates[i['uri']][1] for i in newest):
        last = max(dates[i['uri']][1] for i in newest)
        newest = [i for i in newest if dates[i['uri']][1] == last]
    if len(newest) != 1:
        return {'status': 'needs_clarification', 'question': 'Several albums share the latest release date. Say the title.',
                'choices': [summary(i) for i in newest[:5]]}
    return {'status': 'matched', 'media_type': 'album', 'source': 'latest_studio_album',
            'match': {**summary(newest[0]), 'year': year}}


async def resolve_latest(search, backend, artist, today):
    result = await resolve_music(search, artist, 'artist')
    if result['status'] != 'matched':
        return result
    albums = await backend.catalog('releases', result['match']['uri'])
    return latest(albums, artist, today)
