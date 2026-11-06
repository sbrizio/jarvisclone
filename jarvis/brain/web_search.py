"""Ricerca web con DuckDuckGo: niente chiave e niente quota. I risultati li marca come dati voice/tools.py."""
MAX_RESULTS = 5


def search(query: str) -> dict:
    from ddgs import DDGS
    hits = DDGS(timeout=10).text(query, region="it-it", max_results=MAX_RESULTS)
    lines = [f"{h.get('title', '')}: {h.get('body', '')} ({h.get('href', '')})" for h in hits or []]
    return {"status": "ok", "state": "\n".join(lines) or "Nessun risultato."}
