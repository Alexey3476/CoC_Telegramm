from app.ranked_ui import ladder_line, ranked_lines


def test_season_activity_only_compares_known_budgets_in_same_tier():
    seasons = [
        {"tier": 3, "used": 4, "limit": 8},
        {"tier": 3, "used": 0, "limit": 8},
        {"tier": 1, "used": 8, "limit": 8},
        {"tier": 3, "used": None, "limit": 8},
    ]
    assert any("4/16" in line for line in ranked_lines({"seasons": seasons}))
    assert ladder_line([{"tier": "Legend III"}, {"tier": "Legend II"}]).startswith(
        "Смена лиги: Legend III → Legend II"
    )


def test_unavailable_battlelog_and_inconsistent_season_budget():
    lines = ranked_lines({"available": {"battles": False}, "seasons": [{"used": 12, "limit": 8}]})
    assert any("недоступен" in line for line in lines)
    assert not any("12 из 8" in line for line in lines)
