"""닉네임 `지역) 닉네임` 형식 파싱과 검증."""
import re

_FORMAT_MESSAGE = "서버 닉네임을 `지역) 닉네임` 형식으로 설정해주세요."
_PATTERN = re.compile(r"^\s*([^)\s][^)]*?)\s*\)\s*\S")


class NicknameFormatError(ValueError):
    """`지역) 닉네임` 형식 위반."""


def parse_region(display_name: str) -> str:
    """Discord 표시 닉네임에서 지역 추출.

    형식: `<지역>) <닉네임>`. 지역 뒤 `)` + 공백 0개 이상 + 닉네임.
    """
    m = _PATTERN.match(display_name)
    if not m:
        raise NicknameFormatError(_FORMAT_MESSAGE)
    return m.group(1)
