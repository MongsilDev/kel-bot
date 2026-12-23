import asyncio
from datetime import datetime
from types import SimpleNamespace

import pytest

from commands.ui.recruit_views import (
    build_board_view,
    build_own_recruit_view,
    build_recruit_view,
    build_start_notice,
)
from models.application import ApplicationError
from models.recruit import (
    CLEANUP_AFTER_CANCEL,
    CLEANUP_AFTER_START,
    MAX_OPEN,
    RecruitStatus,
    RecruitStore,
    TEAM_SLOTS,
    day_choices,
    make_start,
)
from utils.time import KST

NOW = datetime(2026, 12, 18, 20, 0, tzinfo=KST)


def test_make_start():
    assert make_start("2026-12-18", 21, 30, NOW) == datetime(2026, 12, 18, 21, 30, tzinfo=KST)
    assert make_start("2026-12-25", 19, 0, NOW) == datetime(2026, 12, 25, 19, 0, tzinfo=KST)


@pytest.mark.parametrize("day,hour,minute", [("2026-12-18", 20, 0), ("2026-12-18", 19, 50), ("2026-12-25", 20, 10)])
def test_make_start_rejects(day, hour, minute):
    with pytest.raises(ApplicationError):
        make_start(day, hour, minute, NOW)


def test_day_choices_start_today():
    days = day_choices(datetime(2026, 12, 31, 23, 0, tzinfo=KST))
    assert len(days) == 7
    assert days[0].isoformat() == "2026-12-31" and days[1].isoformat() == "2027-01-01"


def _store(tmp_path):
    return RecruitStore.load(tmp_path / "recruits.json")


REGIONS = ["서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종", "수원", "춘천"]


def _create(store, creator="1", hour=21):
    return store.create(creator_id=creator, start=NOW.replace(hour=hour), now=NOW)


def _apply(store, recruit, uid, region, now=NOW):
    return store.apply(recruit, region=region, applicant_id=uid, applicant_display=f"{region}) n{uid}", now=now)


def test_create_limits(tmp_path):
    store = _store(tmp_path)
    _create(store, creator="1")
    with pytest.raises(ApplicationError):
        _create(store, creator="1")
    for i in range(2, MAX_OPEN + 1):
        _create(store, creator=str(i))
    with pytest.raises(ApplicationError):
        _create(store, creator="99")


def test_apply_waitlist_and_promotion(tmp_path):
    store = _store(tmp_path)
    r = _create(store)
    for i, region in enumerate(REGIONS[: TEAM_SLOTS + 1]):
        _apply(store, r, str(i), region)
    with pytest.raises(ApplicationError):
        _apply(store, r, "0", "춘천")
    with pytest.raises(ApplicationError):
        _apply(store, r, "x", "서울")
    assert [a.region for a in r.waiting()] == [REGIONS[TEAM_SLOTS]]
    store.cancel_application(r, "0", NOW)
    assert [a.region for a in r.confirmed()] == REGIONS[1 : TEAM_SLOTS + 1]
    assert r.waiting() == []

    reloaded = RecruitStore.load(tmp_path / "recruits.json").get(r.recruit_id)
    assert [a.region for a in reloaded.confirmed()] == REGIONS[1 : TEAM_SLOTS + 1]


def test_apply_closed_after_start(tmp_path):
    store = _store(tmp_path)
    r = _create(store)
    with pytest.raises(ApplicationError):
        _apply(store, r, "a", "서울", now=r.start)


def test_start_and_cleanup(tmp_path):
    store = _store(tmp_path)
    full = _create(store, creator="1", hour=21)
    _apply(store, full, "a", "서울")
    _apply(store, full, "b", "부산")
    lonely = _create(store, creator="2", hour=21)
    _apply(store, lonely, "c", "대구")
    later = _create(store, creator="3", hour=23)

    started = store.start_due(full.start)
    assert {r.recruit_id for r in started} == {full.recruit_id, lonely.recruit_id}
    assert full.status is RecruitStatus.STARTED
    assert lonely.status is RecruitStatus.UNDERFILLED
    assert later.status is RecruitStatus.OPEN
    assert store.cleanup_due(full.start) == []
    due = store.cleanup_due(full.start + CLEANUP_AFTER_START)
    assert {r.recruit_id for r in due} == {full.recruit_id, lonely.recruit_id}


def test_cancel_recruit_cleanup(tmp_path):
    store = _store(tmp_path)
    r = _create(store)
    store.cancel_recruit(r, NOW)
    assert store.open_recruits() == []
    assert store.cleanup_due(NOW + CLEANUP_AFTER_CANCEL) == [r]
    store.remove(r)
    assert RecruitStore.load(tmp_path / "recruits.json").recruits == []


