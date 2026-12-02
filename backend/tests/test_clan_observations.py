from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from app.clan_observations import growth, battle_observations
from app.progress import ProgressStore


def test_growth_uses_real_samples_in_requested_window(tmp_path):
    store = ProgressStore(str(tmp_path / "progress.db"))
    now = datetime.now(timezone.utc)
    for days, tag, xp in [(31, "#A", 1), (6, "#A", 50), (3, "#B", 99), (0, "#A", 52)]:
        store.record({"tag": tag, "expLevel": xp}, now=now - timedelta(days=days))
    result = growth(store.path, ["#A", "#B"], 30)
    assert len(result) == 1
    assert result[0]["samples"] == 2 and result[0]["delta"] == {"expLevel": 2}


def test_battles_attribute_equal_th_hits_only_in_completed_own_wars():
    own = {
        "tag": "#CLAN",
        "members": [
            {
                "tag": "#A",
                "townhallLevel": 16,
                "attacks": [
                    {"defenderTag": "#B", "stars": 2},
                    {"defenderTag": "#C", "stars": 3},
                ],
            }
        ],
    }
    enemy = {
        "tag": "#ENEMY",
        "members": [
            {"tag": "#B", "townhallLevel": 16},
            {"tag": "#C", "townhallLevel": 12},
        ],
    }
    wars = [
        {"state": "warEnded", "opponent": own, "clan": enemy, "endTime": "day2"},
        {"state": "inWar", "clan": own, "opponent": enemy},
        {"state": "warEnded", "clan": enemy, "opponent": {"tag": "#OTHER"}},
    ]
    result = battle_observations(SimpleNamespace(completed=lambda n: wars), "#CLAN")
    assert (
        result["completedWars"] == 1 and result["recent"][0]["clan"]["tag"] == "#CLAN"
    )
    assert result["equalTHAttacks"] == {"#A": {"samples": 1, "averageStars": 2}}


def test_mode_and_th_filter_use_town_hall_at_the_battle():
    def war(mode, th, stars):
        own = {"tag": "#CLAN", "members": [{"tag": "#A", "townHallLevel": th,
               "attacks": [{"defenderTag": "#B", "stars": stars}]}]}
        enemy = {"tag": "#OTHER", "members": [{"tag": "#B", "townHallLevel": th,
                 "attacks": [{"defenderTag": "#A", "stars": stars}]}]}
        return {"_warKind": mode, "state": "warEnded", "clan": own, "opponent": enemy}

    history = SimpleNamespace(completed=lambda n: [war("war", 18, 1), war("war", 17, 3), war("cwl", 18, 3)])
    result = battle_observations(history, "#CLAN", "war", 18)
    assert result["mode"] == "war" and result["observedTH"] == 18
    assert result["equalTHAttacks"]["#A"] == {"samples": 1, "averageStars": 1}
    assert result["defense"]["#A"]["defenseIndex"] == 66.7
    assert result["defense"]["#A"]["equalTHAttacks"] == 1
