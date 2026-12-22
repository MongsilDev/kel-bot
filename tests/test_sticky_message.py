"""StickyMessage의 재전송, 재시도, 겹친 갱신"""
import asyncio

import pytest

import services.discord_service as service
from services.discord_service import FailureStreak, StickyMessage, load_message_id, save_message_id
from tests.fakes import FakeChannel, server_error


@pytest.fixture
def channel(monkeypatch):
    chan = FakeChannel()

    async def fetch(bot, channel_id):
        return chan

    monkeypatch.setattr(service, "fetch_text_channel", fetch)
    return chan


def _sticky(tmp_path, build=lambda: "v"):
    return StickyMessage(object(), 1, tmp_path / "m.json", build, "대시보드")


def test_resend_replaces_message(tmp_path, channel):
    sticky = _sticky(tmp_path)
    asyncio.run(sticky.refresh())
    first = sticky.message_id
    asyncio.run(sticky.resend())
    assert list(channel.messages) == [sticky.message_id] and sticky.message_id != first
    assert load_message_id(tmp_path / "m.json") == sticky.message_id
    assert channel.sent[-1]["allowed_mentions"].everyone is False
    assert channel.sent[-1]["allowed_mentions"].users is False


def test_failed_resend_keeps_old_message_current_and_retries_once(tmp_path, channel):
    state = ["전날"]
    sticky = _sticky(tmp_path, lambda: state[0])
    asyncio.run(sticky.refresh())
    old = sticky.message_id
    state[0] = "오늘"
    channel.fail["send"] = [server_error()]
    asyncio.run(sticky.resend())
    assert channel.messages == {old: "오늘"}
    asyncio.run(sticky.retry())
    assert channel.messages == {sticky.message_id: "오늘"} and sticky.message_id != old
    sent = len(channel.sent)
    asyncio.run(sticky.retry())
    assert len(channel.sent) == sent


def test_failed_delete_is_retried_without_resending(tmp_path, channel):
    sticky = _sticky(tmp_path)
    asyncio.run(sticky.refresh())
    channel.fail["delete"] = [server_error()]
    asyncio.run(sticky.resend())
    assert len(channel.messages) == 2
    asyncio.run(sticky.retry())
    assert list(channel.messages) == [sticky.message_id] and len(channel.sent) == 2


def test_temporary_error_at_boot_does_not_duplicate(tmp_path, channel):
    channel.messages[7] = "v"
    save_message_id(tmp_path / "m.json", 7)
    sticky = _sticky(tmp_path)
    channel.fail["edit"] = [server_error()]
    asyncio.run(sticky.refresh())
    asyncio.run(sticky.retry())
    assert channel.sent == [] and sticky.message_id == 7


def test_deleted_message_is_sent_again_on_retry(tmp_path, channel):
    sticky = _sticky(tmp_path)
    asyncio.run(sticky.refresh())
    channel.messages.clear()
    sticky.mark_deleted(2, {sticky.message_id})
    assert sticky.message_id is not None
    sticky.mark_deleted(1, {sticky.message_id})
    asyncio.run(sticky.retry())
    assert list(channel.messages) == [sticky.message_id]


def test_concurrent_requests_end_with_one_current_message(tmp_path, channel):
    state = [0]
    sticky = _sticky(tmp_path, lambda: state[0])

    async def run():
        await sticky.refresh()

        async def change():
            await asyncio.sleep(0)

        channel.before_edit = change

        async def click():
            state[0] += 1
            await sticky.refresh()

        await asyncio.gather(*(click() for _ in range(10)), sticky.resend(), click())

    asyncio.run(run())
    assert channel.messages == {sticky.message_id: 11}


def test_repeated_failure_alerts_once(caplog):
    streak = FailureStreak("대시보드 갱신")
    for _ in range(8):
        streak.failed()
    assert [r.levelname for r in caplog.records].count("ERROR") == 1
    streak.succeeded()
    assert streak.count == 0