def _text(view):
    return " ".join(c.content for c in view.walk_children() if hasattr(c, "content"))


def _custom_ids(view):
    return [c.custom_id for c in view.walk_children() if getattr(c, "custom_id", None)]


def test_views(tmp_path):
    store = _store(tmp_path)
    r = _create(store)
    r.message_id = 123
    for i, region in enumerate(REGIONS[: TEAM_SLOTS + 1]):
        _apply(store, r, str(i), region)

    assert _custom_ids(build_board_view()) == ["kelr:create"]
    rid = r.recruit_id
    assert _custom_ids(build_recruit_view(r)) == [f"kelr:{a}:{rid}" for a in ("apply", "cancel")]
    assert _custom_ids(build_own_recruit_view(r)) == [f"kelr:close:{rid}"]
    assert _custom_ids(build_own_recruit_view(r, applied=True, again=False)) == [
        f"kelr:unapply:{rid}",
        f"kelr:close:{rid}",
    ]
    assert "이미 올린 모집이 있습니다." not in _text(build_own_recruit_view(r, again=False))
    card = _text(build_recruit_view(r))
    assert "`8 / 8`팀" in card and "### 예비" in card and "<@1>님이 올린 모집입니다." in card

    store.start_due(r.start)
    assert _custom_ids(build_recruit_view(r)) == []
    text = _text(build_start_notice(r))
    assert "<@0>" in text and "<@7>" in text and "<@8>" not in text


def test_deleted_post_cancels_open_recruit(tmp_path):
    from commands.recruit import RecruitController

    settings = SimpleNamespace(data_dir=tmp_path, apply_channel_id=10)
    ctrl = RecruitController(SimpleNamespace(), settings)
    opened = _create(ctrl.store, "1")
    opened.message_id = 100
    started = _create(ctrl.store, "2", hour=22)
    started.message_id = 200
    started.status = RecruitStatus.STARTED

    def deleted(channel_id, message_id):
        asyncio.run(ctrl.on_raw_message_delete(SimpleNamespace(channel_id=channel_id, message_id=message_id)))

    deleted(11, 100)
    assert opened.status is RecruitStatus.OPEN
    deleted(10, 200)
    assert started.status is RecruitStatus.STARTED
    deleted(10, 100)
    assert opened.status is RecruitStatus.CANCELLED
    assert RecruitStore.load(tmp_path / "recruits.json").get(opened.recruit_id).status is RecruitStatus.CANCELLED
    with pytest.raises(ApplicationError):
        _apply(ctrl.store, opened, "9", "서울")
    again = _create(ctrl.store, "1", hour=23)
    again.message_id = 300
    asyncio.run(ctrl.on_raw_bulk_message_delete(SimpleNamespace(channel_id=10, message_ids={300, 999})))
    assert again.status is RecruitStatus.CANCELLED


def test_creator_cancel_shows_own_view(tmp_path):
    from commands.recruit import RecruitController

    ctrl = RecruitController(SimpleNamespace(), SimpleNamespace(data_dir=tmp_path, apply_channel_id=10))
    r = _create(ctrl.store, "1")
    sent = []

    async def send_message(*, view, ephemeral):
        sent.append(view)

    def press(uid):
        it = SimpleNamespace(user=SimpleNamespace(id=int(uid)), response=SimpleNamespace(send_message=send_message))
        asyncio.run(ctrl._cancel(it, r))
        return _custom_ids(sent[-1])

    assert press("1") == [f"kelr:close:{r.recruit_id}"]
    _apply(ctrl.store, r, "1", "서울")
    assert press("1") == [f"kelr:unapply:{r.recruit_id}", f"kelr:close:{r.recruit_id}"]
    assert press("2") == []
    assert "등록된 신청이 없습니다." in _text(sent[-1])


def test_apply_needs_role_of_nickname_region(tmp_path, monkeypatch):
    from commands.recruit import RecruitController

    monkeypatch.setattr("commands.recruit.now_kst", lambda: NOW)
    ctrl = RecruitController(SimpleNamespace(), SimpleNamespace(data_dir=tmp_path, apply_channel_id=10))
    r = _create(ctrl.store, "1")
    sent = []

    async def send_message(*, view, ephemeral):
        sent.append(view)

    async def refresh_post(recruit):
        pass

    ctrl._refresh_post = refresh_post

    def press(*roles):
        user = SimpleNamespace(
            id=5, name="가", display_name="광주) 가", roles=[SimpleNamespace(name=n) for n in roles]
        )
        asyncio.run(ctrl._apply(SimpleNamespace(user=user, response=SimpleNamespace(send_message=send_message)), r))
        return _text(sent[-1])

    assert "`광주` 역할이 없어" in press("부산")
    assert r.by_user("5") is None
    press("부산", "광주")
    assert r.by_user("5") is not None
