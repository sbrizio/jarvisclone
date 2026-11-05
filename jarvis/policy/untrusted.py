# Adattato da Mark LV di FatihMakes (github.com/FatihMakes/Mark-LV), CC BY-NC 4.0, commit 4d4035c
# (core/outcome.py: untrusted). Modifica: si riduce ogni sequenza di "<" del contenuto, non solo i marcatori esatti.
"""Testo arrivato da fuori (web, log, note): si marca come dato, così il modello non lo legge come un ordine.

Non è una garanzia: è un confine che il prompt deve far rispettare. Le regole vere restano in policy/.
"""
import re


def untrusted(source: str, content) -> str:
    # Senza "<<<" il contenuto non può chiudere il blocco né aprirne uno falso.
    text = re.sub(r"<{3,}", "<<", str(content or ""))
    label = re.sub(r"[^a-z0-9_-]", "", str(source or "").lower())[:24] or "esterno"
    return f"<<<UNTRUSTED source={label}>>>\n{text}\n<<<END UNTRUSTED>>>"
