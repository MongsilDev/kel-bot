"""추첨 결과 화면의 번호와 추첨 순서."""
import re

import pytest

from commands.ui.views import DashboardSnapshot, DashboardView
from models.application import ApplicationStatus, ApplicationStore
from models.draw_orchestrator import DrawOrchestrator
from models.draw_state import DrawState, DrawStatus
from models.priority import PriorityStore

DAY = "2026-12-23"


async def _noop(*args):
    pass


def _store(tmp_path, count):
    store = ApplicationStore.load(tmp_path / "a.json", DAY)
    for i in range(count):
        store.add(region=f"지역{i}", applicant_id=str(i), applicant_display=f"지역{i}) 가")
    return store


def _shown(store):
    """화면에 보이는 묶음별 팀 이름."""
    view = DashboardView(
        DashboardSnapshot(
            scrim_date=DAY,
            team_slots=8,
            applications=store.active(),
            priority_regions=set(),
            next_day_priority_regions=set(),
            draw_status=DrawStatus.DONE,
            drawn_at=None,
            application_open=False,
        ),
        _noop, _noop, _noop,
    )
    blocks = {}
    for item in view.walk_children():
        content = getattr(item, "content", "")
        if content.startswith("### "):
            title, _, body = content.partition("\n")
            blocks[title] = re.findall(r"`\s*\d+\.`\s*(.+)", body)
    return blocks


def _by_draw_order(apps):
    return [a.applicant_display for a in sorted(apps, key=lambda a: a.draw_order)]


@pytest.mark.parametrize("count", [8, 10, 15, 16, 17])
def test_shown_order_is_draw_order_and_survives_restart(tmp_path, count):
    store = _store(tmp_path, count)
    store.cancel_by_user("3")
    store.add(region="지역3", applicant_id="3", applicant_display="지역3) 나")
    result = DrawOrchestrator(
        store, PriorityStore.load(tmp_path / "p.json"), DrawState.load(tmp_path / "d.json", DAY), 8
    ).attempt_primary_draw()
    shown = _shown(store)
    if result.groups:
        assert shown["### 1중대"] == _by_draw_order(result.groups["A"])
        assert shown["### 2중대"] == _by_draw_order(result.groups["B"])
    else:
        assert shown["### 선정 8팀"] == _by_draw_order(result.selected)
    assert _shown(ApplicationStore.load(store.path, DAY)) == shown


def test_result_announced_before_sorting_keeps_its_numbers(tmp_path):
    """draw_order가 있어도 목록이 신청 순서로 저장된 지난 결과."""
    store = _store(tmp_path, 9)
    for i, app in enumerate(store.applications[:8]):
        app.status, app.draw_order = ApplicationStatus.SELECTED, 7 - i
    store.applications[8].status = ApplicationStatus.REJECTED
    store.save()
    shown = _shown(ApplicationStore.load(store.path, DAY))
    assert shown["### 선정 8팀"] == [f"지역{i}) 가" for i in range(8)]
