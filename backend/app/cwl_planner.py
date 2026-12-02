"""Deterministic 15-player CWL planning with bounded, evidence-labelled estimates."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import combinations

from app.account_strength import evaluate
from app.coc_client import current_cwl_players, summarize_cwl

SIZE = 15
REWARD_STARS = 8


def town_hall(member):
    value = member.get("townHallLevel") or member.get("townhallLevel")
    return value if type(value) is int and value > 0 else None


def roster(members):
    if not isinstance(members, list):
        return {}
    return {m["tag"]: m for m in members if isinstance(m, dict) and m.get("tag")}


def war_sides(war, clan_tag):
    home, away = war.get("clan") or {}, war.get("opponent") or {}
    return (away, home) if away.get("tag") == clan_tag else (home, away)


def attack_evidence(wars, clan_tag=None):
    """Deduplicate snapshots and use real comparable-TH attacks with a neutral prior later."""
    stats = defaultdict(Counter)
    seen = set()
    for war in wars:
        if war.get("state") != "warEnded":
            continue
        sides = (war.get("clan") or {}, war.get("opponent") or {})
        participants = sorted(str(side.get("tag") or "") for side in sides)
        identity = (war.get("startTime") or war.get("endTime") or war.get("_warTag"), *participants)
        if identity in seen:
            continue
        seen.add(identity)
        for side, other in (sides, sides[::-1]):
            if clan_tag and side.get("tag") != clan_tag:
                continue
            enemies = roster(other.get("members"))
            allowed = war.get("attacksPerMember") or 1
            for tag, member in roster(side.get("members")).items():
                attacks = (member.get("attacks") or [])[:allowed]
                stat = stats[tag]
                stat["possible"] += allowed
                stat["used"] += len(attacks)
                th = town_hall(member)
                for attack in attacks:
                    defender = enemies.get(attack.get("defenderTag")) or {}
                    if th and town_hall(defender) == th and type(attack.get("stars")) is int:
                        stat["comparable"] += 1
                        stat["comparableStars"] += min(3, max(0, attack["stars"]))
    return stats


@dataclass(frozen=True)
class Player:
    tag: str
    name: str
    th: int | None
    defense: float
    power: float
    quality: float
    reliability: float
    coverage: int
    comparable: int
    availability: str = "unknown"
    public_stars: int = 0
    estimated_slot: bool = False

    @property
    def offense(self):
        return self.power + self.quality + 2 * self.reliability

    def display(self):
        return {
            "tag": None if self.estimated_slot else self.tag,
            "name": self.name,
            "townHallLevel": self.th,
            "developmentCoverage": self.coverage,
            "comparableAttacks": self.comparable,
            "availability": self.availability,
        }


def player(member, profiles, history, *, enemy=False, fallback_th=13):
    tag = member["tag"]
    profile = profiles.get(tag) or {}
    th = town_hall(profile) or town_hall(member)
    coverage, development = 0, None
    if profile:
        score = evaluate({**profile, "townHallLevel": th})
        coverage, development = score["coverage"], score["development"]
    # Shrink development measurements towards the prior by observed category coverage.
    # Buildings are private. Their strength is represented by a TH/development proxy.
    prior = 0.78 if enemy else 0.62
    development = prior + coverage / 100 * ((development or 0) / 100 - prior)
    base = th or fallback_th
    stat = history.get(tag, {})
    possible, used = stat.get("possible", 0), stat.get("used", 0)
    n = stat.get("comparable", 0)
    reliable = (used + (0.97 if enemy else 0.90) * 6) / (possible + 6)
    quality = (stat.get("comparableStars", 0) + 2.15 * 6) / (n + 6) - 2.15
    availability = profile.get("warPreference") or "unknown"
    return Player(
        tag, str(profile.get("name") or member.get("name") or tag), th,
        base + 0.45 * development, base + 0.85 * development, quality, reliable,
        coverage, n, availability, profile.get("warStars") or 0,
    )


def strongest(players, preferred=frozenset(), ready=frozenset()):
    return sorted(players, key=lambda p: (-(p.defense + p.offense), p.tag not in ready,
                                          p.tag not in preferred, -p.public_stars, p.tag))


def pessimistic_lineup(players, fallback_th):
    result = strongest(players)[:SIZE]
    for i in range(len(result), SIZE):
        th = max(fallback_th, max((p.th or 0 for p in result), default=0))
        result.append(Player(f"~{i}", "Неизвестный участник", None, th + 0.4, th + 0.7,
                             0.0, 0.97, 0, 0, estimated_slot=True))
    return strongest(result)


def attack_value(attacker, defender):
    edge = (attacker.power - defender.defense - 0.25) / 1.65
    stars = 2.15 + 0.84 * math.tanh(edge) + attacker.quality
    return attacker.reliability * min(2.98, max(0.35, stars))


def side_estimate(attackers, defenders, actual=None):
    """Pair stronger attacks with stronger bases, retaining any observed attack stars."""
    actual = actual or {}
    occupied = {}
    used = set()
    for tag, member in roster(actual.get("members")).items():
        attacks = member.get("attacks") or []
        if attacks:
            attack = attacks[0]
            occupied[tag] = min(3, max(0, attack.get("stars") or 0))
            if attack.get("defenderTag"):
                used.add(attack["defenderTag"])
    available = sorted((p for p in defenders if p.tag not in used), key=lambda p: (-p.defense, p.tag))
    remaining = sorted((p for p in attackers if p.tag not in occupied), key=lambda p: (-p.offense, p.tag))
    pairs = zip(remaining, available)
    forecast = {a.tag: attack_value(a, d) for a, d in pairs}
    # Multiple attacks on one base count only once towards the team's game total.
    observed_stars = actual.get("stars") or 0
    return max(observed_stars, min(3 * len(attackers), observed_stars + sum(forecast.values()))), forecast


def estimate(team, enemy, own_actual=None, enemy_actual=None):
    own, forecasts = side_estimate(team, enemy, own_actual)
    # A short handed recommendation leaves unmatched attackers with a weak hypothetical target.
    weak_slot = Player("~", "", None, 1, 1, 0, 0, 0, 0, estimated_slot=True)
    enemy_defenses = [*team, *([weak_slot] * max(0, SIZE - len(team)))]
    adverse, _ = side_estimate(enemy, enemy_defenses, enemy_actual)
    return own, adverse, forecasts


def objective(prediction):
    own, enemy, _ = prediction
    # Smooth a 10-star win bonus near a tied forecast to avoid discontinuities.
    return own + 5 * (1 + math.tanh((own - enemy) / 4))


def protected_coverage(team, enemy):
    top_attackers = sorted(team, key=lambda p: (-p.offense, p.tag))[:2]
    top_defenders = sorted(enemy, key=lambda p: (-p.defense, p.tag))[:2]
    return tuple(attack_value(a, d) for a, d in zip(top_attackers, top_defenders))


def lineup(candidates, opponent, required, preferred, progress, opportunities, ready=frozenset()):
    """Greedy exchanges under a fixed strongest-lineup quality and win-margin floor."""
    ranked = strongest(candidates, preferred, ready)
    fixed = {p.tag for p in ranked if p.tag in required}
    team = [p for p in ranked if p.tag in fixed][:SIZE]
    team += [p for p in ranked if p.tag not in fixed][:SIZE - len(team)]
    baseline = estimate(team, opponent)
    bench = sorted(ranked, key=lambda p: p.tag)

    def battle_rank(team, prediction):
        return (round(objective(prediction), 8), sum(p.tag in ready for p in team),
                sum(p.tag in preferred for p in team))

    def improvements(current):
        selected = {p.tag for p in current}
        for i, outgoing in enumerate(current):
            if outgoing.tag not in fixed:
                for incoming in bench:
                    if incoming.tag not in selected:
                        alternative = [*current[:i], incoming, *current[i + 1:]]
                        yield alternative, estimate(alternative, opponent)

    # The strongest individual roster is a starting point. Allow pairing-aware improvements.
    for _ in range(2):
        best = max(improvements(team), key=lambda step: battle_rank(*step), default=None)
        if best is None or battle_rank(*best) <= battle_rank(team, baseline):
            break
        team, baseline = best

    own, adverse, _ = baseline
    baseline_tags = {p.tag for p in team}
    safe_margin = own - adverse
    coverage = protected_coverage(team, opponent)
    if len(team) == SIZE and safe_margin >= 3:
        def rotation_value(prediction):
            _, _, projected = prediction
            total = 0.0
            for tag, stars in projected.items():
                remaining = REWARD_STARS - progress.get(tag, 0.0)
                if 0 < remaining <= stars + opportunities.get(tag, 0) * 2.2:
                    total += min(1.0, stars / remaining) + (0.65 if stars >= remaining else 0.0)
                total += 0.24 * (tag in preferred) + 0.12 * (tag in ready)
            return total

        current_value = rotation_value(baseline)
        for _ in range(SIZE):
            best = None
            best_key = (current_value + 1e-8, -math.inf)
            for alternative, prediction in improvements(team):
                stars, rival, _ = prediction
                if stars < own - 0.7 or stars - rival < max(3, safe_margin - 0.9):
                    continue
                rating = rotation_value(prediction)
                candidate_key = (rating, objective(prediction))
                if candidate_key > best_key and all(
                    new >= old - 0.20 for new, old in zip(protected_coverage(alternative, opponent), coverage)
                ):
                    best = alternative
                    best_key = candidate_key
            if best is None:
                break
            team, current_value = best, best_key[0]

    final = estimate(team, opponent)
    reasons = {p.tag: ("required" if p.tag in fixed else "preferred" if p.tag in preferred
                      else "rotation" if p.tag not in baseline_tags else "strength")
               for p in team}
    return strongest(team), final, reasons


def build_plan(group, wars, clan_tag, profiles, historic_wars, public_rosters, readiness, instructions):
    clans = {c["tag"]: c for c in group.get("clans") or [] if c.get("tag")}
    state, season = group.get("state"), group.get("seasonId")
    summary = summarize_cwl(group, wars, clan_tag)
    schedule = group.get("rounds") or []
    own_wars = {}
    by_tag = {tag: n for n, r in enumerate(schedule, 1) for tag in r.get("warTags") or [] if tag != "#0"}
    for war in wars:
        our, enemy = war_sides(war, clan_tag)
        number = war.get("_round") or by_tag.get(war.get("_warTag"))
        if our.get("tag") == clan_tag and enemy.get("tag") and type(number) is int and 1 <= number <= 7:
            own_wars[number] = (war, our, enemy)
    count = max(5 if len(clans) == 6 else 7, max(own_wars, default=0))
    sizes = {war.get("teamSize") for war in wars if war.get("teamSize")}
    out = {
        "seasonId": season, "state": state, "teamSize": next(iter(sizes)) if len(sizes) == 1 else None,
        "standings": summary["standings"], "currentPlace": summary["currentPlace"],
        "missingWars": summary["missingWars"], "partial": bool(group.get("partial")) or not summary["standingsComplete"],
        "rounds": [], "rewards": [], "nextRound": None,
    }
    if not season or state == "notInWar":
        return {**out, "status": "unavailable"}
    if sizes - {SIZE}:
        return {**out, "status": "unsupported_size"}

    registered_own = roster(group.get("registeredMembers")) or roster(clans.get(clan_tag, {}).get("members"))
    known_own = {tag: member for _, own, _ in own_wars.values() for tag, member in roster(own.get("members")).items()}
    player_info = registered_own or known_own
    own_stats = attack_evidence([*wars, *historic_wars], clan_tag)
    enemy_stats = attack_evidence(wars)
    players = {tag: player(member, profiles, own_stats) for tag, member in player_info.items()}
    fallback_th = max((p.th or 0 for p in players.values()), default=0) or 13
    observed_rosters = defaultdict(dict)
    for war in wars:
        for side in (war.get("clan") or {}, war.get("opponent") or {}):
            if side.get("tag") != clan_tag:
                observed_rosters[side.get("tag")].update(roster(side.get("members")))
    opponents = {}
    for tag in sorted(clans.keys() | {enemy["tag"] for _, _, enemy in own_wars.values()}):
        if tag == clan_tag:
            continue
        data = clans.get(tag, {})
        registered = roster(data.get("members"))
        public = roster(public_rosters.get(tag))
        observed = {**public, **observed_rosters[tag]}
        source = ("registered" if registered else "public_clan" if public
                  else "observed_roster" if observed else "unavailable")
        ranked = [player(member, profiles, enemy_stats, enemy=True, fallback_th=fallback_th)
                  for member in (registered or observed).values()]
        opponents[tag] = (data.get("name") or tag, source, pessimistic_lineup(ranked, fallback_th), len(registered))
    published = {other["tag"] for _, _, other in own_wars.values()}
    undisclosed = sorted((tag for tag in opponents if tag not in published),
                         key=lambda tag: (-sum(p.offense + p.defense for p in opponents[tag][2]), tag))
    revealed_closed = max((n for n, (w, _, _) in own_wars.items() if w.get("state") in {"inWar", "warEnded"}),
                          default=0)
    season_closed = state in {"ended", "warEnded"}
    season_stats = current_cwl_players(group, wars, clan_tag)
    earned = Counter({tag: data["stars"] for tag, data in season_stats.items()})
    selected = Counter()
    for war, current, _ in own_wars.values():
        if war.get("state") not in {"warEnded", "inWar"}:
            continue
        for tag, member in roster(current.get("members")).items():
            selected[tag] += 1

    progress = dict(earned)
    open_rounds = [n for n in range(1, count + 1) if not season_closed and n >= revealed_closed
                   and (n not in own_wars or own_wars[n][0].get("state") == "preparation")]
    games = {tag: [] for tag in players}
    assumptions = iter(undisclosed)
    match_models = {}
    attacks_forecast = league_points = 0.0
    used_slots = 0
    plan_clan = clans.get(clan_tag)

    def available(candidate, number):
        return (candidate.availability != "out"
                and instructions.get(number, {}).get(candidate.tag) != "out"
                and readiness.get(number, {}).get(candidate.tag) not in {"out", "heroes"})

    for number in range(1, count + 1):
        war, current, other = own_wars.get(number, ({}, {}, {}))
        tag = other.get("tag")
        confirmed_schedule = bool(tag)
        mutable = number in open_rounds
        if mutable and not tag:
            tag = next(assumptions, None)
        phase = war.get("state") or ("forecast" if mutable else "unavailable")
        row = {"number": number, "state": phase, "mutable": mutable, "confirmedSchedule": confirmed_schedule,
               "enemyTag": tag, "enemyName": str(other.get("name") or opponents.get(tag, (None,))[0] or ""),
               "startTime": war.get("startTime"), "endTime": war.get("endTime"),
               "stars": current.get("stars"), "enemyStars": other.get("stars")}
        out["rounds"].append(row)
        if phase in {"warEnded", "unavailable"}:
            used_slots += len(roster(current.get("members")))
            continue
        _, source, opponent, _ = opponents.get(tag) or (
            None, "unavailable", pessimistic_lineup([], fallback_th), 0)
        actual = roster(other.get("members"))
        if len(actual) == SIZE:
            source = "confirmed"
            opponent = strongest(player(member, profiles, enemy_stats, enemy=True, fallback_th=fallback_th)
                                 for member in actual.values())
        row.update(enemySource=source, enemyLineup=[p.display() for p in opponent],
                   enemyTownHalls=dict(sorted(Counter(p.th for p in opponent if p.th).items(), reverse=True)),
                   enemyUnknown=sum(p.th is None for p in opponent))
        if phase == "inWar":
            team = [players.get(t) or player(m, profiles, own_stats) for t, m in roster(current.get("members")).items()]
            prediction = estimate(team, opponent, current, other)
            reasons = {p.tag: "in_war" for p in team}
        elif mutable:
            if out["nextRound"] is None:
                out["nextRound"] = number
            directives = instructions.get(number, {})
            required = {t for t, action in directives.items() if action == "required"}
            preferred = {t for t, action in directives.items() if action == "preferred"}
            ready = {t for t, response in readiness.get(number, {}).items() if response == "ready"}
            candidates = [candidate for candidate in players.values() if available(candidate, number)]
            row["blockedRequired"] = sorted(required - {p.tag for p in candidates})
            future_opportunities = {p.tag: sum(available(p, later)
                                      for later in open_rounds if later > number) for p in candidates}
            team, prediction, reasons = lineup(candidates, opponent, required, preferred, progress,
                                               future_opportunities, ready)
        else:
            continue

        ours, theirs, forecasts = prediction
        if team:
            scored = (current.get("stars") or 0) if phase == "inWar" else 0
            attacks_forecast += ours - scored
            league_points += objective(prediction) - scored
            if tag:
                match_models[tag] = (ours, theirs)
        used_slots += len(team)
        for participant in team:
            projected = forecasts.get(participant.tag, 0.0)
            progress[participant.tag] = progress.get(participant.tag, 0.0) + projected
            if phase != "inWar" and participant.tag in games:
                games[participant.tag].append(number)
        old_lineup = roster(current.get("members"))
        row.update(lineup=[{**p.display(), "expectedStars": round(forecasts[p.tag], 2) if p.tag in forecasts else None,
                            "reason": reasons[p.tag], "readiness": readiness.get(number, {}).get(p.tag, "unknown")}
                           for p in strongest(team)],
                   suggestedOut=sorted(set(old_lineup) - {p.tag for p in team}) if mutable else [],
                   suggestedIn=sorted({p.tag for p in team} - set(old_lineup)) if mutable and old_lineup else [],
                   rotation=[p.tag for p in team if reasons[p.tag] in {"preferred", "rotation"}],
                   expectedStars=round(ours, 1) if team else None,
                   expectedEnemyStars=round(theirs, 1) if team else None,
                   risk=("incomplete" if len(team) < SIZE or source == "unavailable" else
                         "high" if ours - theirs < 3 else "moderate" if ours - theirs < 7 or source != "confirmed" else "low"))

    for tag, member in sorted({**known_own, **player_info}.items(), key=lambda pair: (-earned[pair[0]], pair[0])):
        forecast = progress.get(tag, 0.0)
        stats = season_stats.get(tag, {})
        out["rewards"].append({"tag": tag, "name": str(member.get("name") or tag), "stars": earned[tag],
                               "starsToEight": max(0, REWARD_STARS - earned[tag]), "playedRounds": stats.get("playedRounds", 0),
                               "assignedRounds": selected[tag], "missedAttacks": stats.get("missedAttacks", 0),
                               "plannedRounds": games.get(tag, []), "expectedSeasonStars": round(forecast, 1),
                               "projectedFullReward": forecast >= REWARD_STARS})

    predicted_place = None
    if plan_clan and len(clans) in {6, 8} and len(match_models) == len(open_rounds) + sum(
        war.get("state") == "inWar" for war, _, _ in own_wars.values()
    ) and (match_models or season_closed) and all(t[1] != "unavailable" for t in opponents.values()):
        predicted_place = project_place(clans, wars, clan_tag, opponents, match_models)
    return {**out, "status": "ok", "roundCount": count, "roundSlots": SIZE, "totalSlots": count * SIZE,
            "usedOrPlannedSlots": used_slots, "registeredCount": len(registered_own),
            "registrationKnown": bool(registered_own), "projectedPlace": predicted_place,
            "projectedRemainingAttackStars": round(attacks_forecast, 1), "projectedRemainingLeaguePoints": round(league_points, 1),
            "registration": [p.display() for p in strongest(players.values())],
            "group": [{"tag": tag, "name": name, "rosterSource": source, "registeredCount": registered,
                       "strongestAvailableTownHalls": dict(sorted(Counter(p.th for p in observed if p.th).items(), reverse=True)),
                       "unknownTownHalls": sum(p.th is None for p in observed)}
                      for tag, (name, source, observed, registered) in opponents.items()]}


def project_place(clans, wars, clan_tag, opponents, own_models):
    """One group scenario, incorporating observed outcomes before modeling remaining pairings."""
    points = dict.fromkeys(clans, 0.0)
    observed = {}
    for war in wars:
        first, second = war.get("clan") or {}, war.get("opponent") or {}
        if first.get("tag") in clans and second.get("tag") in clans:
            observed[frozenset((first["tag"], second["tag"]))] = (war.get("state"), first, second)
    for first, second in combinations(sorted(clans), 2):
        state, home, away = observed.get(frozenset((first, second)), (None, {}, {}))
        if state == "warEnded":
            if home.get("stars") is None or away.get("stars") is None:
                return None
            stars = home["stars"], away["stars"]
            result = [(stars[i], side.get("destructionPercentage") or 0) for i, side in enumerate((home, away))]
            points[home["tag"]] += stars[0] + 10 * (result[0] > result[1])
            points[away["tag"]] += stars[1] + 10 * (result[1] > result[0])
            continue
        if clan_tag in {first, second}:
            rival = second if first == clan_tag else first
            if rival not in own_models:
                return None
            model = own_models[rival]
            stars = model if first == clan_tag else model[::-1]
        else:
            stars = estimate(opponents[first][2], opponents[second][2])[:2]
        points[first] += objective((*stars, {}))
        points[second] += objective((*stars[::-1], {}))
    return 1 + sum(score > points[clan_tag] for score in points.values())
