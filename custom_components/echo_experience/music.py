"""Conservative music resolution before changing a speaker's queue."""
import asyncio
import re
import unicodedata

# Deliberate spoken aliases, not unrestricted fuzzy matching of unrelated names.
ALIASES = {
    'artist': {'guns and roses': 'guns n roses'},
    'track': {'sweet child of mine': 'sweet child o mine'},
}
NUMBERS = {'one': '1', 'i': '1', 'two': '2', 'three': '3', 'four': '4', 'five': '5', 'six': '6', 'seven': '7', 'eight': '8', 'nine': '9', 'ten': '10',
           'ii': '2', 'iii': '3', 'iv': '4', 'v': '5', 'vi': '6',
           'vii': '7', 'viii': '8', 'ix': '9', 'x': '10'}
ROMAN = {str(i): word for i, word in enumerate(
    ('i', 'ii', 'iii', 'iv', 'v', 'vi', 'vii', 'viii', 'ix', 'x'), 1)}
RESULT_KEYS = {'track': 'tracks', 'artist': 'artists', 'album': 'albums'}


def words(text):
    text = unicodedata.normalize('NFKD', text.casefold())
    text = ''.join(c for c in text if not unicodedata.combining(c))
    text = text.replace('&', ' and ').translate(str.maketrans('', '', "'’‘`"))
    return ' '.join(re.sub(r'[^\w]+', ' ', text).split())


def canonical(text, kind):
    text = words(text)
    text = ALIASES.get(kind, {}).get(text, text)
    # A trailing album number may be spoken as a digit or a word.
    if kind == 'album':
        parts = text.split()
        if len(parts) > 1:
            parts[-1] = NUMBERS.get(parts[-1], parts[-1])
        text = ' '.join(parts)
    return text


def key(text, kind):
    return canonical(text, kind).replace(' ', '')


def playlist_args(args, text):
    """Route a named shuffle through play even when Assist sends a transport command."""
    action = args.get('action', 'play')
    if action not in ('play', 'shuffle'):
        return args
    spoken = ' '.join(text.split()).rstrip('.?!, ')
    spoken = re.sub(r',? please$', '', spoken, flags=re.I)
    if re.fullmatch(r'(?:please )?shuffle (?:this|it|this playlist|the current playlist)', spoken, re.I):
        return {**args, 'action': 'shuffle', 'shuffle': True, 'query': ''}
    # Recover a title or shuffle flag omitted by the voice model.
    request = re.fullmatch(
        r'(?:please )?(shuffle|play) (?:(?:my|the) )?(?:playlist (.+)|(.+) playlist)', spoken, re.I)
    if request:
        verb, prefix, suffix = request.groups()
        title = prefix or suffix
        if title.casefold() in ('my', 'the', 'a', 'current', 'this'):
            return args
        return {**args, 'action': 'play', 'media_type': 'playlist', 'query': title,
                'shuffle': verb.casefold() == 'shuffle'}
    if action == 'shuffle' and args.get('media_type') == 'playlist':
        title = words(args.get('query', ''))
        if title not in ('', 'this', 'it', 'this playlist', 'current playlist', 'the current playlist'):
            return {**args, 'action': 'play', 'shuffle': args.get('shuffle', True)}
    return args


async def resolve_playlist(search, query):
    """Keep distinct playlists separate even when they share a title."""
    wanted = key(query, 'playlist')
    for library_only in (True, False):
        result = await search({'name': query, 'media_type': ['playlist'], 'limit': 25,
                               'library_only': library_only})
        found = {p['uri']: summary(p) for p in result.get('playlists', [])
                 if p.get('uri') and wanted and key(p['name'], 'playlist') == wanted}
        if len(found) == 1:
            return {'status': 'matched', 'match': next(iter(found.values()))}
        if found:
            return {'status': 'needs_clarification', 'choices': list(found.values())[:5],
                    'question': 'Several playlists have that name. Say a unique playlist title.'}
    return {'status': 'not_found', 'message': 'No matching playlist was found. Nothing has been queued.'}


