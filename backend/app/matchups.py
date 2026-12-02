"""Compare first hits against other players at the exact same TH pairing in the same war format."""

from collections import Counter


def matchup_report(wars, player):
    # Counts and star totals for opponents of comparable strength, with and without each war.
    counts, totals = Counter(), Counter()
    war_counts, war_totals = Counter(), Counter()
    own = {"attack": [], "defense": []}
    for war_id, war in enumerate(wars):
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
                    if target in targets and (
                        target not in first or order < first[target][0]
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
                    or type(a) is not int
                    or a < 1
                    or type(d) is not int
                    or d < 1
                    or type(stars) is not int
                    or not 0 <= stars <= 3
                ):
                    continue
                key = (kind, a, d)
                if attacker["tag"] == player:
                    own["attack"].append((war_id, key, stars))
                elif target == player:
                    own["defense"].append((war_id, key, stars))
                else:
                    for bucket in (key, kind):
                        counts[bucket] += 1
                        totals[bucket] += stars
                        war_counts[war_id, bucket] += 1
                        war_totals[war_id, bucket] += stars
    result = {}
    for role, hits in own.items():
        differences = []
        peer_hits = sum(counts[key] for key in {key for _, key, _ in hits})
        checked = 0
        validation_wars = set()
        matched_error = baseline_error = 0.0
        for war_id, key, stars in hits:
            if counts[key]:
                diff = stars - totals[key] / counts[key]
                differences.append(diff if role == "attack" else -diff)
            # Reconstruct the player's hit using only OTHER wars and OTHER players.
            # Both benchmarks are evaluated on exactly the same eligible hits.
            other_hits = counts[key] - war_counts[war_id, key]
            if other_hits:
                kind = key[0]
                expected = (totals[key] - war_totals[war_id, key]) / other_hits
                baseline = (totals[kind] - war_totals[war_id, kind]) / (
                    counts[kind] - war_counts[war_id, kind]
                )
                matched_error += abs(stars - expected)
                baseline_error += abs(stars - baseline)
                checked += 1
                validation_wars.add(war_id)
        result[role] = {
            "observed": len(hits),
            "matched": len(differences),
            "peerHits": peer_hits,
            "starsAbovePeers": round(sum(differences) / len(differences), 2)
            if differences
            else None,
        }
        if checked:
            result[role]["validation"] = {
                "hits": checked,
                "wars": len(validation_wars),
                "matchupMAE": round(matched_error / checked, 2),
                "formatMAE": round(baseline_error / checked, 2),
            }
    return result
