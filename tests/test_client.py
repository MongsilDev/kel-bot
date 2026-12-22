"""KelBot의 메시지 처리."""
import asyncio
from types import SimpleNamespace

from bot.client import KelBot


def test_text_command_is_never_processed(monkeypatch):
    bot = KelBot(SimpleNamespace(mode="board"))

    async def fail(message):
        raise AssertionError("텍스트 명령 처리")

    monkeypatch.setattr(bot, "process_commands", fail)
    asyncio.run(bot.on_message(SimpleNamespace(content="!kel_unused_x", author=SimpleNamespace(bot=False))))
