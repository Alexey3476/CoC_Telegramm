import asyncio

import httpx
from fastapi import FastAPI

from app.cache import TTLCache
from app.cwl_planner import SIZE, build_plan, estimate, lineup, player, strongest
from app.cwl_planner_routes import router
from app.settings import settings

ALPHABET = "0289PYLQGRJCUV"
CLAN = "#PPP"
ENEMY = "#QQQ"
WAR = "#YYY"


def members(town_halls, prefix):
    return [{"tag": f"#{prefix}{ALPHABET[i // len(ALPHABET)]}{ALPHABET[i % len(ALPHABET)]}",
             "name": f"Player {prefix}{i}", "townHallLevel": th} for i, th in enumerate(town_halls)]


def group_for(own, enemies, *, first_war=WAR):
    return {"season": "2026-12", "seasonId": "season:2026-12", "state": "preparation",
            "clans": [{"tag": CLAN, "name": "Clan", "members": own}, *enemies],
            "registeredMembers": own,
            "rounds": [{"warTags": [first_war]}, *[{"warTags": ["#0"]}] * 6]}


def clan(members_, *, tag=ENEMY):
    return {"tag": tag, "name": "Enemy", "members": members_}


def war(own, enemy, *, phase="preparation", number=1, **fields):
    return {"_warTag": WAR, "_round": number, "state": phase, "teamSize": 15, "attacksPerMember": 1,
            "startTime": f"202612{number:02}T000000.000Z", "clan": clan(own, tag=CLAN), "opponent": clan(enemy), **fields}


def plan(group, wars=(), *, profiles=None, history=(), public=None, readiness=None, instructions=None):
    return build_plan(group, list(wars), CLAN, profiles or {}, list(history), public or {}, readiness or {}, instructions or {})


def test_eight_clans_seven_rounds_and_pessimistic_then_published_enemy():
    own = members([18, 17] + [16] * 16, "P")
    rivals = members([12] * 8 + [18, 17] + [13] * 14, "Q")
    other_clans = [clan(members([14] * 15, tag), tag="#C" + tag) for tag in "0289PY"]
    group = group_for(own, [clan(rivals), *other_clans])
    before = plan(group, [war(own[:15], [])])
    actual = plan(group, [war(own[:15], rivals[:15])])
    assert len(before["standings"]) == 8
    assert len(before["rounds"]) == 7 and before["totalSlots"] == 105
    assert before["usedOrPlannedSlots"] == 105
    assert before["projectedPlace"] is not None
    first = before["rounds"][0]
    assert first["confirmedSchedule"] and first["mutable"]
    assert first["enemySource"] == "registered"
    assert sum(first["enemyTownHalls"].values()) == 15
    assert first["enemyTownHalls"] == {18: 1, 17: 1, 13: 13}
    assert actual["rounds"][0]["enemySource"] == "confirmed"
    assert {p["tag"] for p in actual["rounds"][0]["enemyLineup"]} == {p["tag"] for p in rivals[:15]}
    assert first["expectedStars"] != actual["rounds"][0]["expectedStars"]
    assert not before["rounds"][1]["confirmedSchedule"]
    assert before == plan({**group, "clans": list(reversed(group["clans"]))}, [war(own[:15], [])])


def test_registration_limits_scenario_fallback_and_unsupported_size():
    own = members([17] * 13, "P")
    rejected = members([19] * 5, "L")
    group = group_for(own, [clan([])])
    rival = members([18, 17, 15, 15], "Q")
    snapshot = plan(group, [war(own, [])], public={ENEMY: rival},
                    profiles={p["tag"]: p for p in rejected},
                    instructions={1: {rejected[0]["tag"]: "required"}})
    first = snapshot["rounds"][0]
    assert {p["tag"] for p in first["lineup"]} == {p["tag"] for p in own}
    assert first["blockedRequired"] == [rejected[0]["tag"]]
    assert first["enemySource"] == "public_clan" and first["enemyUnknown"] == 11
    assert first["risk"] == "incomplete"
    assert plan(group, [war(own, [])])["rounds"][0]["enemySource"] == "unavailable"
    assert plan(group, [war(own, [], teamSize=30)])["status"] == "unsupported_size"
    partial = plan(group_for([], [clan([])]), [war(own, [])])
    assert not partial["registrationKnown"] and len(partial["rounds"][0]["lineup"]) == 13


