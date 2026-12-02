import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import bot as handlers
from app.clubhouse import GUIDE, LINES, draw_line, topic_for


@pytest.mark.parametrize(
    ("text", "topic"),
    [
        ("Отбились в защите?", "defense"),
        ("Как там Лига войн?", "cwl"),
        ("В атаке опять 99 %", "clock"),
        ("Я в Legend III", "ladder"),
        ("Столица на выходных?", "capital"),
        ("Свободен строитель", "growth"),
        ("Спасибо!", "thanks"),
        ("Интернет отвалился", "disconnect"),
    ],
)
def test_read_game_context(text, topic):
    assert topic_for(text) == topic


def test_every_phrase_before_repeat_and_separate_decks():
    import random

    memory, rng = {}, random.Random(21)
    for topic, lines in LINES.items():
        first = [draw_line(topic, lines, memory, rng) for _ in lines]
        assert set(first) == set(lines) and len(set(first)) == len(lines)
        assert draw_line(topic, lines, memory, rng) != first[-1]


def test_only_exact_mentions_dispatch_and_local_answers_never_need_ai(monkeypatch):
    chat = SimpleNamespace(type="supergroup", id=-100)
    ctx = SimpleNamespace(bot=SimpleNamespace(username="war_bot", id=7), chat_data={})
    message = SimpleNamespace(
        text="@war_bot_extra защита", reply_text=AsyncMock(), reply_to_message=None
    )
    update = SimpleNamespace(message=message, effective_chat=chat)
    ai = AsyncMock(return_value="Ответ")
    war = AsyncMock()
    monkeypatch.setattr(handlers, "generated_clubhouse_reply", ai)
    monkeypatch.setattr(handlers, "war", war)
    monkeypatch.setattr(handlers.settings, "clan_group_id", -100)

    async def conversation():
        await handlers.ai_reply_handler(update, ctx)
        message.reply_text.assert_not_awaited()
        message.text = "@WAR_BOT как защита?"
        await handlers.ai_reply_handler(update, ctx)
        assert GUIDE["defense"] in message.reply_text.await_args.args[0]
        message.text = "@war_bot какой счёт?"
        await handlers.ai_reply_handler(update, ctx)
        war.assert_awaited_once()
        ai.assert_not_awaited()
        message.reply_to_message = SimpleNamespace(from_user=SimpleNamespace(id=7))
        message.text = "расскажи про слонов"
        await handlers.ai_reply_handler(update, ctx)
        ai.assert_awaited_once_with(message.text)

    asyncio.run(conversation())


def test_provider_failure_uses_next_configured_provider(monkeypatch):
    import httpx

    requests = []

    def handler(request):
        requests.append(request.url.host)
        if request.url.host == "api.groq.com":
            return httpx.Response(429)
        return httpx.Response(
            200, json={"choices": [{"message": {"content": " Готово "}}]}
        )

    client = httpx.AsyncClient
    monkeypatch.setattr(
        handlers.httpx,
        "AsyncClient",
        lambda **kw: client(transport=httpx.MockTransport(handler), **kw),
    )
    monkeypatch.setenv("GROQ_API_KEY", "fixture")
    monkeypatch.setenv("OPENAI_API_KEY", "fixture")
    assert asyncio.run(handlers.generated_clubhouse_reply("Кто здесь?")) == "Готово"
    assert requests == ["api.groq.com", "api.openai.com"]
