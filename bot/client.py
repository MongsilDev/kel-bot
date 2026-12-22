"""kelbot 클라이언트."""
from __future__ import annotations

import logging
from typing import Optional

import discord
from discord.ext import commands

from commands.dashboard import DashboardController
from commands.recruit import RecruitController
from config.settings import Settings
from models.schedule_manager import ScheduleManager

logger = logging.getLogger("kel-bot.client")

# 음성 기능을 쓰지 않아 PyNaCl, davey 미설치 경고를 끔
discord.VoiceClient.warn_nacl = False
discord.VoiceClient.warn_dave = False


class KelBot(commands.Bot):
    """KEL 스크림 봇. 슬래시 명령어 없는 대시보드 전용."""

    def __init__(self, settings: Settings) -> None:
        intents = discord.Intents.default()
        super().__init__(
            command_prefix="!kel_unused_",
            intents=intents,
            help_command=None,
            # 지역명과 닉네임은 누구나 정하는 값이라 필요한 전송에서만 멘션을 켬
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.settings = settings
        self.schedule: Optional[ScheduleManager] = None
        self.dashboard: Optional[DashboardController] = None
        self.recruit: Optional[RecruitController] = None

    async def setup_hook(self) -> None:
        if self.settings.mode == "recruit":
            self.recruit = RecruitController(self, self.settings)
            self.recruit.register()
            return
        self.schedule = ScheduleManager(
            settings=self.settings,
            data_dir=self.settings.data_dir,
            on_state_changed=lambda: self.dashboard.refresh(),
            on_reset=lambda: self.dashboard.recreate(),
        )
        self.dashboard = DashboardController(self, self.settings, self.schedule)
        self.dashboard.register_persistent_view()

    async def on_message(self, message: discord.Message) -> None:
        """텍스트 명령을 처리하지 않음. 기본 동작은 모르는 명령을 오류로 남겨, DM으로 보낸 글이 Sentry 이슈 제목이 됨"""

    async def on_ready(self) -> None:
        logger.info("로그인 완료: %s (%s)", self.user, self.user.id if self.user else "?")
        if self.recruit is not None:
            await self.recruit.setup()
            return
        assert self.schedule is not None and self.dashboard is not None
        await self.dashboard.setup()
        try:
            await self.schedule.catch_up()
        except Exception:
            logger.exception("[스케줄] 재시작 보정 실패 - 스케줄러는 계속 가동")
        self.schedule.start()
        s = self.settings
        logger.info(
            "스케줄러 가동: %02d:00 리셋, %02d:%02d 추첨, %02d:00 데드라인 KST",
            s.reset_hour, s.draw_hour, s.draw_minute, s.deadline_hour,
        )
