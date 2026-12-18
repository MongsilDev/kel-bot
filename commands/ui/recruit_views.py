"""시범 스크림 모집 게시판, 모집 글, 모집 모달."""
from __future__ import annotations

from datetime import datetime
from typing import Awaitable, Callable, List, Optional

import discord
from discord import ButtonStyle, Color
from discord.ui import (
    ActionRow,
    Button,
    Container,
    DynamicItem,
    LayoutView,
    Modal,
    Separator,
    TextDisplay,
    TextInput,
)
from discord.utils import escape_markdown

from models.application import Application
from models.recruit import MAX_SLOTS, MIN_SLOTS, NOTE_MAX, Recruit, RecruitStatus

_WEEKDAYS = ["월", "화", "수", "목", "금", "토", "일"]

ActionHandler = Callable[[discord.Interaction, str, Optional[str]], Awaitable[None]]
CreateSubmitHandler = Callable[[discord.Interaction, str, str, str], Awaitable[None]]


def format_start(start: datetime) -> str:
    return f"{start.month}/{start.day} ({_WEEKDAYS[start.weekday()]}) {start:%H:%M}"


def _team_lines(apps: List[Application], offset: int = 0) -> str:
    return "\n".join(
        f"`{idx:>2}.` {escape_markdown(a.applicant_display)}"
        for idx, a in enumerate(apps, start=offset + 1)
    )


class RecruitButton(DynamicItem[Button], template=r"kelr:(?P<action>create|apply|cancel|close)(?::(?P<rid>[0-9a-f]{8}))?"):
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


def build_board_view(recruits: List[Recruit]) -> LayoutView:
    if recruits:
        listing = "\n".join(
            f"`{format_start(r.start)}` {len(r.confirmed())} / {r.slots}팀" for r in recruits
        )
    else:
        listing = "_모집 중인 스크림이 없습니다._"
    view = LayoutView(timeout=None)
    view.add_item(
        Container(
            TextDisplay(content=f"## 시범 스크림 모집\n{listing}"),
            ActionRow(RecruitButton("create", label="모집 올리기", style=ButtonStyle.primary)),
            accent_colour=Color.blurple(),
        )
    )
    return view


_STATUS_LINE = {
    RecruitStatus.OPEN: "신청 접수 중",
    RecruitStatus.STARTED: "신청 마감",
    RecruitStatus.UNDERFILLED: f"{MIN_SLOTS}팀 미만으로 무산",
    RecruitStatus.CANCELLED: "모집 취소",
}


def build_recruit_view(recruit: Recruit) -> LayoutView:
    header = [
        f"## {format_start(recruit.start)} 시범 스크림",
        f"모집 <@{recruit.creator_id}>",
    ]
    if recruit.note:
        header.append(escape_markdown(recruit.note))
    header.append(f"{_STATUS_LINE[recruit.status]}, `{len(recruit.confirmed())} / {recruit.slots}`팀")

    confirmed = recruit.confirmed()
    children = [
        TextDisplay(content="\n".join(header)),
        Separator(),
        TextDisplay(
            content="### 신청 팀\n" + (_team_lines(confirmed) or "_아직 신청한 팀이 없습니다._")
        ),
    ]
    waiting = recruit.waiting()
    if waiting:
        children.append(TextDisplay(content="### 예비\n" + _team_lines(waiting)))

    if recruit.status is RecruitStatus.OPEN:
        rid = recruit.recruit_id
        children.append(
            ActionRow(
                RecruitButton("apply", rid, label="신청", style=ButtonStyle.primary),
                RecruitButton("cancel", rid, label="취소", style=ButtonStyle.secondary),
                RecruitButton("close", rid, label="모집 취소", style=ButtonStyle.danger),
            )
        )

    accent = Color.green() if recruit.status in (RecruitStatus.OPEN, RecruitStatus.STARTED) else Color.dark_grey()
    view = LayoutView(timeout=None)
    view.add_item(Container(*children, accent_colour=accent))
    return view


def build_start_notice(recruit: Recruit) -> LayoutView:
    mentions = " ".join(f"<@{a.applicant_id}>" for a in recruit.confirmed())
    view = LayoutView(timeout=None)
    view.add_item(
        Container(
            TextDisplay(content=f"`{recruit.start:%H:%M}` 시범 스크림 시작 시각입니다.\n{mentions}"),
            accent_colour=Color.green(),
        )
    )
    return view


class ConfirmView(LayoutView):
    """ephemeral 확인 패널."""

    def __init__(
        self, body: str, confirm_label: str, on_confirm: Callable[[discord.Interaction], Awaitable[None]]
    ) -> None:
        super().__init__(timeout=60)
        self.on_confirm = on_confirm
        confirm = Button(label=confirm_label, style=ButtonStyle.danger)
        confirm.callback = self._confirm
        back = Button(label="돌아가기", style=ButtonStyle.secondary)
        back.callback = self._back
        self.add_item(
            Container(
                TextDisplay(content=body),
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
        from commands.ui.layout_helpers import info_view

        await interaction.response.edit_message(view=info_view("취소하지 않았습니다."))


class RecruitCreateModal(Modal):
    def __init__(self, on_submit_form: CreateSubmitHandler) -> None:
        super().__init__(title="시범 스크림 모집")
        self.on_submit_form = on_submit_form
        self.start_input = TextInput(
            label="시작 시각",
            placeholder="21:30 또는 12/20 21:30",
            min_length=3,
            max_length=11,
        )
        self.slots_input = TextInput(
            label=f"정원 ({MIN_SLOTS}~{MAX_SLOTS}팀)",
            default=str(MAX_SLOTS),
            min_length=1,
            max_length=1,
        )
        self.note_input = TextInput(
            label="메모",
            placeholder="예: 3라운드",
            required=False,
            max_length=NOTE_MAX,
        )
        self.add_item(self.start_input)
        self.add_item(self.slots_input)
        self.add_item(self.note_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.on_submit_form(
            interaction, self.start_input.value, self.slots_input.value, self.note_input.value
        )
