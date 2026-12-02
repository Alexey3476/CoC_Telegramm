"""One-time announcements of real completed CoC wars.

The Telegram bot and private backend share /data via Home Assistant Supervisor.
War result delivery state is stored in the existing persistent bindings SQLite DB.
"""
from __future__ import annotations

import html
import random
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Sequence

from app.ui import parse_game_time
from app.clubhouse import draw_line


PHRASES: dict[str, tuple[str, ...]] = {
    "win": (
        "Штаб готов объяснить, что именно так всё и планировалось. Штаб врёт.",
        "Деревню отстроят. Скрин табло уже не удалить.",
        "Всем, кто смотрел последнюю атаку сквозь пальцы: можно открывать глаза.",
        "Протокол короткий: пришли, снесли, в чате написали «изи». Пульс на часах засекречен.",
        "Вышли на войну за звёздами. На этот раз даже принесли.",
        "Кто написал «лёгкая», пусть покажет, где у него на экране отпечатался палец.",
        "Разбор ошибок завтра. Сегодня у нас просмотр одних и тех же трёшек по шестому кругу.",
        "Сегодня можно честно ответить на «ну как там?» одним скрином.",
        "Сегодня повтор можно смотреть со звуком и без валидола.",
    ),
    "loss": (
        "Штаб посмотрел повтор. Потом ещё раз. Звёзд больше не стало.",
        "В графе «план Б» кто-то нарисовал ещё одного дракона.",
        "Первый раз смотрю повтор как аналитик. Второй — чтобы спокойно сказать «блядь» там, где не успел в прямом эфире.",
        "Сопернику — победу. Нам — право поставить повтор на паузу и сказать «вот тут».",
        "Я уже нашёл, что надо было сделать иначе. Жаль, кнопка «назад» только в меню.",
        "Можно было бы свалить на интернет. Увы, повтор грузится прекрасно.",
        "Протокол разбора: чай, повтор, пауза. Кто начинает со слова «очевидно», тот чай и ставит.",
        "Чёрт. У них тоже оказался план.",
    ),
    "draw": (
        "Даже проценты одинаковые. Кто-нибудь проверял, не воевали ли мы с зеркалом?",
        "Сверили звёзды. Сверили проценты. Дальше что, мериться остатком батарейки?",
        "Две армии, куча развалин. По документам ничего не произошло.",
        "Главный победитель — строители. Заказы с обеих сторон.",
        "Вот теперь фраза «мы ничем не хуже» подкреплена документами.",
        "Табло проверил дважды. Во второй раз стало только обиднее за потраченное время.",
        "Кому медаль? Давайте на цепочку с двух сторон карабины прицепим.",
        "Победную речь и разнос отменяем. Получился свободный вечер.",
    ),

}


DECIDERS = {
    "win_damage": (
        "Звёзды пересчитали и мы, и они. Хорошо, что кто-то всё-таки снёс тот лишний процент.",
        "Сегодня самая красивая часть табло — после запятой.",
        "Когда говорят «да нахрена добивать этот сарай», просто присылай этот счёт.",
        "Звёзды поровну. Строителей противника подвёл объём выполненных работ.",
    ),
    "loss_damage": (
        "По звёздам выдохнул. Потом дочитал строку с процентами. Зря выдохнул.",
        "Сегодня мы очень конкретно узнали, зачем в табло вторая строчка.",
        "Смотрел только на звёзды и был счастлив примерно полсекунды.",
        "На калькулятор жалоб нет. А вот настроение он мне испортил.",
    ),
    "win_one": (
        "Одна звезда. Вот теперь можно убрать руки с головы.",
        "Кто говорил «да что там эта одна звезда» — оставляем скрин на память.",
        "Победили ровно настолько, чтобы сопернику захотелось пересчитать.",
        "Запас — ровно одна звезда. Отметить это дело предлагаю с запасом побольше.",
    ),
    "loss_one": (
        "Одной, блядь. Пойду чай поставлю. Пока кипит — можно ещё раз пересчитать.",
        "Одной звезды не хватило. Уже знаю, какой повтор буду смотреть в три ночи.",
        "Проиграли в одну. Руки сами тянутся потыкать в табло, вдруг там ещё кнопка есть.",
        "Столько всего снесли, а в голове крутится только одна звезда.",
    ),
}


def war_identity(war: dict[str, Any]) -> str | None:
    """Same ID regardless of which team appears in API clan/opponent fields."""
    own, other = war.get("clan") or {}, war.get("opponent") or {}
    start = war.get("startTime")
    if not start or not own.get("tag") or not other.get("tag"):
        return None
    return "|".join((str(start), *sorted((str(own["tag"]), str(other["tag"])))))


