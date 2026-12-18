"""시간을 직접 정하는 시범 스크림 모집 모델."""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path

from models.application import Application, ApplicationError, ApplicationStatus
from models.storage import read_json, write_json
from utils.time import KST

MIN_SLOTS = 2
MAX_SLOTS = 8
MAX_OPEN = 5
MIN_LEAD = timedelta(minutes=5)
MAX_AHEAD = timedelta(days=7)
NOTE_MAX = 50
CLEANUP_AFTER_START = timedelta(hours=3)
CLEANUP_AFTER_CANCEL = timedelta(minutes=30)

_TIME = r"(?P<h>\d{1,2}):?(?P<m>\d{2})"
_PATTERN = re.compile(rf"^\s*(?:(?P<mo>\d{{1,2}})/(?P<d>\d{{1,2}})\s+)?{_TIME}\s*$")


class RecruitStatus(str, Enum):
    OPEN = "open"
    STARTED = "started"
    UNDERFILLED = "underfilled"
    CANCELLED = "cancelled"


def parse_start(raw: str, now: datetime) -> datetime:
    """`21:30`, `2130`, `12/20 21:30` 형식의 시작 시각을 KST datetime으로 바꾼다."""
    m = _PATTERN.match(raw or "")
    if not m:
        raise ApplicationError("시작 시각은 `21:30`이나 `12/20 21:30` 형식으로 적어주세요.")
    hour, minute = int(m["h"]), int(m["m"])
    if hour > 23 or minute > 59:
        raise ApplicationError("시작 시각은 `21:30`이나 `12/20 21:30` 형식으로 적어주세요.")
    now = now.astimezone(KST)
    try:
        if m["mo"]:
            start = now.replace(
                month=int(m["mo"]), day=int(m["d"]), hour=hour, minute=minute, second=0, microsecond=0
            )
            # 연말에 1월 날짜를 적으면 다음 해로 봄
            if start < now - timedelta(days=1):
                start = start.replace(year=now.year + 1)
        else:
            start = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if start <= now:
                start += timedelta(days=1)
    except ValueError:
        raise ApplicationError("없는 날짜입니다.") from None
    if start < now + MIN_LEAD:
        raise ApplicationError("시작 시각은 지금부터 5분 뒤 이후로 정해주세요.")
    if start > now + MAX_AHEAD:
        raise ApplicationError("7일 안의 시각만 정할 수 있습니다.")
    return start


def parse_slots(raw: str) -> int:
    text = (raw or "").strip()
    if not text:
        return MAX_SLOTS
    if not text.isdigit() or not MIN_SLOTS <= int(text) <= MAX_SLOTS:
        raise ApplicationError(f"정원은 {MIN_SLOTS}~{MAX_SLOTS}팀 사이로 적어주세요.")
    return int(text)


