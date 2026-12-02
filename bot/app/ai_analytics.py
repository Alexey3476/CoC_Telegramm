"""Read-only, deterministic Telegram-to-backend analytics. No model-selected URLs or SQL."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import re
from urllib.parse import quote

import httpx

from app.access_policy import highest_role
from app.settings import settings


@dataclass
class AnalyticsResult:
    data: dict = field(default_factory=dict)
    state: dict = field(default_factory=dict)
    reply: str | None = None
    choices: tuple = ()
    sensitive: bool = False


def fields(row, *keys):
    return {key: row[key] for key in keys if key in row}


def player_facts(player):
    result = fields(
        player,
        "tag",
        "name",
        "townHallLevel",
        "donations",
        "raidLoot",
        "warPreference",
        "history",
        "cwlHistory",
        "cwlCurrent",
        "clanRank",
        "selectionScore",
        "scoreWeights",
        "scoreComponents",
        "confidence",
        "relativeStrength",
        "townHallPeers",
        "strengthCoverage",
    )
    for key in ("history", "cwlHistory", "cwlCurrent"):
        if isinstance(record := result.get(key), dict):
            result[key] = fields(
                record,
                "wars",
                "attacksUsed",
                "attacksPossible",
                "missedAttacks",
                "stars",
                "qualityPct",
                "reliabilityPct",
                "knownTargetAttacks",
                "playedRounds",
                "starsToEight",
            )
    return result


def topic(text):
    intents = (
        ("promotion", ("повыс", "повыш", "соруковод", "продвин", "promot")),
        ("demotion", ("пониз", "пониж", "demot")),
        ("kick", ("кик", "выгн", "исключ", "kick")),
        ("plan", ("ротац", "постав", "состав", "lineup")),
        ("bonus", ("бонус", "медал")),
        (
            "growth",
            (
                "кто больше всего вырос",
                "кто вырос",
                "кто сильнее вырос",
                "прогресс клана",
            ),
        ),
        ("defense", ("защитник", "лучшая защита")),
        ("equal", ("против равн", "по равн")),
        ("wars", ("проигра", "последние войны", "история войн")),
        ("season", ("сезон лвк", "звёзд сезона", "звезд сезона")),
        (
            "rating",
            ("рейтинг", "выше", "качеств", "сравни", "почему", "атак", "дисциплин"),
        ),
        (
            "profile",
            (
                "аккаунт",
                "игрок",
                "профиль",
                "защит",
                "рейд",
                "прогресс",
                "развит",
                "развив",
                "донат",
                "расскажи про",
            ),
        ),
    )
    return next(
        (name for name, stems in intents if any(s in text for s in stems)), None
    )


async def verified_leader(*, user_id, group_id, backend, bindings_store):
    """Check current CoC role on a token-proven account in the configured clan."""
    if not settings.coc_clan_tag:
        return False
    try:
        roster = await backend("/clan?fresh=true")
        members = roster["memberList"]
        if (
            roster.get("tag") != "#" + settings.coc_clan_tag.strip().upper().lstrip("#")
            or not members
            or len({p["tag"] for p in members}) != len(members)
            or len(members) != roster.get("members")
        ):
            return False
        accounts = await asyncio.to_thread(
            bindings_store.get_user_accounts, group_id, user_id
        )
        verified = {a.coc_player_tag for a in accounts if a.token_verified}
        return highest_role(verified, members) in {"leader", "coLeader"}
    except (LookupError, TypeError, ValueError, RuntimeError, OSError, httpx.HTTPError):
        return False


async def gather_ai_context(
    question,
    *,
    user_id,
    group_id,
    private,
    backend,
    bindings_store,
    previous,
    plan_loader=None,
):
    selected = question.strip().upper()
    if previous.get("pending") and selected in previous.get("options", []):
        question = previous["pending"] + " " + selected
    text = question.casefold()
    intent = topic(text)
    if (
        intent is None
        and not previous.get("tags")
        and not ("#" in text or "лвк" in text)
    ):
        return AnalyticsResult()
    if intent is None:
        intent = "season" if "лвк" in text else "profile"
    sensitive = intent in {"plan", "bonus", "promotion", "kick", "demotion"}
    denied = AnalyticsResult(
        reply="Рекомендации доступны в личном чате главе и соруководителям. Для подтверждения своего аккаунта используй /bind #ТЕГ.",
        sensitive=True,
    )
    if sensitive:
        if not private or not await verified_leader(
            user_id=user_id,
            group_id=group_id,
            backend=backend,
            bindings_store=bindings_store,
        ):
            return denied
        if intent == "plan" and "кв" in text and "лвк" not in text:
            regular = await backend("/next-war?mode=war")
            team = (regular.get("categories") or {}).get("main", [])
            return AnalyticsResult(
                data={
                    "source": "selection",
                    "mode": "war",
                    "size": regular.get("lineupSize"),
                    "players": [
                        fields(
                            p,
                            "name",
                            "tag",
                            "townHallLevel",
                            "selectionScore",
                            "confidence",
                        )
                        for p in team
                    ],
                },
                sensitive=True,
            )
        if intent == "demotion":
            return AnalyticsResult(
                reply="История атак и участия не показывает, как игрок выполнял обязанности по званию. Для решения о понижении нужна оценка этих обязанностей руководством.",
                sensitive=True,
            )
        if intent == "plan":
            plan = await plan_loader() if plan_loader else await backend("/cwl/planner")
            requested = re.search(r"(?:раунд\w*\s*([1-7])|([1-7])\s*раунд)", text)
            words = ("перв", "втор", "трет", "четвер", "пят", "шест", "седьм")
            number = (
                int(requested.group(1) or requested.group(2))
                if requested
                else next(
                    (
                        i
                        for i, word in enumerate(words, 1)
                        if word in text.replace("ё", "е")
                    ),
                    plan.get("nextRound"),
                )
            )
            row = next(
                (r for r in plan.get("rounds", []) if r.get("number") == number), {}
            )
            return AnalyticsResult(
                data={
                    "source": "cwl/planner",
                    "season": plan.get("seasonId"),
                    "round": fields(
                        row,
                        "number",
                        "enemySource",
                        "confirmedSchedule",
                        "enemyTownHalls",
                        "lineup",
                        "risk",
                        "expectedStars",
                        "expectedEnemyStars",
                    ),
                },
                sensitive=True,
            )
        analysis = await backend(
            "/next-war?mode=cwl" if intent == "bonus" else "/next-war?mode=war"
        )
        rows = (analysis.get("categories") or {}).get(intent, [])
        return AnalyticsResult(
            data={
                "source": "selection",
                "category": intent,
                "season": (analysis.get("cwlSeason") or {}).get("seasonId"),
                "candidates": [
                    dict(
                        player_facts(p),
                        **fields(p, "contributionScore", "missedWarsInARow"),
                    )
                    for p in rows[:8]
                ],
                "limits": "Игровые сигналы для ручной проверки. Управленческие качества не измеряются. Отказ от войн допустим.",
            },
            sensitive=True,
        )
    roster = await backend("/clan")
    members = roster.get("memberList") or []
    by_tag = {
        p["tag"]: p
        for p in members
        if isinstance(p, dict)
        and re.fullmatch(r"#[A-Z0-9]{2,16}", str(p.get("tag", "")))
    }
    accounts = await asyncio.to_thread(
        bindings_store.get_user_accounts, group_id, user_id
    )
    mine = [a.coc_player_tag for a in accounts if a.coc_player_tag in by_tag]
    if intent == "season":
        facts = await backend("/cwl")
        return AnalyticsResult(
            data=dict(
                source="cwl",
                **fields(
                    facts,
                    "state",
                    "seasonId",
                    "observedRounds",
                    "currentPlace",
                    "wins",
                    "losses",
                    "missingWars",
                    "standingsComplete",
                    "totalStars",
                ),
            )
        )
    if intent == "growth":
        days = 7 if "недел" in text else 30
        data = await backend(f"/analytics/growth?days={days}")
        return AnalyticsResult(
            data={
                **fields(data, "rankedBy", "days", "members"),
                "players": [
                    dict(p, name=by_tag[p["tag"]].get("name"))
                    for p in data.get("players", [])[:8]
                    if p["tag"] in by_tag
                ],
            }
        )
    if intent in {"wars", "defense", "equal"}:
        data = await backend("/analytics/battles")
        facts = fields(data, "completedWars", "from", "to")
        if intent == "wars":
            return AnalyticsResult(data={**facts, "recent": data.get("recent", [])})
        key, metric = (
            ("defense", "defenseIndex")
            if intent == "defense"
            else ("equalTHAttacks", "averageStars")
        )
        th = re.search(r"(?:th|тх)\s*(\d{1,2})", text)
        rows = [
            dict(row, **fields(by_tag[tag], "tag", "name", "townHallLevel"))
            for tag, row in data.get(key, {}).items()
            if tag in by_tag
            and row.get(metric) is not None
            and (not th or by_tag[tag].get("townHallLevel") == int(th.group(1)))
        ]
        rows.sort(
            key=lambda r: (-r[metric] if intent == "defense" else r[metric], r["tag"])
        )
        return AnalyticsResult(data={**facts, key: rows[:10]})

    # Resolve only roster tags. Never interpolate a name, callback value or model text into a route.
    explicit = set(re.findall(r"#[a-z0-9]+", text))
    if explicit - {tag.casefold() for tag in by_tag}:
        return AnalyticsResult(reply="Этот тег отсутствует в текущем составе клана.")
    mentioned = [
        tag
        for tag, p in by_tag.items()
        if tag.casefold() in explicit
        or (
            p.get("name")
            and re.search(
                r"(?<!\w)" + re.escape(p["name"].casefold()) + r"(?!\w)", text
            )
        )
    ]
    prior = [tag for tag in previous.get("tags", []) if tag in by_tag]
    tags = mentioned
    if (
        len(mentioned) > 1
        and not explicit
        and not any(w in text for w in ("сравни", "выше", "лучше"))
    ):
        return AnalyticsResult(
            state={"pending": question[:500], "options": mentioned},
            choices=tuple((f"{by_tag[t]['name']} {t}", t) for t in mentioned),
            reply="Имя совпало у нескольких игроков. Выбери тег.",
        )
    if selected in by_tag and previous.get("pending"):
        tags = [selected]
    if (
        len(mentioned) == 1
        and prior
        and any(w in text for w in ("сравни", "его", "него"))
    ):
        tags = list(dict.fromkeys([prior[0], *mentioned]))
    own = any(s in text for s in ("мой", "моих", "моём", "моем", "у меня", "мои"))
    if own and not mentioned:
        if not mine:
            return AnalyticsResult(
                reply="Для анализа своего аккаунта сначала привяжи его через /bind."
            )
        if len(mine) == 1 or ("какой" in text and "лучше" in text):
            tags = mine
    if not tags and not own and prior:
        tags = prior
    if not tags and (intent == "profile" or own or "сравни" in text or "выше" in text):
        options = mine if own else list(by_tag)
        return AnalyticsResult(
            state={"pending": question[:500], "options": options},
            choices=tuple((by_tag[t].get("name") or t, t) for t in options),
            reply="Выбери игрока или напиши его имя или тег.",
        )
    mode = (
        "cwl"
        if "лвк" in text or ("кв" not in text and previous.get("mode") == "cwl")
        else "war"
    )
    report = await backend(f"/next-war?mode={mode}")
    players = [p for p in report.get("clanRanking", []) if p.get("tag") in by_tag]
    picked = [p for p in players if p["tag"] in tags] if tags else players[:10]
    facts = {
        "question": question[:1500],
        "source": "selection",
        "mode": mode,
        "observedWarCount": report.get("observedWarCount"),
        "players": [player_facts(p) for p in picked[:8]],
    }
    if len(picked) == 1:
        target = picked[0]
        peers = [
            p
            for p in players
            if p.get("townHallLevel") == target.get("townHallLevel") and p is not target
        ]
        scores = [
            p["selectionScore"]
            for p in peers
            if isinstance(p.get("selectionScore"), (int, float))
        ]
        facts["sameTH"] = {
            "otherAccountsWithScore": len(scores),
            "meanScore": round(sum(scores) / len(scores), 1) if scores else None,
        }
    if "без доната" in text or "не учитывать донат" in text:
        facts["donationsExcluded"] = True
        for row in facts["players"]:
            row.pop("donations", None)
        facts["scoreNote"] = (
            "Веса боевого рейтинга переданы в scoreWeights. Донат не входит в эту формулу."
        )
    if intent == "profile" and tags:
        details = []
        days = (
            0
            if "всё время" in text or "все время" in text
            else (30 if "месяц" in text else 7)
        )
        for tag in tags[:2]:
            encoded = quote(tag, safe="")
            progress, defense, raids = await asyncio.gather(
                backend(f"/progress/{encoded}?days={days}"),
                backend(f"/defense/{encoded}"),
                backend(f"/raid-history/{encoded}"),
            )
            details.append(
                {
                    "tag": tag,
                    "progress": fields(
                        progress,
                        "comparisonDay",
                        "snapshotDay",
                        "snapshotCount",
                        "changes",
                    ),
                    "ranked": fields(
                        progress.get("ranked") or {},
                        "tier",
                        "modes",
                        "war",
                        "available",
                    ),
                    "defense": fields(
                        defense, "attacksReceived", "equalTHAttacks", "defenseIndex"
                    ),
                    "raids": fields(
                        raids,
                        "observedSeasons",
                        "participations",
                        "attacks",
                        "gold",
                        "goldPerAttack",
                    ),
                }
            )
        facts["details"] = details
    return AnalyticsResult(data=facts, state={"tags": tags[:8], "mode": mode})