def classify_result(war: dict[str, Any], clan_tag: str) -> str | None:
    if war.get("state") != "warEnded":
        return None
    own, opponent = war.get("clan") or {}, war.get("opponent") or {}
    if opponent.get("tag") == clan_tag:
        own, opponent = opponent, own
    if own.get("tag") != clan_tag:
        return None
    try:
        a, b = int(own["stars"]), int(opponent["stars"])
    except (KeyError, TypeError, ValueError):
        return None
    if a != b:
        return "win" if a > b else "loss"
    if own.get("destructionPercentage") is None or opponent.get("destructionPercentage") is None:
        return None  # Stars alone cannot settle a tie when damage differs.
    try:
        damage = float(own["destructionPercentage"]) - float(opponent["destructionPercentage"])
    except (TypeError, ValueError):
        return None
    if damage > 0.000001:
        return "win"
    if damage < -0.000001:
        return "loss"
    return "draw"


def format_result(war: dict[str, Any], clan_tag: str, *, rng: random.Random | None = None, memory: dict | None = None) -> str:
    result = classify_result(war, clan_tag)
    if result is None:
        raise ValueError("War has no verifiable completed result for this clan")
    clan, opponent = war["clan"], war["opponent"]
    if opponent.get("tag") == clan_tag:
        clan, opponent = opponent, clan
    header = {"win": "🏆 Победа!", "loss": "⚔️ Поражение", "draw": "🤝 Ничья"}[result]
    own_name = html.escape(str(clan.get("name") or "Наш клан"))
    other_name = html.escape(str(opponent.get("name") or "Соперник"))
    our_stars, their_stars = int(clan["stars"]), int(opponent["stars"])
    pool = result
    if result != "draw":
        if our_stars == their_stars:
            pool += "_damage"
        elif abs(our_stars - their_stars) == 1:
            pool += "_one"
    phrases = DECIDERS.get(pool, PHRASES[result])
    choice = draw_line(pool, phrases, memory, rng or random) if memory is not None else (rng or random).choice(phrases)

    def damage(side):
        value = side.get("destructionPercentage")
        if value is None:
            return "—"
        return f"{float(value):.2f}".rstrip("0").rstrip(".") + "%"
    return (
        f"<b>{header}</b>\n"
        f"🏰 {own_name} vs {other_name}\n"
        f"⭐ {our_stars} : {their_stars} · "
        f"💥 {damage(clan)} : {damage(opponent)}\n\n"
        f"{html.escape(choice)}"
    )


def recently_finished(war: dict[str, Any], now: datetime | None = None,
                      max_age: timedelta = timedelta(hours=12)) -> bool:
    """Avoid announcing old archived CWL rounds when updating an add-on."""
    now = now or datetime.now(timezone.utc)
    end = parse_game_time(war.get("endTime"))
    if end is None:
        return False
    elapsed = now - end
    return -timedelta(minutes=10) <= elapsed <= max_age


class WarAnnouncementStore:
    """Atomic at-most-once claim. First observation seeds history without spam.

    Reserving a message before Telegram send prevents duplicate congratulations
    after restarts. A rare network failure after the reservation may lose one
    message; exactly-once Telegram delivery is impossible without an API
    idempotency key.
    """

    def __init__(self, db_path: str):
        self.path = db_path
        self._lock = threading.Lock()
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(db_path, timeout=10) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS war_announcement_state (
                chat_id INTEGER PRIMARY KEY,
                initialized_at TEXT NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS war_announcements (
                chat_id INTEGER NOT NULL,
                war_id TEXT NOT NULL,
                reserved_at TEXT NOT NULL,
                PRIMARY KEY(chat_id, war_id)
            )""")

    def claim_new(self, chat_id: int, war_ids: Sequence[str]) -> list[str]:
        """Returns new IDs in order; first check marks all known IDs as seen."""
        ids = list(dict.fromkeys(war_ids))
        with self._lock, sqlite3.connect(self.path, timeout=10) as db:
            db.execute("BEGIN IMMEDIATE")
            first = db.execute(
                "SELECT 1 FROM war_announcement_state WHERE chat_id=?", (chat_id,),
            ).fetchone() is None
            timestamp = datetime.now(timezone.utc).isoformat()
            if first:
                db.execute("INSERT INTO war_announcement_state(chat_id, initialized_at) VALUES(?,?)",
                           (chat_id, timestamp))
            claimed = []
            for war_id in ids:
                inserted = db.execute(
                    "INSERT OR IGNORE INTO war_announcements(chat_id,war_id,reserved_at) VALUES(?,?,?)",
                    (chat_id, war_id, timestamp),
                )
                if inserted.rowcount and not first:
                    claimed.append(war_id)
            db.commit()
        return claimed
