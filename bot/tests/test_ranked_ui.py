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


def test_summary_uses_single_named_source_per_direction_and_details_remain_accessible():
    from app.profile_ui import progress_text, progress_keyboard
    rate = {"successes": 2, "trials": 3, "interval": [21, 94]}
    data = {"ranked": {"tier":"Legend II", "groupRates":{"holds":rate},
                       "modes":{"legend":{"holds":rate, "triples":rate}}}}
    summary = progress_text(data, "<Lex>", 7)
    assert summary.count("защита без тройки") == 1 and "2/3" in summary and "95%" not in summary
    details = progress_text(data, "<Lex>", 7, details=True)
    assert "Уилсона" in details and "&lt;Lex&gt;" in details
    assert "growth:view:details" in str(progress_keyboard([],0,7))
    assert "growth:days" not in str(progress_keyboard([],0,7,details=True))
