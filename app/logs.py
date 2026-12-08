import logging
import re

SECRET_PATTERNS = [
    (re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"), "[github-token]"),
    (re.compile(r"github_pat_[A-Za-z0-9_]{20,}"), "[github-token]"),
    (re.compile(r"AIza[0-9A-Za-z_\-]{30,}"), "[api-key]"),
    (re.compile(r"eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+"), "[jwt]"),
    (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"), "[email]"),
    (re.compile(r"(?i)(password|secret|token)=\S+"), r"\1=[hidden]"),
]


def mask_pii(text: str) -> str:
    """Replace tokens, keys, emails and passwords with placeholders."""
    for pattern, replacement in SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class MaskingFilter(logging.Filter):
    """Logging filter that masks every message before it is written."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = mask_pii(record.getMessage())
        record.args = ()
        return True


def setup_logging() -> None:
    """Send masked logs to the console."""
    handler = logging.StreamHandler()
    handler.addFilter(MaskingFilter())
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(logging.INFO)
