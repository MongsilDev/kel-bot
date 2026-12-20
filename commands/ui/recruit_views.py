"""시범 스크림 모집 게시판, 모집 글, 모집 모달."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Awaitable, Callable, List, Optional

import discord
from discord import ButtonStyle, Color
from discord.ui import (
    ActionRow,
    Button,
    Container,
    DynamicItem,
    Label,
    LayoutView,
    Modal,
    Select,
    Separator,
    TextDisplay,
)
from discord.utils import escape_markdown

from models.application import Application
from commands.ui.layout_helpers import info_view
from models.recruit import MIN_LEAD, MIN_TEAMS, MINUTE_CHOICES, TEAM_SLOTS, Recruit, RecruitStatus, day_choices

_WEEKDAYS = ["월", "화", "수", "목", "금", "토", "일"]

ActionHandler = Callable[[discord.Interaction, str, Optional[str]], Awaitable[None]]
CreateSubmitHandler = Callable[[discord.Interaction, str, int, int], Awaitable[None]]


def _format_day(d: date) -> str:
    return f"{d.month}/{d.day} ({_WEEKDAYS[d.weekday()]})"


def recruit_title(recruit: Recruit) -> str:
    ts = int(recruit.start.timestamp())
    return f"{_format_day(recruit.start.date())} 시범 스크림 <t:{ts}:t> (<t:{ts}:R>)"


def _team_lines(apps: List[Application], offset: int = 0) -> str:
    return "\n".join(
        f"`{idx:>2}.` {escape_markdown(a.applicant_display)}"
        for idx, a in enumerate(apps, start=offset + 1)
    )


class RecruitButton(DynamicItem[Button], template=r"kelr:(?P<action>create|apply|cancel|unapply|close)(?::(?P<rid>[0-9a-f]{8}))?"):
    """custom_id만으로 찾는 모집 버튼. 재시작 뒤에도 응답"""

    handler: Optional[ActionHandler] = None

    def __init__(self, action: str, recruit_id: Optional[str] = None, **button_kwargs) -> None:
        custom_id = f"kelr:{action}" + (f":{recruit_id}" if recruit_id else "")
        super().__init__(Button(custom_id=custom_id, **button_kwargs))
        self.action = action
        self.recruit_id = recruit_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["action"], match["rid"])

    async def callback(self, interaction: discord.Interaction) -> None:
        if RecruitButton.handler is not None:
            await RecruitButton.handler(interaction, self.action, self.recruit_id)


def build_board_view() -> LayoutView:
    view = LayoutView(timeout=None)
    view.add_item(ActionRow(RecruitButton("create", label="모집 올리기", style=ButtonStyle.primary)))
    return view


def _status_line(recruit: Recruit) -> str:
    if recruit.status is RecruitStatus.OPEN:
        label = "🟢 신청 접수 중"
    elif recruit.status is RecruitStatus.STARTED:
        label = "✅ 신청 마감"
    elif recruit.status is RecruitStatus.UNDERFILLED:
        label = f"❌ {MIN_TEAMS}팀 미만으로 취소"
    else:
        label = "❌ 모집 취소"
    return f"{label} `{len(recruit.confirmed())} / {TEAM_SLOTS}`팀"


def build_recruit_view(recruit: Recruit) -> LayoutView:
    confirmed = recruit.confirmed()
    children = [
        TextDisplay(content=f"## {recruit_title(recruit)}\n{_status_line(recruit)}"),
        Separator(),
        TextDisplay(content="### 신청 팀\n" + (_team_lines(confirmed) or "_아직 신청한 팀이 없습니다._")),
    ]
    waiting = recruit.waiting()
    if waiting:
        children.append(TextDisplay(content="### 예비\n" + _team_lines(waiting, len(confirmed))))
    if recruit.status is RecruitStatus.OPEN:
        rid = recruit.recruit_id
        children.append(
            ActionRow(
                RecruitButton("apply", rid, label="신청", style=ButtonStyle.primary, emoji="✏️"),
                RecruitButton("cancel", rid, label="취소", style=ButtonStyle.secondary, emoji="🗑️"),
            )
        )
    children.append(
        TextDisplay(content=f"-# <@{recruit.creator_id}>님이 올린 모집입니다.\n-# 닉네임 형식: `지역) 닉네임`")
    )
    accent = Color.green() if recruit.status in (RecruitStatus.OPEN, RecruitStatus.STARTED) else Color.dark_grey()
    view = LayoutView(timeout=None)
    view.add_item(Container(*children, accent_colour=accent))
    return view


def build_own_recruit_view(recruit: Recruit, *, applied: bool = False, again: bool = True) -> LayoutView:
    """모집자에게만 보이는 창. 모집 올리기를 다시 누르거나 자기 카드의 취소를 누르면 띄운다."""
    title = f"## {recruit_title(recruit)}"
    if again:
        title += "\n이미 올린 모집이 있습니다."
    buttons = []
    if applied:
        buttons.append(RecruitButton("unapply", recruit.recruit_id, label="신청 취소", style=ButtonStyle.secondary))
    buttons.append(RecruitButton("close", recruit.recruit_id, label="모집 취소", style=ButtonStyle.danger))
    view = LayoutView(timeout=None)
    view.add_item(
        Container(
            TextDisplay(content=title),
            Separator(),
            ActionRow(*buttons),
            accent_colour=Color.blurple(),
        )
    )
    return view


def build_start_notice(recruit: Recruit) -> LayoutView:
    mentions = " ".join(f"<@{a.applicant_id}>" for a in recruit.confirmed())
    view = LayoutView(timeout=None)
    view.add_item(
        Container(
            TextDisplay(content=f"<t:{int(recruit.start.timestamp())}:t> 시범 스크림 시작 시각입니다.\n{mentions}"),
            accent_colour=Color.green(),
        )
    )
    return view


class CloseConfirmView(LayoutView):
    """모집 취소 확인 창. 20시, 22시의 신청 취소 확인 창과 같은 구성."""

    def __init__(self, recruit: Recruit, on_confirm: Callable[[discord.Interaction], Awaitable[None]]) -> None:
        super().__init__(timeout=60)
        self.on_confirm = on_confirm
        confirm = Button(label="모집 취소하기", style=ButtonStyle.danger, emoji="⚠️")
        confirm.callback = self._confirm
        back = Button(label="돌아가기", style=ButtonStyle.secondary)
        back.callback = self._back
        self.add_item(
            Container(
                TextDisplay(content=f"## 🚫 모집 취소 확인\n{recruit_title(recruit)} 모집을 취소하시겠습니까?"),
                Separator(),
                ActionRow(confirm, back),
                accent_colour=Color.orange(),
            )
        )

    async def _confirm(self, interaction: discord.Interaction) -> None:
        self.stop()
        await self.on_confirm(interaction)

    async def _back(self, interaction: discord.Interaction) -> None:
        self.stop()
        await interaction.response.edit_message(view=info_view("모집을 취소하지 않았습니다."))


class RecruitCreateModal(Modal):
    def __init__(self, on_submit_form: CreateSubmitHandler, now: datetime) -> None:
        super().__init__(title="시범 스크림 모집")
        self.on_submit_form = on_submit_form
        # 5분 뒤 이후의 첫 정각을 기본값으로 둠
        default = (now + MIN_LEAD + timedelta(minutes=59)).replace(minute=0, second=0, microsecond=0)
        self.day_select = Select(
            options=[
                discord.SelectOption(label=_format_day(d), value=d.isoformat(), default=d == default.date())
                for d in day_choices(now)
            ]
        )
        self.hour_select = Select(
            options=[
                discord.SelectOption(label=f"{h:02d}시", value=str(h), default=h == default.hour)
                for h in range(24)
            ]
        )
        self.minute_select = Select(
            options=[
                discord.SelectOption(label=f"{m:02d}분", value=str(m), default=m == 0)
                for m in MINUTE_CHOICES
            ]
        )
        self.add_item(Label(text="날짜", component=self.day_select))
        self.add_item(Label(text="시", component=self.hour_select))
        self.add_item(Label(text="분", component=self.minute_select))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.on_submit_form(
            interaction,
            self.day_select.values[0],
            int(self.hour_select.values[0]),
            int(self.minute_select.values[0]),
        )