def artist_args(args):
    """"Play music by X" can arrive as artist X with no query, or with the word "music" as the query."""
    artist = (args.get('artist') or '').strip()
    query = words(args.get('query') or '')
    kind = args.get('media_type')
    if not artist or not (kind == 'artist' and query in ('', 'music', 'some music', 'songs', 'some songs')
                          or not kind and not query and not args.get('album')):
        return args
    return {**{k: v for k, v in args.items() if k != 'artist'}, 'media_type': 'artist', 'query': artist}


# Why a music request was refused, as a fixed label for the timing report. The messages can hold speaker names.
REFUSALS = (
    ('is required', 'no_query'), ('No unambiguous speaker', 'no_speaker'), ('Choose a configured speaker', 'speaker_name'),
    ('grouped with another room', 'grouped'), ('Room changed', 'room_changed'), ('speaker is unavailable', 'unavailable'),
    ('not configured', 'not_configured'), ('latest album', 'latest_album'),
)


def refusal(err):
    return next((label for text, label in REFUSALS if text in str(err)), 'other')


def search_name(text, kind):
    text = canonical(text, kind)
    if kind == 'album':
        parts = text.split()
        if len(parts) > 1:
            parts[-1] = ROMAN.get(parts[-1], parts[-1])
        text = ' '.join(parts)
    return text



EDITION_WORDS = re.compile(r'\b(live|remaster(?:ed)?|deluxe|anniversary|expanded|edition|acoustic|instrumental|karaoke|remix)\b', re.I)


def edition_suffix(name, kind):
    if kind not in ('track', 'album'):
        return ''
    match = re.search(r'(?:\s*[([]([^()\[\]]+)[)\]]|\s+-\s+(.+))$', name)
    suffix = (match.group(1) or match.group(2)) if match else ''
    return suffix if EDITION_WORDS.search(suffix) else ''


def base_title(name, kind):
    suffix = edition_suffix(name, kind)
    if not suffix:
        return name
    return name[:name.rfind(suffix)].rstrip(' ([–-')


def prefer_editions(items, kind):
    """Pick a sensible release of the same work, never merge different artists."""
    groups = {}
    for item in items:
        artists = tuple(sorted(key(a['name'], 'artist') for a in item.get('artists', [])))
        # Artist identities are not deduplicated merely because their names match.
        identity = item['uri'] if kind == 'artist' else (key(base_title(item['name'], kind), kind), artists)
        groups.setdefault(identity, []).append(item)
    def rank(item):
        version = words(item.get('version', '') + ' ' + edition_suffix(item['name'], kind))
        album = item.get('album') or {}
        release = words(album.get('name', ''))
        special = bool(re.search(r'\b(live|acoustic|instrumental|karaoke|remix)\b', version + ' ' + release))
        compilation = bool(re.search(r'\b(greatest hits|best of|compilation)\b', release))
        return (special, bool(version), compilation, not item['uri'].startswith('library://'),
                item.get('year') or 9999, item['uri'])
    return [min(group, key=rank) for group in groups.values()]


def summary(item):
    return {k: v for k, v in {
        'uri': item['uri'], 'name': item['name'],
        'artist': ', '.join(a['name'] for a in item.get('artists', [])),
        'album': (item.get('album') or {}).get('name', ''),
        'version': item.get('version', ''),
    }.items() if v}


def version_matches(wanted, actual):
    wanted, actual = words(wanted), words(actual)
    if wanted in ('studio', 'studio version', 'original', 'original version'):
        return not re.search(r'\b(live|acoustic|instrumental|karaoke|remix)\b', actual)
    return set(wanted.split()).issubset(actual.split())


def matches(item, query, kind, artist='', album='', version=''):
    if not item.get('uri') or key(base_title(item.get('name', ''), kind), kind) != key(base_title(query, kind), kind):
        return False
    if artist and not any(key(a.get('name', ''), 'artist') == key(artist, 'artist')
                          for a in item.get('artists', [])):
        return False
    if album and kind == 'track' and key((item.get('album') or {}).get('name', ''), 'album') != key(album, 'album'):
        return False
    wanted_version = version or edition_suffix(query, kind)
    if wanted_version and not version_matches(wanted_version, item.get('version', '') + ' ' + edition_suffix(item.get('name', ''), kind)):
        return False
    return True


