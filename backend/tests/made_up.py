"""What Jane Doe has on Spotify, for `scenes`. All of it is invented."""

import random
from collections.abc import Callable, Sequence
from typing import Any

from app_rig import AppRig
from fakes.spotify import song
from fakes.youtube import FakeVideo


def _names(text: str, between: str = " ") -> list[str]:
    return text.split(between)


_FIRST = _names(
    "Blue Paper Northern Silver Quiet Golden Hollow Winter Electric Distant Velvet Crooked "
    "Midnight Little Burning Salt Glass Slow Open Red Empty Second Wild Lost Copper Morning "
    "Early Tall Green Sudden"
)
_SECOND = _names(
    "Harbour Lantern Rooms River Signal Sunday Arcade Coast Letters Weather Machine Garden "
    "Highway Shadow Orchard Parade Engine Island Mirror Avenue Circus Window Ladder Bridge "
    "Fire Hotel Radio Mountain Ocean Suitcase Station Feather Compass Meadow Tunnel Balcony "
    "Kitchen Satellite Umbrella Postcard Canyon Lighthouse Telephone Library Carousel Anchor "
    "Theatre Tower Bicycle Festival"
)
_ARTISTS = _names(
    "Paper Lanterns|The Night Ferries|Ada Merritt|Kuzey Işık|Los Faros|Marlow & Finch|"
    "Hana Mori|Velvet Tram|Niko Papadakis|Cassette Weather|Ines Duarte|The Slow Parade|"
    "Olive Harrow|North Pier|Selin Aydın|Tomasz Wilk|Glasshouse Choir|Rue Papillon|"
    "Eleven Bridges|Maja Lind",
    between="|",
)
_LONG_NAMES = (
    "Songs for the long drive from Istanbul to Bodrum with the windows open and nobody talking",
    "Müzik kutusu: babamın plaklarından seçmeler, 1968–1984",
    "夜のドライブで聴きたい曲",
    "أغاني الصباح",
    "Τραγούδια για το καλοκαίρι",
    "Donaudampfschifffahrtsgesellschaftskapitänsmützenabzeichen",
    "everything i listened to while pretending to study for my finals (do not judge)",
)

# Title, artist and seconds. In long libraries they are somewhere on the third day of the move.
_OTHER_SCRIPTS = (
    ("夜のドライブ", "森はな", 251),
    ("أغنية المطر", "ليلى حداد", 318),
    ("Το τραγούδι της βροχής", "Νίκος Παπαδάκης", 204),
    ("雨の駅 (Extended Club Mix)", "森はな", 402),
    ("Gözlerinin rengi", "Selin Aydın", 187),
    ("A title that is a good deal longer than the spine of any record on this shelf", "Marlow", 23),
)
_THIRD_DAY = 215

# Belongs to no song, so nobody finds it: the user has to paste its link.
SPARE_VIDEO = FakeVideo("right-video", "The one that was meant", channel="Harbour Records")

type Tune = dict[str, Any]


def tunes(count: int) -> list[Tune]:
    """Different songs, the same ones every time."""
    dice = random.Random(12)
    titles = [f"{first} {second}" for first in _FIRST for second in _SECOND]
    dice.shuffle(titles)
    return [
        song(
            f"tune-{number}",
            titles[number] if number < len(titles) else f"Recording {number}",
            (dice.choice(_ARTISTS),),
            duration_ms=dice.randrange(135, 330) * 1000,
        )
        for number in range(count)
    ]


def _in_other_scripts() -> list[Tune]:
    return [
        song(f"script-{number}", title, (artist,), duration_ms=seconds * 1000)
        for number, (title, artist, seconds) in enumerate(_OTHER_SCRIPTS)
    ]


