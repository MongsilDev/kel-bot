import asyncio
from datetime import timedelta
from types import SimpleNamespace

import discord

from commands.ui import views
from commands.ui.views import DashboardView
from tests.test_multi_board import _noop, _snapshot


class _Response:
    def __init__(self, fail_code=None):
        self.sent = []
        self.fail_code = fail_code

    def is_done(self):
        return False

    async def send_message(self, **kwargs):
        if self.fail_code is not None:
            raise _not_found(self.fail_code)
        self.sent.append(kwargs)


def _not_found(code):
    return discord.NotFound(
        SimpleNamespace(status=404, reason="Not Found"),
        {"code": code, "message": "Unknown"},
    )


def _interaction(user_id, response):
    return SimpleNamespace(
        user=SimpleNamespace(id=user_id),
        response=response,
        created_at=discord.utils.utcnow() - timedelta(seconds=5),
    )


def _click(handler, interaction):
    view = DashboardView(_snapshot(), _noop, handler, _noop)
    asyncio.run(view._on_cancel(interaction))


def test_expired_interaction_skips_error_reply(caplog):
    async def handler(interaction):
        raise _not_found(10062)

    response = _Response(fail_code=10062)
    _click(handler, _interaction(9001, response))
    assert response.sent == []
    assert any("interaction 만료" in r.message for r in caplog.records)
    assert not any(r.levelname == "ERROR" for r in caplog.records)


def test_other_error_sends_error_reply():
    async def handler(interaction):
        raise RuntimeError("boom")

    response = _Response()
    _click(handler, _interaction(9002, response))
    assert len(response.sent) == 1
    assert response.sent[0]["ephemeral"] is True


def test_unknown_message_is_not_treated_as_expired():
    async def handler(interaction):
        raise _not_found(10008)

    response = _Response()
    _click(handler, _interaction(9003, response))
    assert len(response.sent) == 1
