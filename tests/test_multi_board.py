import asyncio
from types import SimpleNamespace

from commands.ui.views import DashboardView, DashboardSnapshot, _format_scrim_title
from models.draw_state import DrawStatus


def _snapshot(label=""):
    return DashboardSnapshot(
        scrim_date="2026-12-04",
        team_slots=8,
        applications=[],
        priority_regions=set(),
        next_day_priority_regions=set(),
        draw_status=DrawStatus.PENDING,
        drawn_at=None,
        application_open=True,
        scrim_label=label,
    )


async def _noop(*a):
    pass


def _check(view_channel, click_channel):
    async def run():
        view = DashboardView(_snapshot(), _noop, _noop, _noop, channel_id=view_channel)
        return await view.interaction_check(SimpleNamespace(channel_id=click_channel))
    return asyncio.run(run())


def test_view_ignores_clicks_from_other_board_channel():
    assert _check(20, 20) is True
    assert _check(20, 22) is False
    assert _check(None, 22) is True


def test_title_label():
    assert _format_scrim_title("2026-12-04") == "12/4 (금) KEL 스크림"
    assert _format_scrim_title("2026-12-04", "22:00 3라운드") == "12/4 (금) KEL 스크림 22:00 3라운드"
