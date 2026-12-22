"""12-30부터 1-2까지 시각을 고정해 신청, 추첨, 마감, 초기화, 모집이 해를 넘겨도 맞는지 확인."""
import asyncio
from datetime import date, datetime, timedelta

import pytest

import commands.dashboard as dashboard
import models.schedule_manager as schedule_manager
import utils.time as time_utils
from commands.dashboard import DashboardController
from commands.ui.recruit_views import RecruitCreateModal, recruit_title
from commands.ui.views import _format_scrim_title
from config.settings import Settings
from models.draw_state import DrawStatus
from models.recruit import RecruitStatus, RecruitStore, make_start
from models.schedule_manager import ScheduleManager
from utils.time import KST


async def _noop(*args):
    pass


class _Clock:
    def __init__(self, monkeypatch):
        self.now = datetime(2026, 12, 30, 0, 0, tzinfo=KST)
        for module in (time_utils, schedule_manager, dashboard):
            monkeypatch.setattr(module, "now_kst", lambda: self.now)


@pytest.mark.parametrize("reset_hour", [21, 23])
@pytest.mark.parametrize("teams", [0, 8, 10])
def test_daily_cycle_across_new_year(tmp_path, monkeypatch, reset_hour, teams):
    clock = _Clock(monkeypatch)
    settings = Settings("x", 1, reset_hour, 0, 30, 17, 8, tmp_path)
    clock.now = datetime(2026, 12, 29, reset_hour, 0, tzinfo=KST)

    def build():
        manager = ScheduleManager(settings, tmp_path, _noop, _noop, _noop, _noop)
        return manager, DashboardController(object(), settings, manager)

    manager, board = build()
    done = []
    while clock.now < datetime(2027, 1, 2, 20, 0, tzinfo=KST):
        now = clock.now
        state = manager.state
        if (now.hour, now.minute) == (reset_hour, 0):
            asyncio.run(manager._run_reset())
            assert state.draw_state.scrim_date == (now.date() + timedelta(days=1)).isoformat()
            for i in range(teams):
                state.applications.add(region=f"지역{i}", applicant_id=str(i), applicant_display=f"지역{i}) 가")
        elif (now.hour, now.minute) == (0, 30):
            asyncio.run(manager._run_draw())
            expected = DrawStatus.DONE if teams >= 8 else DrawStatus.HELD
            assert state.draw_state.status is expected
            done.append(state.draw_state.scrim_date)
        elif (now.hour, now.minute) == (17, 0):
            asyncio.run(manager._run_deadline())
        scrim = date.fromisoformat(state.draw_state.scrim_date)
        after_reset = now.hour >= (reset_hour if teams >= 8 else 17)
        assert scrim == now.date() + timedelta(days=after_reset)
        open_now = board._is_application_window_open(scrim.isoformat())
        assert open_now is (state.draw_state.status in (DrawStatus.PENDING, DrawStatus.HELD))
        # 매 시각 다시 켜도 저장된 일자와 상태가 그대로인지 확인
        before = (state.draw_state.scrim_date, state.draw_state.status, state.applications.count_active())
        manager, board = build()
        asyncio.run(manager.catch_up())
        state = manager.state
        assert before == (state.draw_state.scrim_date, state.draw_state.status, state.applications.count_active())
        clock.now += timedelta(minutes=30)
    assert done == ["2026-12-30", "2026-12-31", "2027-01-01", "2027-01-02"]


def test_next_day_priority_crosses_new_year(tmp_path, monkeypatch):
    clock = _Clock(monkeypatch)
    clock.now = datetime(2026, 12, 31, 0, 30, tzinfo=KST)
    settings = Settings("x", 1, 21, 0, 30, 17, 8, tmp_path)
    manager = ScheduleManager(settings, tmp_path, _noop, _noop, _noop, _noop)
    for i in range(10):
        manager.state.applications.add(region=f"지역{i}", applicant_id=str(i), applicant_display=f"지역{i}) 가")
    asyncio.run(manager._run_draw())
    clock.now = datetime(2026, 12, 31, 21, 0, tzinfo=KST)
    asyncio.run(manager._run_reset())
    assert len(manager.state.priorities.regions_for("2027-01-01")) == 2


def test_recruit_across_new_year(tmp_path):
    now = datetime(2026, 12, 31, 23, 40, tzinfo=KST)
    store = RecruitStore.load(tmp_path / "recruits.json")
    modal = RecruitCreateModal(_noop, now)
    values = [o.value for o in modal.day_select.options]
    assert values[:2] == ["2026-12-31", "2027-01-01"]
    assert [o.value for o in modal.day_select.options if o.default] == ["2027-01-01"]
    start = make_start("2027-01-01", 0, 10, now)
    recruit = store.create(creator_id="1", start=start, now=now)
    for i in range(2):
        store.apply(recruit, region=f"지역{i}", applicant_id=str(i), applicant_display="가", now=now)
    assert store.start_due(now + timedelta(minutes=29)) == []
    store = RecruitStore.load(tmp_path / "recruits.json")
    assert [r.status for r in store.start_due(start)] == [RecruitStatus.STARTED]
    assert store.cleanup_due(start + timedelta(hours=2, minutes=59)) == []
    assert len(store.cleanup_due(start + timedelta(hours=3))) == 1
    assert recruit_title(recruit).startswith("1/1 (금)")
    assert _format_scrim_title("2027-01-01") == "1/1 (금) KEL 스크림"
