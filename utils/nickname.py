"""닉네임 `지역) 닉네임` 형식 파싱과 지역 역할 검증."""
import re

_FORMAT_MESSAGE = "서버 닉네임을 `지역) 닉네임` 형식으로 설정해주세요."
_PATTERN = re.compile(r"^\s*([^)\s][^)]*?)\s*\)\s*\S")


class RegionError(ValueError):
    """닉네임 형식 위반이나 지역 역할 없음."""


def parse_region(display_name: str) -> str:
    """Discord 표시 닉네임에서 지역 추출.

    형식: `<지역>) <닉네임>`. 지역 뒤 `)` + 공백 0개 이상 + 닉네임.
    """
    m = _PATTERN.match(display_name)
    if not m:
        raise RegionError(_FORMAT_MESSAGE)
    return m.group(1)


def applicant_region(member) -> str:
    """신청자의 지역. 닉네임은 누구나 바꿀 수 있어 같은 이름의 서버 역할까지 확인."""
    region = parse_region(member.display_name)
    # discord.py는 모든 멤버의 roles에 @everyone을 넣음
    roles = {role.name for role in getattr(member, "roles", ())} - {"@everyone"}
    if region not in roles:
        raise RegionError(
            f"`{region}` 역할이 없어 신청할 수 없습니다.\n"
            "닉네임의 지역이 맞으면 서버 관리자에게 역할을 요청해주세요.\n"
            "틀리면 닉네임을 고친 뒤 다시 신청해주세요."
        )
    return region
