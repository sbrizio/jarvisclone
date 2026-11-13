"""Collaudo: servizio acceso N minuti con HUD e microfono collegati, schede che girano. RAM stabile, nessun errore.
Unità da misurare: JARVIS_UNIT (default jarvis-v2)."""
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

KEY = Path("/opt/collaudo/test.env").read_text().strip().split("=", 1)[1]
MINUTES = int(sys.argv[1]) if len(sys.argv) > 1 else 30
UNIT = os.environ.get("JARVIS_UNIT", "jarvis-v2")


def rss_mb() -> int:
    pid = subprocess.check_output(["systemctl", "show", "-p", "MainPID", "--value", UNIT], text=True).strip()
    return int(re.search(r"VmRSS:\s+(\d+)", Path(f"/proc/{pid}/status").read_text()).group(1)) // 1024


start = time.strftime("%Y-%m-%d %H:%M:%S")
errors, samples = [], []
with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"])
    page = b.new_page()
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"http://localhost:8001/?key={KEY}")
    page.wait_for_function("document.querySelector('#nodes').children.length > 0", timeout=40000)
    page.click("#mic")
    for minute in range(MINUTES):
        page.wait_for_timeout(60000)
        page.click(f'#tabs button[data-v="{("casa", "macchine", "memoria", "chat", "hud")[minute % 5]}"]')
        samples.append(rss_mb())
        print(minute + 1, samples[-1], "MB", flush=True)
    b.close()
log = subprocess.check_output(["journalctl", "-u", UNIT, "--since", start, "--no-pager", "-o", "cat"], text=True)
bad = [x[:160] for x in log.splitlines() if re.search(r"ERROR|Traceback|WARNING:", x)]
growth = samples[-1] - samples[min(4, len(samples) - 1)]
ok = not errors and not bad and growth < max(30, samples[4 if len(samples) > 4 else -1] * 0.1)
print("RAM dopo 5 min", samples[min(4, len(samples) - 1)], "fine", samples[-1], "crescita", growth, "MB")
print("errori pagina", errors[:5], "errori servizio", bad[:5], "ESITO", "OK" if ok else "FAIL")
sys.exit(0 if ok else 1)
