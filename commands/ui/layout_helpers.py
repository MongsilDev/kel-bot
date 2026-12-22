"""LayoutView 빌더 헬퍼."""
from __future__ import annotations

import logging

import discord
from discord.ui import Container, LayoutView, TextDisplay

logger = logging.getLogger("kel-bot.views")

_UNKNOWN_INTERACTION = 10062


def _build(body: str, accent: discord.Color) -> LayoutView:
    view = LayoutView()
    view.add_item(Container(TextDisplay(content=body), accent_colour=accent))
    return view


def info_view(body: str) -> LayoutView:
    return _build(body, discord.Color.blurple())


def success_view(body: str) -> LayoutView:
    return _build(body, discord.Color.green())


def error_view(body: str) -> LayoutView:
    return _build(body, discord.Color.red())


async def report_error(interaction: discord.Interaction, name: str, exc: Exception) -> None:
    """버튼과 모달 처리 중 난 예외를 기록하고 누른 사람에게 안내."""
    if isinstance(exc, discord.NotFound) and exc.code == _UNKNOWN_INTERACTION:
        # 3초 응답 기한이 지난 interaction은 어떤 응답도 404라 오류 안내를 보내지 않음
        elapsed = (discord.utils.utcnow() - interaction.created_at).total_seconds()
        logger.warning("%s: interaction 만료, 클릭 뒤 %.1f초", name, elapsed)
        return
    logger.error("%s 예외", name, exc_info=exc)
    if interaction.response.is_done():
        return
    try:
        await interaction.response.send_message(
            view=error_view("처리 중 오류가 발생했습니다.\n잠시 후 다시 시도해주세요."),
            ephemeral=True,
        )
    except discord.HTTPException as send_exc:
        logger.warning("%s: 오류 안내 전송 실패 %s", name, send_exc)