def _on_youtube(rig: AppRig, tune: Tune) -> None:
    title, artist = tune["name"], tune["artists"][0]["name"]
    minutes, seconds = divmod(tune["duration_ms"] // 1000, 60)
    rig.youtube.add_video(
        FakeVideo(
            tune["id"].ljust(11, "_"),
            title,
            channel=f"{artist} - Topic",
            description=f"Provided to YouTube by Harbour Records\n\n{title} · {artist}\n\n",
            duration=f"PT{minutes}M{seconds}S",
        )
    )


def _likes(rig: AppRig, all_tunes: Sequence[Tune]) -> None:
    dice = random.Random(46)
    for number, tune in enumerate(all_tunes):
        rig.spotify.add_like(tune)
        if number == 2 or (number > 20 and dice.random() < 0.025):
            continue  # it goes to review
        _on_youtube(rig, tune)


def _playlists(rig: AppRig, names: Sequence[str], all_tunes: Sequence[Tune]) -> None:
    """With songs that are mostly liked as well. The first two have one of the oldest likes."""
    dice = random.Random(5)
    for number, name in enumerate(names):
        some = dice.sample(range(10, len(all_tunes)), dice.randrange(12, 90))
        chosen = [number, *some] if number < 2 else some
        rig.spotify.add_playlist(f"list-{number}", name, [all_tunes[one] for one in chosen])


def _by_others(rig: AppRig, all_tunes: Sequence[Tune]) -> None:
    for name, owner, count in (
        ("Discover Weekly", "spotify", 30),
        ("Release Radar", "spotify", 30),
        ("Deniz’s wedding", "deniz", 87),
    ):
        rig.spotify.add_playlist(name, name, list(all_tunes[-count:]), owner_id=owner)


def _by_hand(rig: AppRig) -> None:
    for number in range(23):
        rig.spotify.add_album(f"album-{number}", f"Album {number}", _ARTISTS[number % 20])
    for number in range(4):
        rig.spotify.add_show(f"show-{number}", f"Podcast {number}")
    for number in range(31):
        rig.spotify.add_followed_artist(f"artist-{number}", f"Artist {number}")


def typical(rig: AppRig) -> None:
    """1,000 likes and 12 playlists. One of them is on YouTube already, one is empty."""
    all_tunes = tunes(1_060)
    for number, tune in enumerate(_in_other_scripts()):
        all_tunes[_THIRD_DAY + 7 * number] = tune
    _likes(rig, all_tunes[:1_000])
    for tune in all_tunes[1_000:]:
        _on_youtube(rig, tune)
    names = _names(
        "Old favourites|Road trip|Sunday morning|Gym 2019|Kitchen|Songs my sister sent|Focus|"
        "Rainy days|Summer in Lisbon|Party, second half|Piano",
        between="|",
    )
    _playlists(rig, names, all_tunes)
    rig.spotify.add_playlist("list-empty", "New playlist")
    _by_others(rig, all_tunes)
    _by_hand(rig)
    rig.youtube.add_playlist("Road trip", video_ids=("tune-900___",))
    rig.youtube.add_playlist("Workout")


def likes(rig: AppRig) -> None:
    """Only likes."""
    _likes(rig, tunes(1_000))


def many(rig: AppRig) -> None:
    """60 playlists, some with long names, and one list that is too long for YouTube Music."""
    all_tunes = tunes(5_200)
    _likes(rig, all_tunes)
    names = [f"{_FIRST[n % 30]} {_SECOND[n * 7 % 50].lower()} {n}" for n in range(60)]
    names[2 : 2 + len(_LONG_NAMES)] = _LONG_NAMES
    _playlists(rig, names, all_tunes)
    _by_others(rig, all_tunes)
    _by_hand(rig)
    for name in (names[1], _LONG_NAMES[0]):
        rig.youtube.add_playlist(name)


def unsure(rig: AppRig) -> None:
    """120 likes. For every sixth one YouTube has no video that is surely right."""
    all_tunes = tunes(114) + _in_other_scripts()
    all_tunes[14] = song(
        "tune-long",
        "Live at the Harbour Arena (Remastered 2011, with an introduction that the band tells "
        "for longer than the song itself)",
        ("Paper Lanterns", "The Night Ferries", "Glasshouse Choir"),
        duration_ms=286_000,
    )
    for number, tune in enumerate(all_tunes):
        rig.spotify.add_like(tune)
        if number % 6 == 2:
            _almost_on_youtube(rig, tune, videos=number // 6 % 6)
        else:
            _on_youtube(rig, tune)


def _almost_on_youtube(rig: AppRig, tune: Tune, videos: int) -> None:
    """So many videos that are more or less like this song."""
    title, artist = tune["name"], tune["artists"][0]["name"]
    seconds = tune["duration_ms"] // 1000
    for number, (name, channel, longer) in enumerate(
        (
            (f"{title} (Live at the Harbour Arena)", f"{artist} - Topic", 18),
            (f"{artist} - {title} (cover)", "guitarfan71", -7),
            (f"{artist} – {title} live 1992, full version with the long guitar solo", "Tapes", 95),
            (f"{title} (Karaoke, {artist})", "Sing with Harbour Records", 2),
            (f"{artist} {title} 10 hours", "Sleep Sounds and More", 36_000),
        )[:videos]
    ):
        minutes, rest = divmod(seconds + longer, 60)
        rig.youtube.add_video(
            FakeVideo(
                f"{number}{tune['id']}".ljust(11, "_"),
                name,
                channel=channel,
                duration=f"PT{minutes}M{rest}S",
            )
        )


def few(rig: AppRig) -> None:
    """Six songs: one more than a test."""
    for tune in _in_other_scripts():
        rig.spotify.add_like(tune)
        _on_youtube(rig, tune)


def small(rig: AppRig) -> None:
    """Less than one test."""
    _likes(rig, tunes(4))


def modest(rig: AppRig) -> None:
    """30 likes. YouTube has the right video for each, and one video more."""
    for tune in tunes(30):
        rig.spotify.add_like(tune)
        _on_youtube(rig, tune)
    rig.youtube.add_video(SPARE_VIDEO)


def whole(rig: AppRig) -> None:
    """250 likes, 2 playlists and two things to do by hand. YouTube has the right video for every
    song. Some songs are in a playlist only, some in both, and "Kitchen" has two of them twice."""
    all_tunes = tunes(270)
    for tune in all_tunes:
        _on_youtube(rig, tune)
    for tune in all_tunes[:250]:
        rig.spotify.add_like(tune)
    # The oldest likes are moved first, so they come before the songs that belong in front of them.
    for name, places in (
        ("Road trip", [*range(250, 262), *range(40, 220, 9), 3]),
        ("Kitchen", [100, 262, 1, *range(258, 270), 230, 1]),
    ):
        rig.spotify.add_playlist(name, name, [all_tunes[place] for place in places])
    rig.spotify.add_album("album", "Night Boats", "The Night Ferries")
    rig.spotify.add_show("show", "Harbour Stories")


def complete(rig: AppRig) -> None:
    """Puts whatever is missing on YouTube."""
    tunes = [tune for _, tune in rig.spotify.likes]
    for playlist in rig.spotify.playlists:
        tunes += playlist.items
    for tune in tunes:
        if tune["id"].ljust(11, "_") not in rig.youtube.videos:
            _on_youtube(rig, tune)


LIBRARIES: dict[str, Callable[[AppRig], None]] = {
    one.__name__: one for one in (typical, likes, many, unsure, few, small, modest, whole)
}
