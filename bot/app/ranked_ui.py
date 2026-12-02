def ranked_lines(report):
    """Plain text suitable for both Telegram interfaces."""
    if not report:
        return []
    lines = [str(report.get("tier") or "Рейтинговые бои")]
    modes = dict(report.get("modes", {}))
    if report.get("groupRates"):
        modes["group"] = report["groupRates"]
    for mode, metrics in modes.items():
        label = {"legend": "Легенда", "ranked": "Турнир", "group": "Текущая группа"}[
            mode
        ]
        for key, title in (("triples", "тройки"), ("holds", "защиты без тройки")):
            metric = metrics.get(key)
            if metric:
                lo, hi = metric["interval"]
                lines.append(
                    f"{label} · {title}: {metric['successes']}/{metric['trials']} (95%: {lo}–{hi}%)"
                )
    seasons = report.get("seasons") or []
    if seasons:
        last = seasons[0]
        if last.get("place"):
            lines.append(f"Последний сезон в истории: место {last['place']}")
        if last.get("limit") and last.get("used") is not None and 0 <= last["used"] <= last["limit"]:
            lines.append(f"Атак в том сезоне: {last['used']} из {last['limit']}")
        comparable = [
            s
            for s in seasons
            if last.get("tier") is not None
            and s.get("tier") == last["tier"]
            and type(s.get("used")) is int
            and type(s.get("limit")) is int
            and 0 <= s["used"] <= s["limit"]
            and s["limit"] > 0
        ]
        if len(comparable) > 1:
            used = sum(s["used"] for s in comparable)
            possible = sum(s["limit"] for s in comparable)
            lines.append(
                f"Та же лига · {len(comparable)} сез.: использовано {used}/{possible} атак."
            )
    if report.get("groupTrophies") is not None:
        lines.append(f"Кубки текущей группы: {report['groupTrophies']}")
    if report.get("legendRank"):
        lines.append(f"Место в текущем сезоне Legend: {report['legendRank']}")
    if not modes:
        if report.get("available", {}).get("battles") is False:
            lines.append("Журнал боёв сейчас недоступен.")
        else:
            lines.append("Нет наблюдаемых рейтинговых боёв.")
    for role, label in (("attack", "Атака"), ("defense", "Защита")):
        comparison = report.get("war", {}).get(role, {})
        delta = comparison.get("starsAbovePeers")
        if delta is not None:
            lines.append(
                f"КВ · {label}: {delta:+.1f} ★ к среднему при тех же TH. Первых ударов: {comparison['matched']}, в сравнении: {comparison['peerHits']}"
            )
        validation = comparison.get("validation")
        if validation:
            lines.append(f"{label} · проверка на {validation['hits']} ударах (войн: {validation['wars']}). "
                         f"Средняя ошибка по паре TH: {validation['matchupMAE']:.2f} ★, "
                         f"без учёта TH: {validation['formatMAE']:.2f} ★. Меньше — точнее.")
    return lines


def ladder_line(days):
    if not days:
        return None
    latest = days[-1]["tier"]
    seen = sum(row["tier"] == latest for row in days)
    prior = next((row for row in reversed(days) if row["tier"] != latest), None)
    if prior:
        return (
            f"Смена лиги: {prior['tier']} → {latest}. В текущей: {seen} дн. наблюдений."
        )
    return f"{latest}: {seen} дн. наблюдений в этой лиге."


def ranked_summary(report):
    """Use one named source per direction, preferring the player's current tournament."""
    if not report:
        return []
    modes = report.get("modes") or {}
    sources = (("Группа", report.get("groupRates") or {}),
               ("Журнал Legend", modes.get("legend") or {}),
               ("Журнал турнира", modes.get("ranked") or {}))
    lines = []
    for key, label in (("holds", "защита без тройки"), ("triples", "атака на три звезды")):
        for source, rates in sources:
            metric = rates.get(key)
            if metric:
                lines.append(f"{source} · {label}: {metric['successes']}/{metric['trials']}.")
                break
    if not lines:
        if report.get("available", {}).get("battles") is False:
            lines.append("Журнал боёв сейчас недоступен.")
        else:
            lines.append("В доступном журнале пока нет рейтинговых атак и защит.")
    seasons = report.get("seasons") or []
    if seasons:
        last = seasons[0]
        used, limit = last.get("used"), last.get("limit")
        if type(used) is int and type(limit) is int and 0 <= used <= limit and limit > 0:
            lines.append(f"Последний турнир · использовано {used}/{limit} атак.")
    return lines
