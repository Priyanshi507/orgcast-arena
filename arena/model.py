from dataclasses import dataclass, asdict
from datetime import datetime, timezone


def parse_ts(value):
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if dt else None


def utcnow():
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class PullRequest:
    repo: str
    number: int
    title: str
    author: str
    created_at: datetime
    closed_at: datetime | None
    merged_at: datetime | None

    @property
    def is_bot(self):
        return self.author.endswith("[bot]")

    def open_at(self, when):
        return self.created_at <= when and (self.closed_at is None or self.closed_at > when)

    def merged_by(self, when):
        return self.merged_at is not None and self.merged_at <= when

    def to_json(self):
        d = asdict(self)
        for k in ("created_at", "closed_at", "merged_at"):
            d[k] = iso(d[k])
        return d

    @classmethod
    def from_json(cls, d):
        return cls(
            repo=d["repo"],
            number=d["number"],
            title=d["title"],
            author=d["author"],
            created_at=parse_ts(d["created_at"]),
            closed_at=parse_ts(d["closed_at"]),
            merged_at=parse_ts(d["merged_at"]),
        )


def question_id(repo, number, asked_at):
    return f"{repo}#{number}@{asked_at.strftime('%Y-%m-%d')}"
