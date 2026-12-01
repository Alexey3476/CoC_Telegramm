"""Compare first hits against other players at the exact same TH pairing in the same war format."""

from collections import defaultdict


def matchup_report(wars, player):
    cohorts = defaultdict(list)
    own = {"attack": [], "defense": []}
    for war in wars:
        if war.get("state") != "warEnded":
            continue
        sides = (war.get("clan") or {}, war.get("opponent") or {})
        for side, opponent in (sides, sides[::-1]):
            targets = {m["tag"]: m for m in opponent.get("members", []) if m.get("tag")}
            first = {}
            for attacker in side.get("members", []):
                for hit in attacker.get("attacks") or []:
                    target, order = hit.get("defenderTag"), hit.get("order")
                    if (
                        target in targets
                        and type(order) is int
                        and (target not in first or order < first[target][0])
                    ):
                        first[target] = (order, attacker, hit)
            for target, (_, attacker, hit) in first.items():
                a, d = (
                    attacker.get("townhallLevel"),
                    targets[target].get("townhallLevel"),
                )
                stars = hit.get("stars")
                if (
                    not attacker.get("tag")
                    or not a
                    or not d
                    or type(stars) is not int
                    or not 0 <= stars <= 3
                ):
                    continue
                key = (war.get("_warKind"), a, d)
                if attacker["tag"] == player:
                    own["attack"].append((key, stars))
                elif target == player:
                    own["defense"].append((key, stars))
                else:
                    cohorts[key].append(stars)
    result = {}
    for role, hits in own.items():
        differences = []
        means = {k: sum(v) / len(v) for k, v in cohorts.items()}
        for key, stars in hits:
            if key in means:
                diff = stars - means[key]
                differences.append(diff if role == "attack" else -diff)
        result[role] = {
            "observed": len(hits),
            "matched": len(differences),
            "starsAbovePeers": round(sum(differences) / len(differences), 2)
            if differences
            else None,
        }
    return result
