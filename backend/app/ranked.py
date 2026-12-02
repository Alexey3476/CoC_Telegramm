"""Descriptive ranked metrics. Independent sources may overlap; never pool them."""

import asyncio
from collections import Counter
from math import sqrt
from urllib.parse import quote

from app.coc_client import (
    fetch_with_cache,
    encode_tag,
    NotFoundError,
    ForbiddenError,
    RateLimitError,
    UnauthorizedError,
)
from app.settings import settings


def count(value):
    return value if type(value) is int and value >= 0 else None


def rate(successes, trials):
    """Wilson score interval for a proportion, conditional on observed opponents."""
    if not trials:
        return None
    p = successes / trials
    z = 1.96
    denom = 1 + z * z / trials
    mid = (p + z * z / (2 * trials)) / denom
    half = z * sqrt(p * (1 - p) / trials + z * z / (4 * trials * trials)) / denom
    return {
        "successes": successes,
        "trials": trials,
        "interval": [round(100 * max(0, mid - half)), round(100 * min(1, mid + half))],
    }


def summarize(profile, battles, history, group):
    hits = Counter()
    triples = Counter()
    for hit in battles.get("items") or []:
        if not isinstance(hit, dict):
            continue
        kind, attack, stars = (
            hit.get("battleType"),
            hit.get("attack"),
            count(hit.get("stars")),
        )
        if (
            kind not in {"ranked", "legend"}
            or type(attack) is not bool
            or stars is None
            or stars > 3
        ):
            continue
        hits[kind, attack] += 1
        triples[kind, attack] += stars == 3
    modes = {}
    for kind in ("ranked", "legend"):
        if hits[kind, True] or hits[kind, False]:
            modes[kind] = {
                "triples": rate(triples[kind, True], hits[kind, True]),
                "holds": rate(
                    hits[kind, False] - triples[kind, False], hits[kind, False]
                ),
            }
    seasons = sorted(
        (
            s
            for s in history.get("items") or []
            if isinstance(s, dict) and count(s.get("leagueSeasonId")) is not None
        ),
        key=lambda s: s["leagueSeasonId"],
        reverse=True,
    )
    records = []
    for season in seasons[:52]:
        wins, losses = (
            count(season.get("attackWins")),
            count(season.get("attackLosses")),
        )
        records.append(
            {
                "id": season["leagueSeasonId"],
                "tier": count(season.get("leagueTierId")),
                "place": count(season.get("placement")),
                "limit": count(season.get("maxBattles")),
                "defended": count(season.get("defenseWins")),
                "lostDefenses": count(season.get("defenseLosses")),
                "attackStars": count(season.get("attackStars")),
                "defenseStars": count(season.get("defenseStars")),
                "used": wins + losses if None not in (wins, losses) else None,
            }
        )
    roster = group.get("members") or []
    member = next((m for m in roster if isinstance(m, dict) and m.get("playerTag") == profile["tag"]), {})
    group_rates = {}
    if member:
        for field, role in (("attackLogs", "triples"), ("defenseLogs", "holds")):
            stars = [
                hit["stars"]
                for hit in group.get(field) or []
                if isinstance(hit, dict) and count(hit.get("stars")) in range(4)
            ]
            if stars:
                successes = sum(x == 3 if role == "triples" else x < 3 for x in stars)
                group_rates[role] = rate(successes, len(stars))
    return {
        "groupRates": group_rates,
        "tier": (profile.get("leagueTier") or {}).get("name"),
        "modes": modes,
        "seasons": records,
        "groupTrophies": count(member.get("leagueTrophies")),
        "legendRank": count(
            ((profile.get("legendStatistics") or {}).get("currentSeason") or {}).get(
                "rank"
            )
        ),
    }


async def ranked_report(client, cache, profile):
    tag = encode_tag(profile["tag"])
    paths = {
        "battles": f"/players/{tag}/battlelog",
        "history": f"/players/{tag}/leaguehistory",
    }
    group = profile.get("currentLeagueGroupTag")
    season = count(profile.get("currentLeagueSeasonId"))
    if isinstance(group, str) and group and season is not None:
        paths["group"] = (
            f"/leaguegroup/{quote(group, safe='')}/{season}?playerTag={tag}"
        )

    async def read(path):
        try:
            # A slow optional source must leave time for the seven-second widget request.
            async with asyncio.timeout(2):
                payload = await fetch_with_cache(
                    client, cache, path, settings.coc_api_base + path, recover_key=False
                )
            field = "members" if path.startswith("/leaguegroup/") else "items"
            return payload if isinstance(payload, dict) and isinstance(payload.get(field), list) else None
        except (
            NotFoundError,
            ForbiddenError,
            RateLimitError,
            UnauthorizedError,
            TimeoutError,
            RuntimeError,
            ValueError,
        ):
            return None

    sources = dict(
        zip(paths, await asyncio.gather(*(read(path) for path in paths.values())))
    )
    result = summarize(
        profile, *(sources.get(k) or {} for k in ("battles", "history", "group"))
    )
    result["available"] = {k: v is not None for k, v in sources.items()}
    return result
