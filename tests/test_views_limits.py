"""우선권 추가와 제거가 많이 쌓여도 디스코드 상한 안에서 표시."""
from dataclasses import replace

from commands.ui.views import DashboardView, PriorityManageView, _format_removal_log_lines
from models.application import Application
from models.draw_state import DrawStatus
from models.priority_audit import RemovalEntry
from tests.test_multi_board import _noop, _snapshot

_AT = "2026-12-04T00:42:00+09:00"


def _log(count):
    return [RemovalEntry(f"지역{i}", "123456789012345678", "가", _AT, "2026-12-04", "revoke") for i in range(count)]


def test_log_keeps_latest_entries():
    lines = _format_removal_log_lines(_log(20)).splitlines()
    assert lines[0] == "-# 이전 변경 5건 생략"
    assert len(lines) == 16 and "지역19" in lines[-1]
    assert len(_format_removal_log_lines(_log(15)).splitlines()) == 15


def test_dashboard_stays_within_text_limit():
    regions = {f"가나다라마바사{i:03d}" for i in range(300)}
    apps = [Application(str(i), f"지역{i}", str(i), "가" * 32, _AT, "2026-12-04") for i in range(24)]
    for status in DrawStatus:
        view = DashboardView(
            replace(
                _snapshot(), applications=apps, priority_regions=regions, next_day_priority_regions=regions,
                draw_status=status, removal_log=_log(300),
            ),
            _noop, _noop, _noop,
        )
        assert view.content_length() <= 4000


def test_manage_panel_opens_with_many_regions():
    regions = [f"지역{i:02d}" for i in range(30)]
    view = PriorityManageView(
        target_label="12/4 오늘", removable_regions=regions, on_add=_noop, on_remove_select=_noop
    )
    assert len(view.select.options) == 25
    assert view.content_length() <= 4000
