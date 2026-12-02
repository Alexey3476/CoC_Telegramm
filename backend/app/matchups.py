"""Compare first hits against other players at the exact same TH pairing in the same war format."""

from collections import defaultdict


def matchup_report(wars, player):
    cohorts = defaultdict(list)
    own = {"attack": [], "defense": []}
    for war in wars:
        if war.get("state") != "warEnded":
            continue
        kind = war.get("_warKind") or ("cwl" if war.get("_warTag") else None)
        if kind not in {"war", "cwl"}:
            continue
        sides = (war.get("clan") or {}, war.get("opponent") or {})
        for side, opponent in (sides, sides[::-1]):
            targets = {m["tag"]: m for m in opponent.get("members", []) if m.get("tag")}
            first = {}
            unknown_order = set()
            for attacker in side.get("members", []):
                for hit in attacker.get("attacks") or []:
                    target, order = hit.get("defenderTag"), hit.get("order")
                    if type(order) is not int or order <= 0:
                        unknown_order.add(target)
                        continue
                    if (
                        target in targets
                        and (target not in first or order < first[target][0])
                    ):
                        first[target] = (order, attacker, hit)
            for target, (_, attacker, hit) in first.items():
                if target in unknown_order:
                    continue
                a, d = (
                    attacker.get("townhallLevel"),
                    targets[target].get("townhallLevel"),
                )
                stars = hit.get("stars")
                if (
                    not attacker.get("tag")
                    or type(a) is not int or a < 1
                    or type(d) is not int or d < 1
                    or type(stars) is not int
                    or not 0 <= stars <= 3
                ):
                    continue
                key = (kind, a, d)
                if attacker["tag"] == player:
                    own["attack"].append((key, stars))
                elif target == player:
                    own["defense"].append((key, stars))
                else:
                    cohorts[key].append(stars)
    result = {}
    means = {k: sum(v) / len(v) for k, v in cohorts.items()}
    for role, hits in own.items():
        differences = []
        peer_hits = sum(len(cohorts.get(key, ())) for key in {key for key, _ in hits})
        for key, stars in hits:
            if key in means:
                diff = stars - means[key]
                differences.append(diff if role == "attack" else -diff)
        result[role] = {
            "observed": len(hits),
            "matched": len(differences),
            "peerHits": peer_hits,
            "starsAbovePeers": round(sum(differences) / len(differences), 2)
            if differences
            else None,
        }
    return result
