"""An artist's most popular songs, in the order Music Assistant ranks them, from what it can play."""
import re

from .music import base_title, key, words
from .music_fallback import SPOKEN_NUMBERS, plausible_name, resolve_with_fallback

SONGS = 25
MOST = 50
_NUMBER = r'(?:\d{1,2}|' + '|'.join(SPOKEN_NUMBERS) + ')'
_NOUN = r'(?P<noun>songs?|tracks?|tunes?|hits?)'
_MOST = r'(?:top|most popular|most played|most famous|best[- ]known|biggest|best|greatest)'
# "Greatest hits" is first of all the name of an album: see GREATEST.
_TOP = (rf'(?!greatest hits)(?:(?P<n1>{_NUMBER}) )?{_MOST}(?: (?P<n2>{_NUMBER}))? {_NOUN}'
        rf'|(?P<bare>top (?P<n3>{_NUMBER}))')
_GREATEST = r'greatest hits'
_LEAD = (r"(?:alexa[, ]+)?(?:(?:can|could|would) you )?(?:please )?(?P<verb>play|shuffle|put on)(?: me)?"
         r"(?: some(?: of)?)?")
_END = re.compile(r"(?:,? (?:please|now|thanks|(?:in|on) (?:the|my|here) ?.*|in here))+$")
# "The best songs of the eighties", "today's top hits", "the top forty": nobody's songs, so left as they are.
_NOBODY = re.compile(r"(?:the|my|our|your|some|a|this|these|all|today|tonight|all time|(?:the )?(?:charts?|week|month|year|uk|us)"
                     r"|(?:this|last) (?:week|month|year)|christmas|(?:the )?(?:19|20)?\d0'?s|(?:19|20)\d\d"
                     r"|(?:the )?(?:fif|six|seven|eigh|nine|twen)ties|(?:the )?(?:nough|naugh)ties)(?:'?s)?")
_OTHER = re.compile(r'\b(?:radio|station|playlist|album)\b')


def request(text, greatest=False):
    """(artist as heard, how many, shuffled) for a request for someone's top songs, else None."""
    said = ' '.join(text.casefold().replace('\u2019', "'").split()).rstrip(' .!?')
    if _OTHER.search(said):
        return None
    top = _GREATEST if greatest else _TOP
    for form in (rf'{_LEAD}(?: the)? (?:{top}) (?:by|from|of) (?P<artist>.+)', rf"{_LEAD} (?P<artist>.+?)(?P<own>(?:'s?)?) (?:the )?(?:{top})"):
        if found := re.fullmatch(form, _END.sub('', said)):
            parts = found.groupdict()
            artist = parts['artist']
            if _NOBODY.fullmatch(artist) or parts.get('bare') and parts.get('own') == '':
                return None
            number = next((parts[n] for n in ('n1', 'n2', 'n3') if parts.get(n)), None)
            one = (parts.get('noun') or 's')[-1] != 's'
            count = int(SPOKEN_NUMBERS.get(number, number)) if number else 1 if one else SONGS
            return artist, min(max(count, 1), MOST), parts['verb'] == 'shuffle'
    return None


def asked(text, args):
    """The same, and also "the best Queen songs", where only the model can tell a name from a kind of music."""
    if found := request(text):
        return found
    said = ' '.join(text.casefold().replace('\u2019', "'").split()).rstrip(' .!?')
    form = re.fullmatch(rf'{_LEAD}(?: the)? (?:(?P<n1>{_NUMBER}) )?{_MOST}(?: (?P<n2>{_NUMBER}))? (?P<artist>.+) {_NOUN}',
                        _END.sub('', said))
    if not form or _OTHER.search(said) or args.get('media_type') not in (None, 'artist'):
        return None
    if not any(name and plausible_name(form['artist'], name, 'artist') for name in (args.get('artist'), args.get('query'))):
        return None
    return request(f"{form['verb']} {form['n1'] or form['n2'] or ''} top {form['noun']} by {form['artist']}".replace('  ', ' '))


BESIDE = {'the', 'band', 'group', 'singer', 'artist', 'rapper', 'and', 'please'}


def performer(args, heard):
    """The model's spelling of the artist when it is the one that was heard."""
    only = re.split(r' and (?:then )?(?:set|turn|play|stop|put|start|switch|make) ', words(heard))[0]
    for name in (args.get('artist'), args.get('query')):
        # Not Queen for "Queen Latifah": beside the name there may only be words like "the band".
        if name and (f' {words(name)} ' in f' {words(heard)} ' and not set(only.split()) - set(words(name).split()) - BESIDE
                     or plausible_name(heard, name, 'artist')):
            return name
    return heard


async def resolve(search, backend, name, count):
    """The artist and the songs to play. Nothing is played instead when there is no list."""
    found = await resolve_with_fallback(search, backend.catalog, backend.advise, name, 'artist')
    if found['status'] == 'not_found':
        said = f"I couldn't find any songs by {name}."
        return {'status': 'not_found', 'message': said, 'say': said}
    if found['status'] != 'matched':
        return found
    artist = found['match']
    songs = {}
    for track in await backend.top_tracks(artist['uri']):
        if track.get('uri') and track.get('available', True) is not False:
            songs.setdefault(key(base_title(track.get('name', ''), 'track'), 'track'), track['uri'])
    if not songs:
        said = f"I have no list of top songs for {artist['name']}."
        return {'status': 'not_found', 'message': said, 'say': said}
    return {'status': 'matched', 'match': artist, 'media_type': 'artist', 'tracks': list(songs.values())[:count]}