def test_rotation_preserves_top_targets_and_skips_a_strong_opponent():
    own_members = members([18, 17] + [16] * 13 + [15] * 5, "P")
    own = [player(p, {}, {}) for p in own_members]
    strong_enemies = [player(p, {}, {}, enemy=True) for p in members([18] * 15, "J")]
    weak_enemies = [player(p, {}, {}, enemy=True) for p in members([18, 17] + [12] * 13, "Q")]
    threshold = own[-1].tag
    progress = {p.tag: 8 for p in own}
    progress[threshold] = 6
    baseline = estimate(strongest(own)[:SIZE], weak_enemies)
    rotated, model, why = lineup(own, weak_enemies, set(), set(), progress, {})
    assert len(rotated) == 15 and why[threshold] == "rotation"
    assert {p.tag for p in own[:2]} <= set(why)
    assert model[0] >= baseline[0] - 0.7 and model[0] > model[1] + 3
    assert progress[threshold] + model[2][threshold] >= 8
    assert threshold not in lineup(own, strong_enemies, set(), set(), progress, {})[2]


def test_round_decisions_and_live_stars_do_not_cross_round_or_season():
    own = members([16] * 19, "P")
    rivals = members([18] * 15, "Q")
    current = [{**own[0], "attacks": [{"defenderTag": rivals[0]["tag"], "stars": 2}]}, *own[1:15]]
    other = clan(members([16] * 15, "G"), tag="#GGG")
    ready_out, excluded, required, preferred = (p["tag"] for p in own[13:17])
    group = group_for(own, [clan(rivals), other])
    rules = {2: {excluded: "out", required: "required", preferred: "preferred"}}
    result = plan(group, [war(current, rivals, phase="inWar")], readiness={2: {ready_out: "out"}},
                  instructions=rules, history=[war(current, rivals, phase="warEnded", number=7)])
    first, second = result["rounds"][:2]
    tags = {p["tag"]: p["reason"] for p in second["lineup"]}
    assert result["nextRound"] == 2 and not first["mutable"]
    assert {p["tag"] for p in first["lineup"]} == {p["tag"] for p in current}
    assert ready_out not in tags and excluded not in tags
    assert tags[required] == "required" and tags[preferred] == "preferred"
    reward = next(p for p in result["rewards"] if p["tag"] == own[0]["tag"])
    assert (reward["stars"], reward["starsToEight"], reward["playedRounds"]) == (2, 6, 1)


def test_six_clan_group_has_five_rounds():
    own = members([16] * 15, "P")
    enemies = [clan(members([16] * 15, tag), tag="#C" + tag) for tag in "0289Y"]
    result = plan(group_for(own, enemies))
    assert len(result["rounds"]) == 5 and result["totalSlots"] == 75


def test_planner_http_cwl_routes_and_overrides(monkeypatch):
    own = members([16] * 17, "P")
    rivals = members([15] * 16, "Q")
    group = group_for(own, [clan(rivals)])
    requests = []

    def coc_api(request):
        path = request.url.path
        requests.append(path)
        if path.endswith("/leaguegroup"):
            return httpx.Response(200, json=group)
        if path.endswith(f"/wars/{WAR}"):
            return httpx.Response(200, json=war(own[:15], []))
        if path.startswith("/players/"):
            return httpx.Response(200, json={"warPreference": "in"})
        return httpx.Response(404)

    async def scenario():
        app = FastAPI()
        app.include_router(router)
        app.state.redis = TTLCache()
        app.state.history = None
        async with httpx.AsyncClient(transport=httpx.MockTransport(coc_api)) as app.state.http_client:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://local") as client:
                path = "/cwl/planner"
                baseline = (await client.get(path)).json()
                number = baseline["nextRound"]
                revision = {"season": "season:2026-12", "instructions": {str(number): {own[0]["tag"]: "out"}}}
                changed = (await client.post(path + "/evaluate", json=revision)).json()
                assert baseline["status"] == "ok" and changed["status"] == "ok"
                assert own[0]["tag"] not in {p["tag"] for p in changed["rounds"][0]["lineup"]}
                assert baseline == (await client.get(path)).json()
                response = await client.post(path + "/evaluate", json={**revision, "season": "season:2026-11"})
                assert response.status_code == 409
                response = await client.post(path + "/evaluate", json={"instructions": {"99": {own[0]["tag"]: "out"}}})
                assert response.status_code == 422
        assert requests.count(f"/clans/{CLAN}/currentwar/leaguegroup") == 1
        assert requests.count(f"/clanwarleagues/wars/{WAR}") == 1

    monkeypatch.setattr(settings, "coc_api_base", "https://coc.invalid")
    monkeypatch.setattr(settings, "coc_clan_tag", CLAN)
    asyncio.run(scenario())