async def resolve_music(search, query, kind, artist='', album='', version=''):
    """Search library first; only unambiguous metadata matches can be played.

    `search` is an async callable accepting Music Assistant search service fields.
    No playback or other mutations happen here. Streaming providers are searched
    only if the local library has no matching result.
    """
    # An artist cannot have a different artist. Some models confuse the
    # requested item's type with the separate artist filter. Resolve both
    # possible title categories; never silently assume track rather than album.
    if kind == 'artist' and artist:
        if key(query, 'artist') == key(artist, 'artist'):
            artist = ''  # Redundant artist filter; artist results have no artists list.
        else:
            results = await asyncio.gather(*(
                resolve_music(search, query, candidate, artist, album, version)
                for candidate in ('track', 'album')
            ))
            choices = []
            for candidate, result in zip(('track', 'album'), results):
                if result['status'] == 'matched':
                    choices.append({**result['match'], 'media_type': candidate})
                elif result['status'] == 'needs_clarification':
                    choices.extend({**item, 'media_type': candidate} for item in result.get('choices', []))
            if len(choices) == 1:
                return {'status': 'matched', 'match': choices[0], 'media_type': choices[0]['media_type']}
            if choices:
                return {'status': 'needs_clarification', 'choices': choices[:5],
                        'question': 'Did you mean the song or album, and which version?',
                        'note': 'Use the returned choices to ask one short clarification. Nothing has been queued.'}
            # "Christmas songs by Michael Bublé" is his album "Christmas".
            if (bare := re.sub(r'\s+(?:songs?|music|tunes?)$', '', query.strip(), flags=re.I)) != query.strip():
                named = await resolve_music(search, bare, 'album', artist, '', version)
                if named['status'] == 'matched':
                    return {**named, 'media_type': 'album'}
            return {'status': 'not_found',
                    'message': 'No matching song or album by that artist was found. Nothing has been queued.'}
    if kind not in RESULT_KEYS:
        return {'status': 'needs_clarification',
                'question': 'Is that a song, an artist, an album, a playlist or a radio station?'}
    normalized = search_name(query, kind)
    normal_artist = search_name(artist, 'artist') if artist else ''
    attempts = [(query, artist), (normalized, normal_artist), (normalized, '')]
    attempts = list(dict.fromkeys(attempts))
    for library_only in (True, False):
        found = {}
        for name, by in attempts:
            data = {'name': name, 'media_type': [kind], 'limit': 25,
                    'library_only': library_only}
            if by:
                data['artist'] = by
            response = await search(data)
            for item in response.get(RESULT_KEYS[kind], []):
                if matches(item, query, kind, artist, album, version):
                    found[item['uri']] = item
            # The complete result page is evaluated before selecting anything.
            if found:
                choices = [summary(item) for item in prefer_editions(found.values(), kind)]
                if len(choices) == 1:
                    return {'status': 'matched', 'match': choices[0]}
                return {'status': 'needs_clarification', 'choices': choices[:5],
                        'question': 'Which artist, album or version did you mean?',
                        'note': 'Ask one short question using these choices. Nothing has been queued.'}
    return {'status': 'not_found',
            'message': 'No confident match was found. Ask for the artist or the exact title. Nothing has been queued.'}


OTHER_KIND = {'track': 'album', 'album': 'track'}
KIND_SAID = re.compile(r'\b(?:songs?|tracks?|singles?|tunes?|albums?|records?|lps?|eps?)\b', re.I)


async def resolve_other_kind(search, query, kind, spoken, artist='', album='', version=''):
    """The album of that exact name when no song has it, or the song when no album has.

    "Play Appetite for Destruction by Guns N' Roses" does not say which it is, and the model has to name one. Whoever
    did say "the song" or "the album" gets that or nothing.
    """
    if kind not in OTHER_KIND or album or not spoken or KIND_SAID.search(spoken):
        return None
    result = await resolve_music(search, query, OTHER_KIND[kind], artist, '', version)
    return {**result, 'media_type': OTHER_KIND[kind]} if result['status'] == 'matched' else None


