"""Filtro dei segreti: toglie password, token e chiavi dal testo prima che esca dalla VM.

shortcut: riconosce solo forme note (nome=valore, formati di token, valori del .env), una password scritta da sola
in un log passa; se ne compare una, si aggiunge qui la sua forma.
"""
import os
import re

MASK = "[SEGRETO]"
_NAME = r"[\w-]*(?:passw(?:or)?d|passphrase|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credential|client[_-]?key|dashboard[_-]?key|x-jarvis-key|cookie)[\w-]*"

_PATTERNS = [
    # chiavi private intere, anche su più righe (o tagliate alla fine dell'output)
    (re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)", re.S), MASK),
    (re.compile(r"\b(bearer|basic)\s+[\w.~+/=-]+", re.I), rf"\1 {MASK}"),
    (re.compile(r"\b([a-z][a-z0-9+.-]*://[^\s:/@]*):[^\s/@]+@", re.I), rf"\1:{MASK}@"),                # url con password
    (re.compile(rf"(--{_NAME}[=\s]+)\S+", re.I), rf"\1{MASK}"),                                        # opzioni a riga di comando
    (re.compile(r"(\bsshpass\s+-p\s*)\S+"), rf"\1{MASK}"),
    (re.compile(rf"""(\b{_NAME}["']?\s*[:=]\s*)(?:"[^"]*"|'[^']*'|\S+)""", re.I), rf"\1{MASK}"),      # nome=valore
    # formati noti: Google, Groq, OpenAI/OpenRouter, GitHub, Slack, AWS, JWT
    (re.compile(r"\b(?:AIza[\w-]{30,}|gsk_\w{20,}|sk-[\w-]{20,}|gh[pousr]_\w{20,}|xox[a-z]-[\w-]{10,}|AKIA[0-9A-Z]{16}"
                r"|eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{5,})\b"), MASK),
]
_LONG = re.compile(r"\b[A-Za-z0-9_-]{40,}\b")
_ENV = re.compile(r"(?:KEY|TOKEN|SECRET|PASSWORD)", re.I)


def _env_secrets() -> list[str]:
    # I valori veri del .env, così escono mascherati in qualunque forma compaiano; i più lunghi prima.
    return sorted((v for k, v in os.environ.items() if _ENV.search(k) and len(v) >= 8), key=len, reverse=True)


def _mask_long(m: re.Match) -> str:
    s = m.group()
    return MASK if re.search(r"\d", s) and re.search(r"[A-Za-z]", s) else s


def redact(text) -> str:
    out = "" if text is None else str(text)
    for value in _env_secrets():
        out = out.replace(value, MASK)
    for rx, repl in _PATTERNS:
        out = rx.sub(repl, out)
    return _LONG.sub(_mask_long, out)
