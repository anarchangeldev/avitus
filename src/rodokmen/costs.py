"""Token cost of Claude Code sessions, read from their transcripts (method of inventory 6).

One assistant message = one model call; streaming writes it as several lines with the same message id
(keep the line with the most output tokens, merge tool names). Weighted tokens = input + 0.1 × cache read
+ 2 × cache write + 5 × output.
"""

import json
import re
import statistics
from collections import Counter
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import cast

from pydantic import BaseModel, ConfigDict

from rodokmen.output import Output

WEIGHTS = {"input": 1.0, "cache_read": 0.1, "cache_write": 2.0, "output": 5.0}

type Json = dict[str, object]


class Call(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    session: str
    subagent: bool
    message_id: str
    timestamp: str
    model: str
    input: int
    cache_read: int
    cache_write: int
    output: int
    tools: tuple[str, ...]
    images: int


class ParseResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    calls: list[Call]
    skipped_lines: int


class Parts(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    input: float
    cache_read: float
    cache_write: float
    output: float


class SessionCost(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    session: str
    subagent: bool
    calls: int
    weighted: float
    context_median: int


class CostReport(Output):
    calls: int
    weighted: float
    parts: Parts
    per_session: list[SessionCost]
    per_tool: dict[str, int]
    images: int
    context_median: int
    skipped_lines: int = 0

    def as_text(self) -> str:
        lines = [
            f"volání {self.calls}, vážené tokeny {self.weighted / 1e6:.1f} M, medián kontextu {self.context_median}"
        ]
        lines += [
            f"  {s.session[:8]}{' (pomocník)' if s.subagent else ''}: {s.calls} volání, {s.weighted / 1e6:.2f} M"
            for s in self.per_session
        ]
        if self.skipped_lines:
            lines.append(f"přeskočeno {self.skipped_lines} nečitelných řádků přepisů")
        return "\n".join(lines)


def weighted(call: Call) -> float:
    return (
        WEIGHTS["input"] * call.input
        + WEIGHTS["cache_read"] * call.cache_read
        + WEIGHTS["cache_write"] * call.cache_write
        + WEIGHTS["output"] * call.output
    )


def context(call: Call) -> int:
    return call.input + call.cache_read + call.cache_write


def _obj(value: object) -> Json:
    return cast(Json, value) if isinstance(value, dict) else {}


def _list(value: object) -> list[object]:
    return cast(list[object], value) if isinstance(value, list) else []


def _int(value: object) -> int:
    return value if isinstance(value, int) else 0


def _str(value: object) -> str:
    return value if isinstance(value, str) else ""


class _Draft:
    def __init__(self, session: str, subagent: bool, line: Json) -> None:
        message = _obj(line.get("message"))
        self.session, self.subagent = session, subagent
        self.message_id = _str(message.get("id"))
        self.timestamp = _str(line.get("timestamp"))
        self.model = _str(message.get("model"))
        self.usage = _obj(message.get("usage"))
        self.tools: list[str] = []
        self.tool_ids: list[str] = []
        self.images = 0
        self.add_blocks(message)

    def add_blocks(self, message: Json) -> None:
        for block in map(_obj, _list(message.get("content"))):
            tool_id = _str(block.get("id"))
            if block.get("type") == "tool_use" and not (tool_id and tool_id in self.tool_ids):
                self.tools.append(_str(block.get("name")))
                self.tool_ids.append(tool_id)

    def merge(self, line: Json) -> None:
        message = _obj(line.get("message"))
        usage = _obj(message.get("usage"))
        if _int(usage.get("output_tokens")) >= _int(self.usage.get("output_tokens")):
            self.usage = usage
        self.add_blocks(message)

    def call(self) -> Call:
        return Call(
            session=self.session,
            subagent=self.subagent,
            message_id=self.message_id,
            timestamp=self.timestamp,
            model=self.model,
            input=_int(self.usage.get("input_tokens")),
            cache_read=_int(self.usage.get("cache_read_input_tokens")),
            cache_write=_int(self.usage.get("cache_creation_input_tokens")),
            output=_int(self.usage.get("output_tokens")),
            tools=tuple(self.tools),
            images=self.images,
        )


def _images(block: Json) -> int:
    return sum(1 for item in map(_obj, _list(block.get("content"))) if item.get("type") == "image")


def parse_transcript(path: Path) -> ParseResult:
    subagent_file = path.parent.name == "subagents"
    session_from_path = path.parent.parent.name if subagent_file else path.stem
    drafts: dict[str, _Draft] = {}
    by_tool_id: dict[str, _Draft] = {}
    last: _Draft | None = None
    skipped = 0
    with path.open("rb") as lines:  # bytes: a session still writing can cut a multi-byte character in half
        for number, raw in enumerate(lines):
            if not raw.strip():
                continue
            try:
                line = _obj(json.loads(raw.decode("utf-8")))
            except (UnicodeDecodeError, json.JSONDecodeError):
                skipped += 1
                continue
            kind = line.get("type")
            if kind == "assistant":
                # without an id the line cannot be matched to its stream: count it as a call of its own
                message_id = _str(_obj(line.get("message")).get("id")) or f"\0line {number}"
                draft = drafts.get(message_id)
                if draft is None:
                    session = _str(line.get("sessionId")) or session_from_path
                    draft = _Draft(session, subagent_file or line.get("isSidechain") is True, line)
                    drafts[message_id] = draft
                else:
                    draft.merge(line)
                by_tool_id.update((tool_id, draft) for tool_id in draft.tool_ids)
                last = draft
            elif kind == "user":
                for block in map(_obj, _list(_obj(line.get("message")).get("content"))):
                    if block.get("type") == "tool_result":
                        owner = by_tool_id.get(_str(block.get("tool_use_id")), last)
                        if owner is not None:
                            owner.images += _images(block)
    return ParseResult(calls=[d.call() for d in drafts.values()], skipped_lines=skipped)


def _median(values: Iterable[int]) -> int:
    data = list(values)
    return int(statistics.median(data)) if data else 0


def summarize(calls: Sequence[Call], skipped_lines: int = 0) -> CostReport:
    sessions: dict[tuple[str, bool], list[Call]] = {}
    for call in calls:
        sessions.setdefault((call.session, call.subagent), []).append(call)
    per_session = sorted(
        (
            SessionCost(
                session=s,
                subagent=sub,
                calls=len(cs),
                weighted=sum(map(weighted, cs)),
                context_median=_median(map(context, cs)),
            )
            for (s, sub), cs in sessions.items()
        ),
        key=lambda s: -s.weighted,
    )
    tools = Counter(tool for call in calls for tool in call.tools)
    return CostReport(
        calls=len(calls),
        weighted=sum(map(weighted, calls)),
        parts=Parts(
            input=sum(c.input for c in calls) * WEIGHTS["input"],
            cache_read=sum(c.cache_read for c in calls) * WEIGHTS["cache_read"],
            cache_write=sum(c.cache_write for c in calls) * WEIGHTS["cache_write"],
            output=sum(c.output for c in calls) * WEIGHTS["output"],
        ),
        per_session=per_session,
        per_tool=dict(tools.most_common()),
        images=sum(c.images for c in calls),
        context_median=_median(map(context, calls)),
        skipped_lines=skipped_lines,
    )


def transcript_dirs(project_dir: Path) -> tuple[Path, ...]:
    """~/.claude/projects/<project path, every character but a letter or digit replaced by ->, and the name older
    Claude Code used (only separators replaced, dots kept) when it differs; a project may have transcripts in both."""
    base = Path.home() / ".claude" / "projects"
    path = str(project_dir.resolve())
    return tuple(dict.fromkeys((base / re.sub(r"[^A-Za-z0-9]", "-", path), base / re.sub(r"[/\\:]", "-", path))))


def find_transcripts(project_dir: Path) -> list[Path]:
    return sorted(
        p for base in transcript_dirs(project_dir) for p in (*base.glob("*.jsonl"), *base.glob("*/subagents/*.jsonl"))
    )
