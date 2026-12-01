from app.ranked import summarize
from app.matchups import matchup_report


def test_modes_missing_and_season_budget():
    hits = [
        {"battleType": kind, "stars": stars, "attack": False}
        for kind, stars in [
            ("ranked", 2),
            ("legend", 3),
            ("homeVillage", 0),
            ("ranked", None),
        ]
    ]
    result = summarize(
        {"tag": "#P"},
        {"items": hits},
        {
            "items": [
                {
                    "leagueSeasonId": 2,
                    "attackWins": 2,
                    "attackLosses": 1,
                    "maxBattles": 8,
                }
            ]
        },
        {},
    )
    assert result["modes"]["ranked"]["holds"] == {
        "successes": 1,
        "trials": 1,
        "interval": [21, 100],
    }
    assert result["modes"]["legend"]["holds"]["successes"] == 0
    assert result["modes"]["legend"]["triples"] is None
    assert result["seasons"][0]["used"] == 3
    assert result["groupTrophies"] is None


def test_first_hits_and_leave_player_out():
    def member(tag, th, hits=()):
        return {
            "tag": tag,
            "townhallLevel": th,
            "attacks": [
                {"order": i, "defenderTag": target, "stars": stars}
                for i, target, stars in hits
            ],
        }

    war = {
        "state": "warEnded",
        "clan": {"members": [member("p", 16), member("q", 16), member("r", 15)]},
        "opponent": {
            "members": [
                member("a", 16, [(1, "p", 1), (4, "p", 3)]),
                member("b", 16, [(2, "q", 2), (3, "r", 3)]),
            ]
        },
    }
    result = matchup_report([war], "p")
    assert result["defense"] == {"observed": 1, "matched": 1, "starsAbovePeers": 1}
    assert result["attack"]["starsAbovePeers"] is None


def test_season_replay_partial_and_restart(tmp_path):
    from app.progress import ProgressStore

    path = str(tmp_path / "existing.sqlite")
    store = ProgressStore(path)
    store.seasons("#P", [{"id": 42, "place": 5}])
    store.seasons("#P", [{"id": 42, "place": None, "used": 4}])
    assert ProgressStore(path).seasons("#P", []) == [{"id": 42, "place": 5, "used": 4}]
    assert store.seasons("#Q", []) == []
