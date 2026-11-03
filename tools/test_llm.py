"""Prova manuale dei servizi LLM VERI (usa la rete e le chiavi del .env). Non fa parte di pytest.

Uso (dalla cartella del v2, con il .env caricato):
  set -a; . ./.env; set +a; JARVIS_ROOT=$PWD venv/bin/python tools/test_llm.py [--models]
"""
import os
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis import llm  # noqa: E402

TOOL = [{"type": "function", "function": {"name": "esegui_azione", "description": "Azione su un'entità",
         "parameters": {"type": "object", "properties": {"entity_id": {"type": "string"}, "azione": {"type": "string"}},
                        "required": ["entity_id", "azione"]}}}]

for p in llm.providers():
    base = p["base_url"].rstrip("/")
    h = {"Authorization": f"Bearer {os.environ[p['key_env']]}"}
    if "--models" in sys.argv:
        try:
            ids = sorted(m["id"] for m in requests.get(base + "/models", headers=h, timeout=20).json().get("data", []))
            print(f"\n== {p['name']} ({len(ids)} modelli)\n  " + "\n  ".join(ids[:60]))
        except Exception as e:
            print(p["name"], "errore:", e)
        continue
    t = time.time()
    try:
        r = requests.post(base + "/chat/completions", headers={**h, "Content-Type": "application/json"},
                          json={"model": p["model"], "max_tokens": 300, "tools": TOOL,
                                "messages": [{"role": "user", "content": "Spegni light.luci_soggiorno"}]}, timeout=30)
        if r.ok:
            m, u = r.json()["choices"][0]["message"], r.json().get("usage", {})
            print(f"{p['name']:<11} {p['model']:<34} usa gli strumenti: {'SI' if m.get('tool_calls') else 'NO'}"
                  f"   token: {u.get('total_tokens', '?')}   {time.time() - t:.1f}s")
        else:
            print(f"{p['name']:<11} {p['model']:<34} HTTP {r.status_code}: {r.text[:120]}")
    except Exception as e:
        print(p["name"], "errore:", e)
