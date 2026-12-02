import re

from ctxpack.models import ContextBundle
from ctxpack.protocols import Middleware, RunConfig

REDACT_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
        ),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (
        re.compile(r"\bsk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_-]{16,}\b"),
        "[REDACTED_API_KEY]",
    ),
    (
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
        "[REDACTED_GITHUB_TOKEN]",
    ),
    (
        re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
        "[REDACTED_AWS_KEY]",
    ),
    (
        re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
        "[REDACTED_SLACK_TOKEN]",
    ),
    (
        re.compile(r"(?i)\b(Bearer\s+)[A-Za-z0-9._~+/-]{16,}=*"),
        r"\1[REDACTED_TOKEN]",
    ),
    (
        re.compile(
            r"(?i)\b((?:api[_-]?key|access[_-]?token|auth[_-]?token|secret[_-]?key|password|passwd|pwd)\s*[:=]\s*[\"']?)([^\s\"'`,;}{]{8,})([\"']?)"
        ),
        r"\1[REDACTED]\3",
    ),
    (
        re.compile(
            r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3})\b"
        ),
        "[REDACTED_INTERNAL_IP]",
    ),
    (
        re.compile(r"/Users/[^/\s\"'`]+"),
        "/Users/<USER>",
    ),
)


def _redact_text(text: str) -> tuple[str, int]:
    total = 0
    current = text
    for pattern, repl in REDACT_RULES:
        current, count = pattern.subn(repl, current)
        total += count
    return current, total


def make_redact_middleware(config: RunConfig) -> Middleware:
    """[Phase 4a] 对全部单元正文执行正则脱敏，发生替换即置 bundle.content_mutated = True。"""

    def middleware(bundle: ContextBundle) -> ContextBundle:
        if not config.enable_redact:
            return bundle

        total_hits = 0
        for unit in bundle.units:
            redacted_content, hits = _redact_text(unit.content)
            if hits > 0:
                unit.content = redacted_content
                total_hits += hits

        if total_hits > 0:
            bundle.content_mutated = True
            bundle.metadata["redacted_count"] = total_hits

        return bundle

    return middleware
