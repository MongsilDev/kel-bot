from commands.ui.views import _format_removal_log_lines
from models.priority_audit import RemovalEntry


def _e(region, at, actor_id="1", action="revoke", tier="normal"):
    return RemovalEntry(
        region=region,
        actor_id=actor_id,
        actor_name="홍길동",
        removed_at=at,
        scrim_date="2026-05-30",
        action=action,
        tier=tier,
    )


def test_multiple_lines_in_order():
    out = _format_removal_log_lines(
        [
            _e("광주", "2026-05-30T00:42:00+09:00", action="grant"),
            _e("대전", "2026-05-30T09:15:00+09:00", actor_id="42"),
            _e("부산", "2026-05-30T09:16:00+09:00", tier="super"),
        ]
    )
    assert out.splitlines() == ["-# `00:42` ➕ 광주 <@1>", "-# `09:15` ➖ 대전 <@42>", "-# `09:16` ➖ 부산 최우선 <@1>"]
