"""Bounded comparisons over locally observed history, with independent sample sizes."""

from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import sqlite3

from app.extended_history import defense
from app.war_history import completed_for_clan


def growth(path, tags, days):
    since = (datetime.now(timezone.utc) - timedelta(days=days - 1)).date().isoformat()
    result = []
    with closing(sqlite3.connect(path, timeout=5)) as db:
        for tag in tags:
            rows = db.execute(
                "SELECT day,data FROM player_snapshots WHERE tag=? AND day>=? ORDER BY day LIMIT ?",
                (tag, since, days),
            ).fetchall()
            if len(rows) < 2:
                continue
            first, last = json.loads(rows[0][1]), json.loads(rows[-1][1])
            delta = {
                key: last[key] - first[key]
                for key in ("expLevel", "townHallLevel", "warStars")
                if type(first.get(key)) is int and type(last.get(key)) is int
            }
            if "expLevel" in delta:
                result.append(
                    {
                        "tag": tag,
                        "first": rows[0][0],
                        "last": rows[-1][0],
                        "samples": len(rows),
                        "delta": delta,
                    }
                )
    return sorted(result, key=lambda row: (-row["delta"]["expLevel"], row["tag"]))


def battle_observations(history, clan_tag):
    wars = completed_for_clan(history.completed(100), clan_tag)
    defenses = defense(wars, clan_tag)
    attacks = defaultdict(list)
    recent = []
    for war in wars:
        own, enemy = war["clan"], war["opponent"]
        targets = {
            p["tag"]: p.get("townhallLevel")
            for p in enemy.get("members", [])
            if p.get("tag")
        }
        used = 0
        for player in own.get("members", []):
            hits = player.get("attacks") or []
            used += len(hits)
            for hit in hits:
                stars, th = hit.get("stars"), player.get("townhallLevel")
                if (
                    th
                    and th == targets.get(hit.get("defenderTag"))
                    and type(stars) is int
                    and 0 <= stars <= 3
                ):
                    attacks[player["tag"]].append(stars)
        if len(recent) < 3:
            side_keys = ("tag", "name", "stars", "destructionPercentage", "attacks")
            recent.append(
                {
                    "ended": war.get("endTime"),
                    "kind": war.get("_warKind", "war"),
                    "clan": {k: own[k] for k in side_keys if k in own},
                    "opponent": {k: enemy[k] for k in side_keys if k in enemy},
                    "recordedAttacks": used,
                }
            )
    return {
        "completedWars": len(wars),
        "from": wars[-1].get("endTime") if wars else None,
        "to": wars[0].get("endTime") if wars else None,
        "recent": recent,
        "defense": {
            tag: {k: v for k, v in row.items() if k != "attacks"}
            for tag, row in defenses.items()
        },
        "equalTHAttacks": {
            tag: {
                "samples": len(values),
                "averageStars": round(sum(values) / len(values), 2),
            }
            for tag, values in attacks.items()
        },
    }
