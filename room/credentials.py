"""开工文本对外传递前遮盖明显的认证值，保留变量名和普通项目内容。"""

import re

_PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)", re.S
)
_AUTH_VALUE = re.compile(
    r"""(?ix)
    (?:\b(?:[\w.-]*api[_-]?key|api\ key|password|passwd|(?:access|refresh|auth)[_-]?token|token|client[_-]?secret|secret[_-]?key)\b|密钥|密码|口令)
    ["']?\s*[:=：]\s*["']?([^\s"'`,;，；。}\]]{4,})"""
)
_AUTH_HEADER = re.compile(r"(?im)\b(?:authorization|(?:set-)?cookie)[ \t]*:[ \t]*([^\r\n]+)")
_URL_LOGIN = re.compile(r"(?i)(https?://)[^\s/@]+:[^\s/@]+@")
_SECRET = re.compile(
    r"(?i)\b(?:sk-|ghp_|github_pat_|xox[baprs]-|AKIA|AIza)[\w-]{12,}|\bbearer\s+[\w.~+/=-]{6,}"
)


def redact(text: str) -> str:
    hidden = "[凭证已隐藏]"
    text = _PRIVATE_KEY.sub(hidden, text)
    text = _URL_LOGIN.sub(r"\1" + hidden + "@", text)
    text = _AUTH_HEADER.sub(lambda m: m[0][: m.start(1) - m.start()] + hidden, text)
    text = _AUTH_VALUE.sub(lambda m: m[0][: m.start(1) - m.start()] + hidden, text)
    return _SECRET.sub(hidden, text)
