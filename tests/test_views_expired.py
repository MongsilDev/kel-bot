import asyncio
from datetime import timedelta
from types import SimpleNamespace

import discord
import pytest

from commands.ui.recruit_views import CloseConfirmView, RecruitCreateModal
from commands.ui.views import CancelConfirmView, DashboardView, PriorityAddModal
from models.recruit import Recruit
from tests.test_multi_board import _noop, _snapshot
from utils.time import now_kst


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


def _broken_confirm():
    async def on_confirm(interaction):
        raise RuntimeError("boom")

    recruit = Recruit("0a1b2c3d", "1", "2026-12-22T16:00:00+09:00", "2026-12-22T15:00:00+09:00")
    return CancelConfirmView("광주", on_confirm), CloseConfirmView(recruit, on_confirm)


@pytest.mark.parametrize("index", [0, 1])
def test_confirm_failure_is_reported(index, caplog):
    async def run():
        view = _broken_confirm()[index]
        interaction = _interaction(1, _Response())
        # discord.py가 버튼을 실행하고 예외를 on_error로 넘기는 경로
        interaction.data = {}
        view.confirm_button._refresh_state = lambda *a: None
        await view._scheduled_task(view.confirm_button, interaction)
        return interaction.response.sent

    assert len(asyncio.run(run())) == 1
    assert any(r.levelname == "ERROR" for r in caplog.records)


@pytest.mark.parametrize("index", [0, 1])
def test_confirm_closes_on_timeout(index):
    edits = []

    async def edit_original_response(**kwargs):
        edits.append(kwargs)

    async def run():
        view = _broken_confirm()[index]
        view.origin = SimpleNamespace(edit_original_response=edit_original_response)
        await view.on_timeout()

    asyncio.run(run())
    assert len(edits) == 1


def test_modal_failure_is_reported():
    async def submit(interaction, *args):
        raise RuntimeError("boom")

    async def run():
        interaction = _interaction(1, _Response())
        for modal in (PriorityAddModal(submit), RecruitCreateModal(submit, now_kst())):
            await modal.on_error(interaction, RuntimeError("boom"))
        return interaction.response.sent

    assert len(asyncio.run(run())) == 2
