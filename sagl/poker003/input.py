"""Bounded, explicit framing for operator-supplied terminal input."""

from dataclasses import dataclass
import json
import re

from poker002.gateway import decode_response

END = ":end"
MAX_CHARS = 8192
MAX_LINES = 64
_FENCE = re.compile(r"\s*```(?:json)?\s*\Z", re.IGNORECASE)
_MARKUP = frozenset("{}[]")


class ReplyError(ValueError):
    pass


@dataclass(frozen=True)
class Frame:
    kind: str                   # paste, timeout, quit, eof, overflow
    raw: str                    # exact normalized stdin text up to the cap
    truncated: bool = False


def read_frame(stream):
    """Drain up to a full marker line; never consume part of the next frame."""
    kept = []
    remaining = MAX_CHARS
    over = False
    lines = 0
    continuation = False
    while True:
        chunk = stream.readline(MAX_CHARS + 1)
        if not chunk:
            return Frame("eof", "".join(kept), over)
        if not continuation and chunk.rstrip("\r\n") == END and chunk.endswith("\n"):
            raw = "".join(kept)
            if over:
                return Frame("overflow", raw, True)
            command = raw.strip()
            return Frame(command if command in {"timeout", "quit"} else "paste", raw)
        if not continuation:
            lines += 1
        continuation = not chunk.endswith("\n")
        if remaining > 0 and lines <= MAX_LINES:
            kept.append(chunk[:remaining])
        if len(chunk) > remaining or lines > MAX_LINES:
            over = True
        remaining = max(0, remaining - len(chunk))


def _check_wrapper(text):
    if any(c in _MARKUP for c in text) or "```" in text:
        raise ReplyError("ambiguous JSON wrapper")

    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            json.loads(line)
        except (ValueError, RecursionError):
            continue
        raise ReplyError("extra JSON value outside the response")


def parse_reply(raw):
    """Allow prose or one JSON fence around exactly one JSON object."""
    lines = raw.splitlines()
    fences = [i for i, line in enumerate(lines) if line.lstrip().startswith("```")]
    if fences:
        if (len(fences) != 2 or _FENCE.fullmatch(lines[fences[0]]) is None
                or lines[fences[1]].strip() != "```"):
            raise ReplyError("malformed or multiple code fences")
        begin, end = fences
        _check_wrapper("\n".join(lines[:begin] + lines[end + 1:]))
        candidate = "\n".join(lines[begin + 1:end]).strip()
        decode_response(candidate)
        return candidate

    start = raw.find("{")
    if start < 0:
        raise ReplyError("expected one JSON object")
    _check_wrapper(raw[:start])
    try:
        _, used = json.JSONDecoder().raw_decode(raw[start:])
    except (ValueError, RecursionError):
        raise ReplyError("malformed JSON object") from None
    _check_wrapper(raw[start + used:])
    candidate = raw[start:start + used]
    decode_response(candidate)
    return candidate


def current_reply(raw, request):
    candidate = parse_reply(raw)
    reply = decode_response(candidate)
    for key in ("version", "session_id", "hand_id", "turn_id", "request_id"):
        if reply[key] != request[key]:
            raise ReplyError("stale or duplicate reply; use the current request IDs")
    return candidate
