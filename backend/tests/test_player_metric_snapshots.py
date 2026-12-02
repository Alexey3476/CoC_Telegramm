from datetime import datetime, timezone

from app.player_metrics import build_metric_snapshots
from app.progress import ProgressStore
from app.selection import SelectionStore


TAG, CLAN, TARGET = "#L", "#P", "#Q"


def moment(year, month, day, hour=0):
    return datetime(year, month, day, hour, tzinfo=timezone.utc)


def war(stars, allowed):
    return {"state": "warEnded", "attacksPerMember": allowed,
            "clan": {"tag": CLAN, "members": [{"tag": TAG, "townhallLevel": 17,
                                               "attacks": [{"defenderTag": TARGET, "stars": stars}]}]},
            "opponent": {"tag": "#Y", "members": [{"tag": TARGET, "townhallLevel": 17,
                                                   "attacks": [{"defenderTag": TAG, "stars": 2}]}]}}


def test_daily_snapshots_coexist_with_observations_and_compare_modes(tmp_path):
    path = str(tmp_path / "player_progress.db")
    store = ProgressStore(path)
    policy = SelectionStore(str(tmp_path / "selection.db"))
    profile = {"tag": TAG, "townHallLevel": 17, "defenseWins": 13,
               "heroes": [{"name": "Archer Queen", "level": 80, "maxLevel": 100}]}
    roster = [{"tag": TAG, "townHallLevel": 17, "donations": 100}]
    old = build_metric_snapshots(CLAN, roster, [profile], {"war": [war(2, 2)], "cwl": []}, policy)
    assert old[TAG]["war"]["discipline"] == 50
    assert old[TAG]["war"]["attackQuality"] == 66.7
    assert old[TAG]["war"]["defense"] == 33.3
    assert old[TAG]["cwl"]["attackQuality"] is None
    assert old[TAG]["war"]["confidence"] == "low"
    assert old[TAG]["war"]["sample"]["knownTargets"] == 1
    earlier = moment(2026, 11, 12)
    store.record(profile, moment(2026, 11, 1))
    store.record_metrics(old, earlier)
    recent = moment(2026, 12, 1)
    new = build_metric_snapshots(CLAN, roster, [profile], {"war": [war(3, 2)], "cwl": [war(2, 1)]}, policy)
    store.record_metrics(new, recent)
    # A late, partial poll never overwrites a complete rating from the same UTC day.
    incomplete = {TAG: {**new[TAG], "war": {**new[TAG]["war"], "rank": None}}}
    store.record_metrics(incomplete, moment(2026, 12, 1, 23))
    store.record(profile, recent)
    store = ProgressStore(path)
    end = moment(2026, 12, 2)
    assert len(store.timeline(TAG, days=0, now=end)["series"]) == 2
    assert len(store.timeline(TAG, days=7, now=end)["metricSeries"]) == 1
    month = store.timeline(TAG, days=30, now=end)
    assert month["metricComparisonDay"] == "2026-11-12"
    assert month["metricChanges"]["war"]["attackQuality"]["delta"] == 33.3
    assert "attackQuality" not in month["metricChanges"].get("cwl", {})
    assert month["metricSeries"][-1]["metrics"]["war"]["rank"] == 1
    assert month["metricSeries"][-1]["metrics"]["cwl"]["attackQuality"] == 66.7
