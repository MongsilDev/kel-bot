import asyncio
from datetime import date as date_cls, datetime, timedelta
from types import SimpleNamespace

import pytest

import commands.dashboard as dash
from commands.dashboard import DashboardController
from config.settings import Settings
from models.draw_state import DrawStatus
from models.priority_audit import PriorityAuditStore
from models.schedule_manager import ScheduleManager
from utils.time import KST


def _next(d):
    return (date_cls.fromisoformat(d) + timedelta(days=1)).isoformat()


async def _noop(*args, **kwargs):
    pass


def _settings(tmp_path):
    return Settings(
        discord_token="x",
        apply_channel_id=1,
        reset_hour=21,
        draw_hour=0,
        draw_minute=30,
        deadline_hour=17,
        team_slots=8,
        data_dir=tmp_path,
    )


class _Resp:
    def __init__(self):
        self.sent = None
        self.edited = None

    async def send_message(self, *, view=None, ephemeral=False):
        self.sent = {"view": view, "ephemeral": ephemeral}

    async def edit_message(self, *, view=None):
        self.edited = {"view": view}

    def is_done(self):
        return False


class _User:
    def __init__(self, uid, display):
        self.id = uid
        self.display_name = display
        self.name = display
        self.roles = [SimpleNamespace(name=display.split(")")[0])]


class _Interaction:
    def __init__(self, uid, display):
        self.user = _User(uid, display)
        self.response = _Resp()


class _StubMessage:
    def __init__(self):
        self.refreshed = 0

    async def refresh(self):
        self.refreshed += 1


def _controller(tmp_path):
    settings = _settings(tmp_path)
    mgr = ScheduleManager(
        settings,
        tmp_path,
        on_state_changed=_noop,
        on_reset=_noop,
    )
    ctrl = DashboardController(bot=object(), settings=settings, schedule=mgr)
    ctrl.message = _StubMessage()
    return ctrl, mgr


class _ExpiredResp(_Resp):
    async def send_message(self, **kwargs):
        raise RuntimeError("expired")

    edit_message = send_message


@pytest.mark.parametrize("action", ["apply", "cancel", "add", "remove"])
def test_saved_change_is_shown_even_if_reply_fails(tmp_path, action):
    ctrl, mgr = _controller(tmp_path)
    ctrl._is_application_window_open = lambda scrim_date: True
    state = mgr.state
    day = state.draw_state.scrim_date
    state.draw_state.status = DrawStatus.HELD
    for i in range(7):
        state.applications.add(region=f"지역{i}", applicant_id=str(i), applicant_display=f"지역{i}) 가")
    state.priorities.grant(["광주"], day, slot_cap=8)
    it = _Interaction(9 if action == "apply" else 0, "서울) 홍길동")
    it.response = _ExpiredResp()
    call = {
        "apply": lambda: ctrl.handle_apply(it),
        "cancel": lambda: ctrl._confirm_cancel(it),
        "add": lambda: ctrl._confirm_add_priority(it, "부산", day),
        "remove": lambda: ctrl._confirm_remove_priority(it, "광주", day),
    }[action]
    with pytest.raises(RuntimeError):
        asyncio.run(call())
    assert ctrl.message.refreshed == 1
    if action == "apply":
        assert state.draw_state.status is DrawStatus.DONE


def test_confirm_remove_revokes_and_logs(tmp_path):
    ctrl, mgr = _controller(tmp_path)
    d = mgr.state.draw_state.scrim_date
    mgr.state.priorities.grant(["광주"], d, slot_cap=8)
    it = _Interaction(1, "광주) 홍길동")
    asyncio.run(ctrl._confirm_remove_priority(it, "광주", d))
    assert mgr.state.priorities.regions_for(d) == set()
    entries = mgr.state.audit.entries_for(d)
    assert len(entries) == 1
    assert entries[0].region == "광주"
    assert entries[0].actor_id == "1"
    assert entries[0].tier == "normal"


def test_removed_super_is_recorded_even_if_audit_save_fails(tmp_path, monkeypatch, caplog):
    ctrl, mgr = _controller(tmp_path)
    d = mgr.state.draw_state.scrim_date
    mgr.state.priorities.grant_super(["광주"], d)

    def fail(self):
        raise OSError

    monkeypatch.setattr(PriorityAuditStore, "save", fail)
    with caplog.at_level("INFO"), pytest.raises(OSError):
        asyncio.run(ctrl._confirm_remove_priority(_Interaction(7, "대구) 홍길동"), "광주", d))
    assert mgr.state.audit.entries_for(d)[0].tier == "super"
    assert "[우선권 제거] 광주, 최우선에서 없음으로, 대구) 홍길동(7)" in caplog.text


