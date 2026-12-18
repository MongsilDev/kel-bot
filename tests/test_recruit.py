from datetime import datetime

import pytest

from commands.ui.recruit_views import build_board_view, build_recruit_view, build_start_notice
from models.application import ApplicationError
from models.recruit import (
    CLEANUP_AFTER_CANCEL,
    CLEANUP_AFTER_START,
    MAX_OPEN,
    RecruitStatus,
    RecruitStore,
    parse_slots,
    parse_start,
)
from utils.time import KST

NOW = datetime(2026, 12, 18, 20, 0, tzinfo=KST)


def test_parse_start_time_only_today_or_tomorrow():
    assert parse_start("21:30", NOW) == datetime(2026, 12, 18, 21, 30, tzinfo=KST)
    assert parse_start("2130", NOW) == datetime(2026, 12, 18, 21, 30, tzinfo=KST)
    assert parse_start("19:00", NOW) == datetime(2026, 12, 19, 19, 0, tzinfo=KST)


def test_parse_start_with_date_and_year_rollover():
    assert parse_start("12/20 9:05", NOW) == datetime(2026, 12, 20, 9, 5, tzinfo=KST)
    end = datetime(2026, 12, 30, 20, 0, tzinfo=KST)
    assert parse_start("1/2 21:00", end) == datetime(2027, 1, 2, 21, 0, tzinfo=KST)


@pytest.mark.parametrize("raw", ["", "abc", "25:00", "21:60", "2/30 21:00", "20:03", "12/26 21:00"])
def test_parse_start_rejects(raw):
    with pytest.raises(ApplicationError):
        parse_start(raw, NOW)


def test_parse_slots():
    assert parse_slots("") == 8
    assert parse_slots(" 4 ") == 4
    for raw in ("1", "9", "x"):
        with pytest.raises(ApplicationError):
            parse_slots(raw)


def _store(tmp_path):
    return RecruitStore.load(tmp_path / "recruits.json")


def _create(store, creator="1", hour=21, slots=2):
    return store.create(
        creator_id=creator, start=NOW.replace(hour=hour), slots=slots, note="", now=NOW
    )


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
    r = _create(store, slots=2)
    _apply(store, r, "a", "서울")
    _apply(store, r, "b", "부산")
    _apply(store, r, "c", "대구")
    with pytest.raises(ApplicationError):
        _apply(store, r, "a", "광주")
    with pytest.raises(ApplicationError):
        _apply(store, r, "d", "서울")
    assert [a.region for a in r.waiting()] == ["대구"]
    store.cancel_application(r, "a", NOW)
    assert [a.region for a in r.confirmed()] == ["부산", "대구"]
    assert r.waiting() == []

    reloaded = RecruitStore.load(tmp_path / "recruits.json").get(r.recruit_id)
    assert [a.region for a in reloaded.confirmed()] == ["부산", "대구"]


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


def _custom_ids(view):
    return [c.custom_id for c in view.walk_children() if getattr(c, "custom_id", None)]


def test_views(tmp_path):
    store = _store(tmp_path)
    r = _create(store, slots=2)
    r.message_id = 123
    for uid, region in (("a", "서울"), ("b", "부산"), ("c", "대구")):
        _apply(store, r, uid, region)

    assert _custom_ids(build_board_view(store.open_recruits())) == ["kelr:create"]
    rid = r.recruit_id
    assert _custom_ids(build_recruit_view(r)) == [f"kelr:{a}:{rid}" for a in ("apply", "cancel", "close")]

    store.start_due(r.start)
    assert _custom_ids(build_recruit_view(r)) == []
    notice = build_start_notice(r)
    text = " ".join(c.content for c in notice.walk_children() if hasattr(c, "content"))
    assert "<@a>" in text and "<@b>" in text and "<@c>" not in text
