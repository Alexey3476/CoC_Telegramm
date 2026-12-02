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
        "_warKind": "cwl",
        "clan": {"members": [member("p", 16), member("q", 16), member("r", 15)]},
        "opponent": {
            "members": [
                member("a", 16, [(1, "p", 1), (4, "p", 3)]),
                member("b", 16, [(2, "q", 2), (3, "r", 3)]),
            ]
        },
    }
    result = matchup_report([war], "p")
    assert result["defense"] == {"observed": 1, "matched": 1, "peerHits": 1, "starsAbovePeers": 1}
    assert result["attack"]["starsAbovePeers"] is None
    del war["_warKind"]
    assert matchup_report([war], "p")["defense"]["matched"] == 0
    war["_warTag"] = "#CWL"
    del war["opponent"]["members"][0]["attacks"][0]["order"]
    assert matchup_report([war], "p")["defense"]["matched"] == 0


def test_season_replay_partial_and_restart(tmp_path):
    from app.progress import ProgressStore

    path = str(tmp_path / "existing.sqlite")
    store = ProgressStore(path)
    store.seasons("#P", [{"id": 42, "place": 5}])
    store.seasons("#P", [{"id": 42, "place": None, "used": 4}])
    assert ProgressStore(path).seasons("#P", []) == [{"id": 42, "place": 5, "used": 4}]
    assert store.seasons("#Q", []) == []


def test_group_is_a_separate_source_and_requires_matching_member():
    group = {
        "members": [{"playerTag": "#Q"}],
        "defenseLogs": [{"stars": 2}, {"stars": 3}],
    }
    assert not summarize({"tag": "#P"}, {}, {}, group)["groupRates"]
    result = summarize({"tag": "#Q"}, {}, {}, group)
    assert result["groupRates"]["holds"]["successes"] == 1
    assert result["groupRates"]["holds"]["trials"] == 2
    assert not result["modes"]


def test_ranked_sources_cached_and_independent():
    import asyncio
    import httpx
    from app.cache import TTLCache
    from app.ranked import ranked_report

    async def run():
        paths = []

        def upstream(request):
            paths.append(request.url.path)
            if request.url.path.endswith("battlelog"):
                return httpx.Response(403)
            if request.url.path.endswith("leaguehistory"):
                return httpx.Response(
                    200, json={"items": [{"leagueSeasonId": 42, "maxBattles": 8}]}
                )
            assert request.url.params["playerTag"] == "#P0"
            return httpx.Response(
                200, json={"members": [{"playerTag": "#P0", "leagueTrophies": 7}]}
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            cache = TTLCache()
            profile = {
                "tag": "#P0",
                "currentLeagueGroupTag": "#GROUP",
                "currentLeagueSeasonId": 42,
            }
            for _ in range(2):
                result = await ranked_report(client, cache, profile)
                assert result["groupTrophies"] == 7
                assert (
                    not result["available"]["battles"]
                    and result["available"]["history"]
                )
            assert paths.count("/v1/players/#P0/leaguehistory") == 1

    asyncio.run(run())


def test_invalid_progress_window_is_rejected_before_upstream_calls():
    from fastapi.testclient import TestClient
    from app.main import app

    assert TestClient(app).get("/progress/%23P0?days=8").status_code == 422


def test_validation_holds_out_entire_war_and_excludes_players_other_hits():
    def war(hits):
        attackers, defenders = [], []
        for i, (attacker, defender, th, stars) in enumerate(hits, 1):
            attackers.append({"tag": attacker, "townhallLevel": th, "attacks": [
                {"defenderTag": defender, "order": i, "stars": stars}]})
            defenders.append({"tag": defender, "townhallLevel": 16})
        return {"_warKind": "war", "state": "warEnded", "clan": {"members": attackers},
                "opponent": {"members": defenders}}
    first = war([("p", "x", 16, 3), ("q", "y", 16, 0), ("d", "z", 17, 3)])
    second = war([("p", "x", 16, 0), ("q", "y", 16, 3), ("d", "z", 17, 0)])
    single = matchup_report([first], "p")["attack"]
    assert "validation" not in single
    result = matchup_report([first, second], "p")["attack"]["validation"]
    assert result == {"hits": 2, "wars": 2, "matchupMAE": 0.0, "formatMAE": 1.5}
    assert matchup_report([second, first], "p")["attack"]["validation"] == result
    second["_warKind"] = "cwl"
    assert "validation" not in matchup_report([first, second], "p")["attack"]
