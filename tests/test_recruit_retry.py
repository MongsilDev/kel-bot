"""모집 글, 시작 알림, 게시판이 실패와 재시작 뒤에도 이어지는지 확인."""
import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

import commands.recruit as recruit_module
import services.discord_service as service
from commands.recruit import RecruitController
from models.recruit import RecruitStatus, RecruitStore
from tests.fakes import FakeChannel, not_found, server_error
from utils.time import KST

NOW = datetime(2026, 12, 22, 15, 0, tzinfo=KST)
START = NOW + timedelta(hours=1)


@pytest.fixture
def env(tmp_path, monkeypatch):
    chan = FakeChannel()
    clock = SimpleNamespace(now=NOW)

    async def fetch(bot, channel_id):
        return chan

    for module in (service, recruit_module):
        monkeypatch.setattr(module, "fetch_text_channel", fetch)
    monkeypatch.setattr(recruit_module, "now_kst", lambda: clock.now)

    def boot():
        return RecruitController(object(), SimpleNamespace(data_dir=tmp_path, apply_channel_id=1))

    return SimpleNamespace(channel=chan, clock=clock, boot=boot, path=tmp_path / "recruits.json")


def _opened(env, ctrl, teams=2):
    recruit = ctrl.store.create(creator_id="1", start=START, now=NOW)
    for i in range(teams):
        ctrl.store.apply(recruit, region=f"지역{i}", applicant_id=str(i + 1), applicant_display="가", now=NOW)
    recruit.message_id = 50
    env.channel.messages[50] = "글"
    ctrl.store.save()
    return recruit


def _tick(ctrl):
    asyncio.run(RecruitController.tick.coro(ctrl))


def _notices(env):
    return [k for k in env.channel.sent if "nonce" in k]


def test_notice_is_retried_after_failure_and_restart(env):
    ctrl = env.boot()
    recruit = _opened(env, ctrl)
    env.clock.now = START
    env.channel.fail["send"] = [server_error()]
    _tick(ctrl)
    assert _notices(env) == []
    ctrl = env.boot()
    env.clock.now = START + timedelta(minutes=2)
    _tick(ctrl)
    _tick(ctrl)
    assert len(_notices(env)) == 1
    assert _notices(env)[0]["nonce"] == int(recruit.recruit_id, 16)
    assert _notices(env)[0]["allowed_mentions"].users is True


def test_notice_is_not_sent_after_grace(env):
    ctrl = env.boot()
    _opened(env, ctrl)
    env.clock.now = START + timedelta(minutes=16)
    _tick(ctrl)
    assert _notices(env) == []


def test_edit_failure_does_not_block_notice_and_is_retried(env):
    ctrl = env.boot()
    _opened(env, ctrl)
    env.clock.now = START
    env.channel.fail["edit"] = [server_error()]
    _tick(ctrl)
    assert len(_notices(env)) == 1 and env.channel.messages[50] == "글"
    _tick(ctrl)
    assert env.channel.messages[50] != "글"


def test_unknown_channel_keeps_recruit(env):
    ctrl = env.boot()
    recruit = _opened(env, ctrl)
    env.channel.fail["edit"] = [not_found(10003)]
    asyncio.run(ctrl._refresh_post(recruit))
    assert ctrl.store.get(recruit.recruit_id) is recruit


def test_boot_drops_recruit_whose_post_was_deleted(env):
    _opened(env, env.boot())
    del env.channel.messages[50]
    ctrl = env.boot()

    async def run():
        await ctrl.setup()
        ctrl.tick.cancel()

    ctrl.bot = SimpleNamespace(wait_until_ready=lambda: asyncio.sleep(0))
    asyncio.run(run())
    _tick(ctrl)
    assert ctrl.store.recruits == [] and RecruitStore.load(env.path).recruits == []


def _submit(ctrl):
    order = []

    async def defer():
        order.append("defer")

    async def send(**kwargs):
        order.append("followup")

    interaction = SimpleNamespace(
        user=SimpleNamespace(id=1), response=SimpleNamespace(defer=defer), followup=SimpleNamespace(send=send)
    )
    asyncio.run(ctrl._on_create(interaction, "2026-12-22", 16, 0))
    return order


def test_create_acknowledges_before_sending(env):
    ctrl = env.boot()
    assert _submit(ctrl) == ["defer"]
    recruit = ctrl.store.recruits[0]
    assert recruit.status is RecruitStatus.OPEN
    assert set(env.channel.messages) == {recruit.message_id, ctrl.board.message_id}


def test_create_failure_is_reported_and_not_kept(env):
    ctrl = env.boot()
    env.channel.fail["send"] = [server_error()]
    assert _submit(ctrl) == ["defer", "followup"]
    assert ctrl.store.recruits == []


def test_notice_is_cleaned_up_after_post_was_deleted(env):
    ctrl = env.boot()
    _opened(env, ctrl)
    env.clock.now = START
    _tick(ctrl)
    notice_id = ctrl.store.recruits[0].notice_message_id
    del env.channel.messages[50]
    ctrl = env.boot()
    ctrl._stale_posts.add(ctrl.store.recruits[0].recruit_id)
    _tick(ctrl)
    assert notice_id in env.channel.messages
    env.clock.now = START + timedelta(hours=4)
    _tick(ctrl)
    assert notice_id not in env.channel.messages and ctrl.store.recruits == []
