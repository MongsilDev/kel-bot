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
        intents.message_content = False
        intents.members = True
        super().__init__(command_prefix="!kel_unused_", intents=intents, help_command=None)
        self.settings = settings
        self.schedule: Optional[ScheduleManager] = None
        self.dashboard: Optional[DashboardController] = None
        self.recruit: Optional[RecruitController] = None

    async def setup_hook(self) -> None:
        if self.settings.mode == "recruit":
            self.recruit = RecruitController(self, self.settings)
            self.recruit.register()
            return
        self.dashboard = None  # setup 후 채워짐

        async def on_draw(result):
            assert self.dashboard is not None
            await self.dashboard.announce_draw()

        async def on_state_changed():
            if self.dashboard is not None:
                await self.dashboard.refresh()

        async def on_deadline_cancelled():
            if self.dashboard is not None:
                await self.dashboard.announce_deadline_cancelled()

        async def on_reset():
            if self.dashboard is not None:
                await self.dashboard.recreate()

        self.schedule = ScheduleManager(
            settings=self.settings,
            data_dir=self.settings.data_dir,
            on_draw=on_draw,
            on_state_changed=on_state_changed,
            on_deadline_cancelled=on_deadline_cancelled,
            on_reset=on_reset,
        )
        self.dashboard = DashboardController(self, self.settings, self.schedule)
        self.dashboard.register_persistent_view()

    async def on_ready(self) -> None:
        logger.info("로그인 완료: %s (%s)", self.user, self.user.id if self.user else "?")
        if self.recruit is not None:
            try:
                await self.recruit.setup()
            except Exception:
                logger.exception("[모집] 초기 설정 실패")
            return
        assert self.schedule is not None and self.dashboard is not None
        try:
            await self.dashboard.setup()
        except Exception:
            logger.exception("[대시보드] 초기 설정 실패 - 스케줄러는 계속 가동")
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