def test_removing_super_from_permanent_region_logs_remaining_priority(tmp_path, caplog):
    ctrl, mgr = _controller(tmp_path)
    d = mgr.state.draw_state.scrim_date
    mgr.state.priorities.permanent = frozenset({"광주"})
    mgr.state.priorities.grant_super(["광주"], d)
    with caplog.at_level("INFO"):
        asyncio.run(ctrl._confirm_remove_priority(_Interaction(7, "대구) 홍길동"), "광주", d))
    assert "광주, 최우선에서 우선권으로," in caplog.text


@pytest.mark.parametrize("region, roles", [("광주", ["@everyone"]), ("광주", ["부산", "운영진"]), ("@everyone", ["@everyone"])])
def test_apply_needs_role_of_nickname_region(tmp_path, region, roles):
    ctrl, mgr = _controller(tmp_path)
    ctrl._is_application_window_open = lambda scrim_date: True
    it = _Interaction(1, f"{region}) 홍길동")
    it.user.roles = [SimpleNamespace(name=r) for r in roles]
    asyncio.run(ctrl.handle_apply(it))
    assert mgr.state.applications.active() == []
    assert f"`{region}` 역할이 없어" in str(it.response.sent["view"].to_components())


def test_handle_manage_shows_panel(tmp_path):
    # 활성 우선권이 없어도 관리 패널(추가 버튼 포함)은 항상 표시됨
    ctrl, mgr = _controller(tmp_path)
    it = _Interaction(1, "광주) 홍길동")
    asyncio.run(ctrl.handle_manage_priority(it))
    assert it.response.sent is not None
    assert it.response.sent["ephemeral"] is True


def test_confirm_add_grants_and_logs(tmp_path):
    ctrl, mgr = _controller(tmp_path)
    d = mgr.state.draw_state.scrim_date
    it = _Interaction(7, "서울) 운영자")
    asyncio.run(ctrl._confirm_add_priority(it, "광주", d))
    assert mgr.state.priorities.regions_for(d) == {"광주"}
    entries = mgr.state.audit.entries_for(d)
    assert len(entries) == 1
    assert entries[0].region == "광주"
    assert entries[0].action == "grant"
    assert entries[0].actor_id == "7"


def test_confirm_add_strips_region(tmp_path):
    ctrl, mgr = _controller(tmp_path)
    d = mgr.state.draw_state.scrim_date
    it = _Interaction(7, "서울) 운영자")
    asyncio.run(ctrl._confirm_add_priority(it, "  광주  ", d))
    assert mgr.state.priorities.regions_for(d) == {"광주"}


def test_confirm_add_empty_region_noop(tmp_path):
    ctrl, mgr = _controller(tmp_path)
    d = mgr.state.draw_state.scrim_date
    it = _Interaction(7, "서울) 운영자")
    asyncio.run(ctrl._confirm_add_priority(it, "   ", d))
    assert mgr.state.priorities.regions_for(d) == set()
    assert it.response.sent is not None  # 안내 메시지


def test_confirm_add_duplicate_noop(tmp_path):
    ctrl, mgr = _controller(tmp_path)
    d = mgr.state.draw_state.scrim_date
    mgr.state.priorities.grant(["광주"], d, slot_cap=8)
    it = _Interaction(7, "서울) 운영자")
    asyncio.run(ctrl._confirm_add_priority(it, "광주", d))
    assert mgr.state.priorities.regions_for(d) == {"광주"}          # 중복 없음
    assert [e for e in mgr.state.audit.entries_for(d) if e.action == "grant"] == []
    assert it.response.sent is not None                             # 이미 있음 안내


@pytest.mark.parametrize(
    "target,now,label",
    [
        ("2026-12-22", datetime(2026, 12, 22, 10), "12/22 오늘"),
        ("2026-12-23", datetime(2026, 12, 22, 10), "12/23 내일"),
        ("2026-12-23", datetime(2026, 12, 22, 22), "12/23 내일"),
        ("2027-01-01", datetime(2026, 12, 31, 22), "1/1 내일"),
        ("2027-01-01", datetime(2027, 1, 1, 0, 5), "1/1 오늘"),
    ],
)
def test_target_label_follows_calendar(tmp_path, monkeypatch, target, now, label):
    ctrl, _ = _controller(tmp_path)
    monkeypatch.setattr(dash, "now_kst", lambda: now.replace(tzinfo=KST))
    assert ctrl._target_label(target) == label


def test_confirm_add_rejects_when_target_changed_by_draw(tmp_path):
    """패널을 D(오늘) 기준으로 연 뒤 추첨이 발생해 대상이 D+1로 바뀌면 추가를 거부한다."""
    ctrl, mgr = _controller(tmp_path)
    d = mgr.state.draw_state.scrim_date
    nxt = _next(d)
    # 오픈 시점: PENDING(target=D). 그 사이 추첨 발생해 DONE(target=D+1)
    mgr.state.draw_state.status = DrawStatus.DONE
    it = _Interaction(1, "광주) 홍길동")
    asyncio.run(ctrl._confirm_add_priority(it, "광주", d))  # opened_target=d(과거)
    assert mgr.state.priorities.regions_for(d) == set()
    assert mgr.state.priorities.regions_for(nxt) == set()
    assert mgr.state.audit.entries_for(d) == []


