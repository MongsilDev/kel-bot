"""Discord 채널/메시지 헬퍼."""
from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from pathlib import Path

import discord

from models.storage import read_json, write_json

logger = logging.getLogger("kel-bot.discord_service")


def load_message_id(path: Path) -> int | None:
    raw = read_json(path, default={})
    value = raw.get("message_id")
    return int(value) if value else None


def save_message_id(path: Path, message_id: int) -> None:
    write_json(path, {"message_id": message_id})


async def fetch_text_channel(bot: discord.Client, channel_id: int) -> discord.TextChannel:
    channel = bot.get_channel(channel_id)
    if channel is None:
        channel = await bot.fetch_channel(channel_id)
    if not isinstance(channel, discord.TextChannel):
        raise RuntimeError(f"채널 {channel_id}은 텍스트 채널이 아닙니다.")
    return channel


class FailureStreak:
    """연속 실패 횟수. 실패가 이어지면 ERROR로 한 번 남겨 Sentry에 알린다."""

    ALERT_AFTER = 5

    def __init__(self, name: str) -> None:
        self.name = name
        self.count = 0

    def failed(self) -> None:
        self.count += 1
        level = logging.ERROR if self.count == self.ALERT_AFTER else logging.WARNING
        logger.log(level, "%s 실패, 연속 %d회째. 재시도 예정", self.name, self.count, exc_info=True)

    def succeeded(self) -> None:
        self.count = 0


class StickyMessage:
    """채널에 하나만 두는 봇 메시지. 실패한 전송, 수정, 삭제는 retry()에서 재시도"""

    def __init__(
        self,
        bot: discord.Client,
        channel_id: int,
        path: Path,
        build_view: Callable[[], discord.ui.LayoutView],
        name: str,
    ) -> None:
        self.bot = bot
        self.channel_id = channel_id
        self.path = path
        self.build_view = build_view
        self.name = name
        self.message_id = load_message_id(path)
        self._lock = asyncio.Lock()
        self._edit_due = False
        self._resend_due = False
        self._leftover: set[int] = set()
        self._failures = FailureStreak(f"{name} 갱신")

    async def refresh(self) -> None:
        """현재 상태로 수정한다. 메시지가 없으면 새로 보낸다."""
        self._edit_due = True
        await self._sync()

    async def resend(self) -> None:
        """채널 맨 아래에 새로 보내고 기존 메시지를 지운다."""
        self._resend_due = True
        await self._sync()

    async def retry(self) -> None:
        if self._edit_due or self._resend_due or self._leftover:
            await self._sync()

    def mark_deleted(self, channel_id: int, message_ids: set[int]) -> None:
        # 바로 다시 보내면 자동 삭제 봇과 끝없이 반복하므로 다음 retry()에 맡김
        if channel_id == self.channel_id and self.message_id in message_ids:
            logger.warning("%s 메시지가 지워져 다시 보낼 예정", self.name)
            self.message_id = None
            self._edit_due = True

    async def _sync(self) -> None:
        async with self._lock:
            edit, resend = self._edit_due, self._resend_due
            # 화면을 만들기 전에 내려야 처리 중 들어온 변경이 다음 차례에 반영됨
            self._edit_due = self._resend_due = False
            try:
                if resend:
                    await self._send()
                elif edit:
                    await self._edit()
                edit = resend = False
                await self._delete_leftover()
            except Exception:
                self._edit_due |= edit
                self._resend_due |= resend
                self._failures.failed()
            else:
                self._failures.succeeded()

    async def _edit(self) -> None:
        if self.message_id is not None:
            channel = await fetch_text_channel(self.bot, self.channel_id)
            try:
                await channel.get_partial_message(self.message_id).edit(view=self.build_view())
                return
            except discord.NotFound:
                logger.warning("%s 메시지가 없어 새로 전송", self.name)
                self.message_id = None
            except discord.Forbidden:
                logger.warning("%s 메시지를 수정할 권한이 없어 새로 전송", self.name)
        await self._send()

    async def _send(self) -> None:
        channel = await fetch_text_channel(self.bot, self.channel_id)
        old_id = self.message_id
        try:
            message = await channel.send(
                view=self.build_view(), allowed_mentions=discord.AllowedMentions.none()
            )
        except Exception:
            # 새로 보내지 못하는 동안에도 기존 메시지는 현재 상태를 보여 줌
            if old_id is not None:
                with contextlib.suppress(discord.HTTPException):
                    await channel.get_partial_message(old_id).edit(view=self.build_view())
            raise
        self.message_id = message.id
        if old_id is not None:
            self._leftover.add(old_id)
        save_message_id(self.path, message.id)
        logger.info("%s 메시지 전송: %s", self.name, message.id)

    async def _delete_leftover(self) -> None:
        if not self._leftover:
            return
        channel = await fetch_text_channel(self.bot, self.channel_id)
        for message_id in list(self._leftover):
            with contextlib.suppress(discord.NotFound, discord.Forbidden):
                await channel.get_partial_message(message_id).delete()
            self._leftover.discard(message_id)
