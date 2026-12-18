"""시범 스크림 모집 채널: 게시판 메시지, 모집 글, 시작 알림, 자동 정리."""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from pathlib import Path
from typing import Optional

import discord
from discord.ext import tasks

from commands.ui.layout_helpers import error_view, info_view, success_view
from commands.ui.recruit_views import (
    CloseConfirmView,
    RecruitButton,
    RecruitCreateModal,
    build_board_view,
    build_own_recruit_view,
    build_recruit_view,
    build_start_notice,
)
from commands.ui.views import CancelConfirmView, check_cooldown
from config.settings import Settings
from models.application import ApplicationError
from models.recruit import TEAM_SLOTS, Recruit, RecruitStatus, RecruitStore, make_start
from services.discord_service import (
    fetch_message_safe,
    fetch_text_channel,
    load_message_id,
    save_message_id,
)
from utils.nickname import NicknameFormatError, parse as parse_nickname
from utils.time import now_kst

logger = logging.getLogger("kel-bot.recruit")

_UNKNOWN_INTERACTION = 10062
_NO_MENTIONS = discord.AllowedMentions.none()
# 봇이 꺼져 있다 늦게 켜졌으면 지난 시작 알림은 보내지 않음
NOTICE_GRACE = timedelta(minutes=15)


class RecruitController:
    def __init__(self, bot: discord.Client, settings: Settings) -> None:
        self.bot = bot
        self.settings = settings
        self.store = RecruitStore.load(settings.data_dir / "recruits.json")
        self.lock = asyncio.Lock()
        self._board_lock = asyncio.Lock()
        self._board_path: Path = settings.data_dir / "board_message.json"
        self._board: discord.Message | None = None
        self._channel: discord.TextChannel | None = None

    def register(self) -> None:
        RecruitButton.handler = self.handle_action
        self.bot.add_dynamic_items(RecruitButton)
        self.bot.add_listener(self.on_raw_message_delete)
        self.bot.add_listener(self.on_raw_bulk_message_delete)

    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) -> None:
        await self._posts_deleted(payload.channel_id, {payload.message_id})

    async def on_raw_bulk_message_delete(self, payload: discord.RawBulkMessageDeleteEvent) -> None:
        await self._posts_deleted(payload.channel_id, payload.message_ids)

    async def _posts_deleted(self, channel_id: int, message_ids: set[int]) -> None:
        # 관리자가 모집 글을 지우면 모집을 취소해 자리를 비운다. 기록은 정리 주기에 지운다
        if channel_id != self.settings.apply_channel_id:
            return
        async with self.lock:
            for recruit in self.store.open_recruits():
                if recruit.message_id in message_ids:
                    self.store.cancel_recruit(recruit, now_kst())
                    logger.info("[모집] %s 글이 지워져 모집 취소", recruit.recruit_id)

    async def setup(self) -> None:
        self._channel = await fetch_text_channel(self.bot, self.settings.apply_channel_id)
        message_id = load_message_id(self._board_path)
        message = await fetch_message_safe(self._channel, message_id) if message_id else None
        if message is None:
            await self._send_board()
        else:
            self._board = message
            await self.refresh_board()
        if not self.tick.is_running():
            self.tick.start()

    # 게시판 ---------------------------------------------------------------
    def _board_view(self) -> discord.ui.LayoutView:
        return build_board_view()

    async def _send_board(self) -> None:
        assert self._channel is not None
        async with self._board_lock:
            old = self._board
            self._board = await self._channel.send(view=self._board_view(), allowed_mentions=_NO_MENTIONS)
            save_message_id(self._board_path, self._board.id)
            if old is not None:
                try:
                    await old.delete()
                except discord.HTTPException:
                    logger.warning("이전 게시판 메시지 삭제 실패")

    async def refresh_board(self) -> None:
        board = self._board
        if board is None:
            return
        try:
            await board.edit(view=self._board_view(), allowed_mentions=_NO_MENTIONS)
        except (discord.NotFound, discord.Forbidden):
            # 편집하는 사이 _send_board가 게시판을 바꿨으면 다시 보내지 않음
            if self._board is board:
                self._board = None
                await self._send_board()

    async def _refresh_post(self, recruit: Recruit) -> None:
        assert self._channel is not None
        if recruit.message_id is None:
            return
        try:
            await self._channel.get_partial_message(recruit.message_id).edit(
                view=build_recruit_view(recruit), allowed_mentions=_NO_MENTIONS
            )
        except discord.NotFound:
            # 누군가 모집 글을 직접 지웠으면 모집도 끝낸다
            logger.info("[모집] %s 글이 지워져 모집 삭제", recruit.recruit_id)
            self.store.remove(recruit)

    # 버튼 ----------------------------------------------------------------
    async def handle_action(
        self, interaction: discord.Interaction, action: str, recruit_id: Optional[str]
    ) -> None:
        if interaction.channel_id != self.settings.apply_channel_id:
            return
        try:
            if not check_cooldown(interaction.user.id):
                await interaction.response.send_message(
                    view=info_view("잠시 후 다시 시도해주세요."), ephemeral=True
                )
                return
            if action == "create":
                own = next(
                    (r for r in self.store.open_recruits() if r.creator_id == str(interaction.user.id)),
                    None,
                )
                if own is not None:
                    await interaction.response.send_message(view=build_own_recruit_view(own), ephemeral=True)
                    return
                await interaction.response.send_modal(RecruitCreateModal(self._on_create, now_kst()))
                return
            recruit = self.store.get(recruit_id or "")
            if recruit is None:
                await interaction.response.send_message(
                    view=info_view("끝난 모집입니다."), ephemeral=True
                )
                return
            if action == "apply":
                await self._apply(interaction, recruit)
            elif action == "cancel":
                await self._cancel(interaction, recruit)
            elif action == "unapply":
                await self._cancel_application(interaction, recruit)
            elif action == "close":
                await self._close(interaction, recruit)
        except Exception as exc:  # noqa: BLE001
            if isinstance(exc, discord.NotFound) and exc.code == _UNKNOWN_INTERACTION:
                logger.warning("%s: interaction 만료", action)
                return
            logger.exception("%s 예외", action)
            if interaction.response.is_done():
                return
            try:
                await interaction.response.send_message(
                    view=error_view("처리 중 오류가 발생했습니다.\n잠시 후 다시 시도해주세요."),
                    ephemeral=True,
                )
            except discord.HTTPException:
                pass

    async def _on_create(
        self, interaction: discord.Interaction, day: str, hour: int, minute: int
    ) -> None:
        now = now_kst()
        try:
            start = make_start(day, hour, minute, now)
        except ApplicationError as exc:
            await interaction.response.send_message(view=info_view(str(exc)), ephemeral=True)
            return
        async with self.lock:
            try:
                recruit = self.store.create(
                    creator_id=str(interaction.user.id), start=start, now=now
                )
            except ApplicationError as exc:
                await interaction.response.send_message(view=info_view(str(exc)), ephemeral=True)
                return
            assert self._channel is not None
            try:
                message = await self._channel.send(
                    view=build_recruit_view(recruit), allowed_mentions=_NO_MENTIONS
                )
            except discord.HTTPException:
                self.store.remove(recruit)
                raise
            recruit.message_id = message.id
            self.store.save()
        # 모집 글이 바로 올라오므로 따로 답하지 않음
        await interaction.response.defer()
        # 게시판 버튼이 채널 맨 아래에 오도록 다시 보냄
        await self._send_board()
        logger.info(
            "[모집] %s %s, %s(%s)",
            recruit.recruit_id, recruit.start_at, interaction.user, interaction.user.id,
        )

    async def _apply(self, interaction: discord.Interaction, recruit: Recruit) -> None:
        member = interaction.user
        display_name = getattr(member, "display_name", None) or member.name
        try:
            parsed = parse_nickname(display_name)
        except NicknameFormatError as exc:
            await interaction.response.send_message(view=error_view(str(exc)), ephemeral=True)
            return
        async with self.lock:
            try:
                self.store.apply(
                    recruit,
                    region=parsed.region,
                    applicant_id=str(member.id),
                    applicant_display=display_name,
                    now=now_kst(),
                )
            except ApplicationError as exc:
                await interaction.response.send_message(view=info_view(str(exc)), ephemeral=True)
                return
            waiting = recruit.by_user(str(member.id)) in recruit.waiting()
        logger.info("[모집 신청] %s %s, %s(%s)", recruit.recruit_id, parsed.region, display_name, member.id)
        body = f"`{parsed.region}` 지역으로 신청했습니다."
        if waiting:
            body += f"\n{TEAM_SLOTS}팀이 이미 차서 신청을 예비 명단에 등록했습니다."
        await interaction.response.send_message(view=success_view(body), ephemeral=True)
        await self._refresh_post(recruit)

    async def _cancel(self, interaction: discord.Interaction, recruit: Recruit) -> None:
        if str(interaction.user.id) == recruit.creator_id and recruit.status is RecruitStatus.OPEN:
            applied = recruit.by_user(recruit.creator_id) is not None
            await interaction.response.send_message(
                view=build_own_recruit_view(recruit, applied=applied, again=False), ephemeral=True
            )
            return
        await self._cancel_application(interaction, recruit)

    async def _cancel_application(self, interaction: discord.Interaction, recruit: Recruit) -> None:
        app = recruit.by_user(str(interaction.user.id))
        if app is None:
            await interaction.response.send_message(
                view=info_view("등록된 신청이 없습니다."), ephemeral=True
            )
            return

        async def on_confirm(it: discord.Interaction) -> None:
            async with self.lock:
                try:
                    cancelled = self.store.cancel_application(recruit, str(it.user.id), now_kst())
                except ApplicationError as exc:
                    await it.response.edit_message(view=info_view(str(exc)))
                    return
            logger.info("[모집 취소] %s %s, %s", recruit.recruit_id, cancelled.region, it.user.id)
            await it.response.edit_message(
                view=success_view(f"`{cancelled.region}` 신청을 취소했습니다.")
            )
            await self._refresh_post(recruit)

        confirm_view = CancelConfirmView(region=app.region, on_confirm=on_confirm)
        await interaction.response.send_message(view=confirm_view, ephemeral=True)
        confirm_view.origin = interaction

    async def _close(self, interaction: discord.Interaction, recruit: Recruit) -> None:
        is_creator = str(interaction.user.id) == recruit.creator_id
        perms = getattr(interaction, "permissions", None)
        if not is_creator and not (perms and perms.manage_messages):
            await interaction.response.send_message(
                view=info_view("모집한 사람만 취소할 수 있습니다."), ephemeral=True
            )
            return

        async def on_confirm(it: discord.Interaction) -> None:
            async with self.lock:
                if recruit.status is not RecruitStatus.OPEN:
                    await it.response.edit_message(view=info_view("이미 끝난 모집입니다."))
                    return
                self.store.cancel_recruit(recruit, now_kst())
            logger.info("[모집 철회] %s, %s", recruit.recruit_id, it.user.id)
            await it.response.edit_message(view=success_view("모집을 취소했습니다."))
            await self._refresh_post(recruit)

        await interaction.response.send_message(view=CloseConfirmView(recruit, on_confirm), ephemeral=True)

    # 시작과 정리 -----------------------------------------------------------
    @tasks.loop(seconds=30)
    async def tick(self) -> None:
        try:
            await self._run_due()
        except Exception:
            logger.exception("[모집] 주기 처리 실패")

    async def _run_due(self) -> None:
        assert self._channel is not None
        now = now_kst()
        async with self.lock:
            started = self.store.start_due(now)
            cleanup = self.store.cleanup_due(now)
        for recruit in started:
            await self._refresh_post(recruit)
            if self.store.get(recruit.recruit_id) is None:
                continue
            late = now - recruit.start > NOTICE_GRACE
            if recruit.status is RecruitStatus.STARTED and recruit.message_id is not None and not late:
                try:
                    notice = await self._channel.send(
                        view=build_start_notice(recruit),
                        reference=self._channel.get_partial_message(recruit.message_id).to_reference(
                            fail_if_not_exists=False
                        ),
                        mention_author=False,
                        allowed_mentions=discord.AllowedMentions(
                            everyone=False, roles=False, users=True, replied_user=False
                        ),
                    )
                except discord.HTTPException:
                    logger.exception("[모집] %s 시작 알림 전송 실패", recruit.recruit_id)
                else:
                    recruit.notice_message_id = notice.id
                    self.store.save()
            logger.info("[모집 시작] %s %s, %d팀", recruit.recruit_id, recruit.status.value, len(recruit.confirmed()))
        for recruit in cleanup:
            failed = False
            for message_id in (recruit.message_id, recruit.notice_message_id):
                if message_id is None:
                    continue
                try:
                    await self._channel.get_partial_message(message_id).delete()
                except (discord.NotFound, discord.Forbidden):
                    pass
                except discord.HTTPException:
                    failed = True
                    logger.warning("[모집] %s 메시지 삭제 실패, 다음 주기에 재시도", recruit.recruit_id)
            if failed:
                continue
            async with self.lock:
                self.store.remove(recruit)
            logger.info("[모집 정리] %s", recruit.recruit_id)
        if any(r.notice_message_id for r in started):
            await self._send_board()

    @tick.before_loop
    async def _before_tick(self) -> None:
        await self.bot.wait_until_ready()