@dataclass
class Recruit:
    recruit_id: str
    creator_id: str
    start_at: str
    slots: int
    note: str
    created_at: str
    status: RecruitStatus = RecruitStatus.OPEN
    message_id: int | None = None
    notice_message_id: int | None = None
    cleanup_at: str | None = None
    applications: list[Application] = field(default_factory=list)

    @property
    def start(self) -> datetime:
        return datetime.fromisoformat(self.start_at)

    def active(self) -> list[Application]:
        return [a for a in self.applications if a.status is not ApplicationStatus.CANCELLED]

    def confirmed(self) -> list[Application]:
        return self.active()[: self.slots]

    def waiting(self) -> list[Application]:
        return self.active()[self.slots:]

    def by_user(self, applicant_id: str) -> Application | None:
        return next((a for a in self.active() if a.applicant_id == applicant_id), None)

    def to_dict(self) -> dict:
        return {
            "recruit_id": self.recruit_id,
            "creator_id": self.creator_id,
            "start_at": self.start_at,
            "slots": self.slots,
            "note": self.note,
            "created_at": self.created_at,
            "status": self.status.value,
            "message_id": self.message_id,
            "notice_message_id": self.notice_message_id,
            "cleanup_at": self.cleanup_at,
            "applications": [a.to_dict() for a in self.applications],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Recruit":
        return cls(
            recruit_id=data["recruit_id"],
            creator_id=data["creator_id"],
            start_at=data["start_at"],
            slots=data["slots"],
            note=data.get("note", ""),
            created_at=data["created_at"],
            status=RecruitStatus(data.get("status", "open")),
            message_id=data.get("message_id"),
            notice_message_id=data.get("notice_message_id"),
            cleanup_at=data.get("cleanup_at"),
            applications=[Application.from_dict(a) for a in data.get("applications", [])],
        )


@dataclass
class RecruitStore:
    path: Path
    recruits: list[Recruit] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> "RecruitStore":
        raw = read_json(path, default={})
        return cls(path=path, recruits=[Recruit.from_dict(r) for r in raw.get("recruits", [])])

    def save(self) -> None:
        write_json(self.path, {"recruits": [r.to_dict() for r in self.recruits]})

    def get(self, recruit_id: str) -> Recruit | None:
        return next((r for r in self.recruits if r.recruit_id == recruit_id), None)

    def open_recruits(self) -> list[Recruit]:
        return sorted(
            (r for r in self.recruits if r.status is RecruitStatus.OPEN), key=lambda r: r.start_at
        )

    def create(
        self, *, creator_id: str, start: datetime, slots: int, note: str, now: datetime
    ) -> Recruit:
        open_list = self.open_recruits()
        if any(r.creator_id == creator_id for r in open_list):
            raise ApplicationError("이미 올린 모집이 있습니다.\n그 모집이 끝난 뒤 다시 올려주세요.")
        if len(open_list) >= MAX_OPEN:
            raise ApplicationError(f"모집 중인 스크림이 {MAX_OPEN}개라 지금은 올릴 수 없습니다.")
        recruit = Recruit(
            recruit_id=uuid.uuid4().hex[:8],
            creator_id=creator_id,
            start_at=start.isoformat(),
            slots=slots,
            note=note.strip()[:NOTE_MAX],
            created_at=now.isoformat(),
        )
        self.recruits.append(recruit)
        self.save()
        return recruit

    def apply(
        self, recruit: Recruit, *, region: str, applicant_id: str, applicant_display: str, now: datetime
    ) -> Application:
        if recruit.status is not RecruitStatus.OPEN or now >= recruit.start:
            raise ApplicationError("신청이 마감된 모집입니다.")
        if recruit.by_user(applicant_id):
            raise ApplicationError("이미 신청했습니다.")
        if any(a.region == region for a in recruit.active()):
            raise ApplicationError(f"`{region}` 지역은 이미 신청되어 있습니다.")
        app = Application(
            team_id=str(uuid.uuid4()),
            region=region,
            applicant_id=applicant_id,
            applicant_display=applicant_display,
            applied_at=now.isoformat(),
            scrim_date=recruit.start.date().isoformat(),
        )
        recruit.applications.append(app)
        self.save()
        return app

    def cancel_application(self, recruit: Recruit, applicant_id: str, now: datetime) -> Application:
        if recruit.status is not RecruitStatus.OPEN or now >= recruit.start:
            raise ApplicationError("신청이 마감되어 취소할 수 없습니다.")
        app = recruit.by_user(applicant_id)
        if app is None:
            raise ApplicationError("등록된 신청이 없습니다.")
        app.status = ApplicationStatus.CANCELLED
        self.save()
        return app

    def cancel_recruit(self, recruit: Recruit, now: datetime) -> None:
        recruit.status = RecruitStatus.CANCELLED
        recruit.cleanup_at = (now + CLEANUP_AFTER_CANCEL).isoformat()
        self.save()

    def start_due(self, now: datetime) -> list[Recruit]:
        """시작 시각이 된 모집을 마감한다. 2팀 미만이면 열리지 않은 것으로 처리."""
        due = [r for r in self.open_recruits() if now >= r.start]
        for r in due:
            r.status = RecruitStatus.STARTED if len(r.confirmed()) >= MIN_SLOTS else RecruitStatus.UNDERFILLED
            r.cleanup_at = (r.start + CLEANUP_AFTER_START).isoformat()
        if due:
            self.save()
        return due

    def cleanup_due(self, now: datetime) -> list[Recruit]:
        return [
            r for r in self.recruits
            if r.cleanup_at and now >= datetime.fromisoformat(r.cleanup_at)
        ]

    def remove(self, recruit: Recruit) -> None:
        self.recruits = [r for r in self.recruits if r.recruit_id != recruit.recruit_id]
        self.save()
