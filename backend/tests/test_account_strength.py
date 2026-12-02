from app.account_strength import evaluate, rank


def profile(th=15, level=5):
    return {
        "tag": "#A",
        "townHallLevel": th,
        "heroes": [{"name": "King", "level": level, "maxLevel": 10}],
        "troops": [{"name": "Barbarian", "level": level, "maxLevel": 10}],
    }


def test_th_dominates_and_performance_is_irrelevant():
    low = profile(14, 10)
    high = profile(15, 1)
    assert evaluate(high)["accountStrength"] > evaluate(low)["accountStrength"]
    assert evaluate(high) == evaluate(
        {**high, "warStars": 9999, "donations": 0, "missedAttacks": 100}
    )


def test_unknown_is_not_zero_and_ratios_are_normalized():
    assert evaluate({"townHallLevel": 15})["accountStrength"] is None
    a = profile()
    b = profile()
    b["heroes"] = [{"level": 50, "maxLevel": 100}]
    assert evaluate(a)["accountStrength"] == evaluate(b)["accountStrength"]
    assert evaluate(a)["coverage"] == 60


def test_builder_base_excluded_and_peers():
    a = profile()
    b = profile(level=10)
    b["tag"] = "#B"
    a["heroes"].append({"level": 100, "maxLevel": 100, "village": "builderBase"})
    rows = rank([a, b])
    assert rows[0]["tag"] == "#B"
    assert rows[0]["peerPercentile"] == 75


def test_army_can_outdevelop_higher_th_and_mixed_is_unordered():
    low, high, mixed = profile(14, 8), profile(16, 3), profile(15, 9)
    high["tag"], mixed["tag"] = "#B", "#C"
    mixed["heroes"][0]["level"] = 2
    measured = {row["tag"]: row for row in rank([low, high, mixed])}
    assert measured["#A"]["armyComparison"] == {"ahead": 1, "behind": 0, "mixed": 1, "tied": 0}


def test_new_unlock_cannot_make_other_army_dominate():
    early, upgraded = profile(level=10), profile(level=10)
    upgraded["troops"].append({"name": "Archer", "level": 1, "maxLevel": 10})
    for row in rank([early, upgraded]):
        assert not sum(row["armyComparison"].values())
        assert row["peerPercentile"] is None