async def resolve_joined(search, query, kind, artist='', album='', version=''):
    """The artist and the title given as one name: "Michael Bublé Christmas" is his album "Christmas", and so is "Michael Bublé's Christmas".

    Nothing is guessed: the artist has to be the one that was given or one in the library by that exact name, and all
    that is left of the words has to be the exact title.
    """
    parts = words(query).split()
    if kind not in OTHER_KIND or not 1 < len(parts) <= 12:
        return None

    # "Michael Bublé's Christmas": who it is by, and the title. words() would make "bubles" of it.
    owned = [(words(query[:m.start()]), words(query[m.end():])) for m in re.finditer(r"['’‘`]s?\s+", query)]
    owned = [(by, title) for by, title in owned if by and title]

    def without(name):
        """What is left of the words when they begin or end with this artist."""
        by = words(name).split()
        n = len(by)
        if not 0 < n < len(parts):
            return []
        after = parts[n:] if parts[:n] == by else []
        before = parts[:-n] if parts[-n:] == by else []
        if len(before) > 1 and before[-1] == 'by':
            before = before[:-1]
        return [title for by, title in owned if by == words(name)] + [' '.join(left) for left in (after, before) if left]
    if artist:
        pairs = [(title, artist) for title in without(artist)]
    else:
        names = list(dict.fromkeys([by for by, _ in owned] + [' '.join(p) for n in range(len(parts) - 1, 0, -1) for p in (parts[:n], parts[-n:])]))
        found = await asyncio.gather(*(search({'name': name, 'media_type': ['artist'], 'limit': 10, 'library_only': True}) for name in names))
        artists = [next((a['name'] for a in (r or {}).get('artists', []) if words(a.get('name', '')) == name), None) for name, r in zip(names, found)]
        pairs = [(title, by) for by in artists if by for title in without(by)][:4]  # the longest name first
    for title, by in dict.fromkeys(pairs):
        result = await resolve_music(search, title, kind, by, album if kind == 'track' else '', version)
        if result['status'] == 'matched':
            return {**result, 'media_type': kind}
    return None


async def resolve_otherwise(search, query, kind, spoken, artist='', album='', version=''):
    """For a name that was not found as it was given: the other kind of that name, then artist and title as one name."""
    if found := await resolve_other_kind(search, query, kind, spoken, artist, album, version):
        return found
    if found := await resolve_joined(search, query, kind, artist, album, version):
        return found
    if kind in OTHER_KIND and not album and spoken and not KIND_SAID.search(spoken):
        return await resolve_joined(search, query, OTHER_KIND[kind], artist, '', version)
    return None


NOT_NAMES = set('alexa play put on shuffle please can could would you i we want to hear listen the a an some me my in here now song '
                'track tune single album record music thanks'.split())


def artist_unsaid(spoken, query):
    """True when the request holds nothing beside the title, so an artist that came with it is the model's guess."""
    return bool(spoken and query) and not set(words(spoken).split()) - set(words(query).split()) - NOT_NAMES


STATION_WORDS = ('radio', 'station')


async def library_station(search, query, *, unique=False):
    """A radio station saved in the Music Assistant library whose name is the query, or None.

    "Absolute Radio", "smooth relax" and "Smooth Relax radio" all name the saved "Smooth Relax"/"Absolute Radio":
    a spoken trailing "radio" or "station" may or may not be part of the name. Only an exact name match counts, so a
    station is never substituted for something else. Read-only; nothing is played here.
    """
    names = [query.strip()]
    parts = words(query).split()
    if len(parts) > 1 and parts[-1] in STATION_WORDS:
        names.append(' '.join(parts[:-1]))
    normalize = words if unique else lambda text: key(text, 'radio')
    wanted = {normalize(name) for name in names}
    matches = {}
    for name in dict.fromkeys(names):
        response = await search({'name': name, 'media_type': ['radio'], 'limit': 10, 'library_only': True})
        items = (response or {}).get('radio', []) or []
        if unique and len(items) >= 10:
            return None  # A truncated search cannot establish uniqueness.
        for item in items:
            if item.get('uri') and normalize(item.get('name', '')) in wanted:
                if not unique:
                    return summary(item)
                if not item['uri'].startswith('library://radio/'):
                    return None
                matches[item['uri']] = summary(item)
    return next(iter(matches.values())) if len(matches) == 1 else None