def test_removable_target_pending(tmp_path):
    ctrl, mgr = _controller(tmp_path)
    d = mgr.state.draw_state.scrim_date
    mgr.state.priorities.grant(["광주"], d, slot_cap=8)
    target, regions = ctrl._removable_priority()
    assert target == d
    assert regions == ["광주"]


def test_removable_target_after_draw(tmp_path):
    ctrl, mgr = _controller(tmp_path)
    d = mgr.state.draw_state.scrim_date
    nxt = _next(d)
    mgr.state.draw_state.status = DrawStatus.DONE
    mgr.state.priorities.grant(["대전"], nxt, slot_cap=8)
    target, regions = ctrl._removable_priority()
    assert target == nxt
    assert regions == ["대전"]


def test_confirm_remove_after_draw_targets_next_day(tmp_path):
    ctrl, mgr = _controller(tmp_path)
    d = mgr.state.draw_state.scrim_date
    nxt = _next(d)
    mgr.state.draw_state.status = DrawStatus.DONE
    mgr.state.priorities.grant(["대전"], nxt, slot_cap=8)
    it = _Interaction(42, "서울) 운영자")
    asyncio.run(ctrl._confirm_remove_priority(it, "대전", nxt))
    assert mgr.state.priorities.regions_for(nxt) == set()
    # D+1 리셋 뒤에도 남도록 대상 일자로 기록
    assert len(mgr.state.audit.entries_for(nxt)) == 1


def test_confirm_remove_rejects_when_target_changed_by_draw(tmp_path):
    """패널을 D(오늘) 기준으로 연 뒤 추첨이 발생해 대상이 D+1로 바뀌면 제거를 거부한다."""
    ctrl, mgr = _controller(tmp_path)
    d = mgr.state.draw_state.scrim_date
    nxt = _next(d)
    # 패널 오픈 시점: PENDING, 오늘(D) 우선권 광주 존재
    mgr.state.priorities.grant(["광주"], d, slot_cap=8)
    # 그 사이 추첨 발생해 DONE, 내일(D+1)에 우연히 같은 지역 우선권 발급
    mgr.state.draw_state.status = DrawStatus.DONE
    mgr.state.priorities.grant(["광주"], nxt, slot_cap=8)
    it = _Interaction(1, "광주) 홍길동")
    # 오픈 시점 캡처값은 D 였음
    asyncio.run(ctrl._confirm_remove_priority(it, "광주", d))
    # D+1 우선권은 건드리지 않아야 함 (엉뚱한 일자 무음 삭제 방지)
    assert mgr.state.priorities.regions_for(nxt) == {"광주"}
    # 제거 로그도 남지 않음
    assert mgr.state.audit.entries_for(d) == []


def _controller_with_permanent(tmp_path, permanent):
    from dataclasses import replace

    settings = replace(_settings(tmp_path), permanent_priority_regions=frozenset(permanent))
    mgr = ScheduleManager(
        settings,
        tmp_path,
        on_state_changed=_noop,
        on_reset=_noop,
    )
    ctrl = DashboardController(bot=object(), settings=settings, schedule=mgr)
    ctrl._dashboard_message = None
    return ctrl, mgr


def test_removable_excludes_permanent(tmp_path):
    ctrl, mgr = _controller_with_permanent(tmp_path, {"대전"})
    d = mgr.state.draw_state.scrim_date
    mgr.state.priorities.grant(["광주"], d, slot_cap=8)
    _, regions = ctrl._removable_priority()
    assert regions == ["광주"]
    assert ctrl._current_snapshot().priority_regions == {"광주", "대전"}


def test_confirm_remove_keeps_permanent(tmp_path):
    ctrl, mgr = _controller_with_permanent(tmp_path, {"대전"})
    d = mgr.state.draw_state.scrim_date
    it = _Interaction(42, "서울) 운영자")
    asyncio.run(ctrl._confirm_remove_priority(it, "대전", d))
    assert mgr.state.priorities.has("대전", d)
    assert mgr.state.audit.entries_for(d) == []


def test_confirm_remove_super_on_permanent_reports_super(tmp_path):
    ctrl, mgr = _controller_with_permanent(tmp_path, {"대전"})
    d = mgr.state.draw_state.scrim_date
    mgr.state.priorities.grant_super(["대전"], d)
    it = _Interaction(42, "서울) 운영자")
    asyncio.run(ctrl._confirm_remove_priority(it, "대전", d))
    assert mgr.state.priorities.super_regions_for(d) == set()
    assert mgr.state.priorities.has("대전", d)
    texts = [c.content for c in it.response.edited["view"].walk_children() if hasattr(c, "content")]
    assert any("`대전` 최우선을 제거했습니다." in t for t in texts)
