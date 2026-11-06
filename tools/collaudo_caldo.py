"""Collaudo E.3: apertura Live a caldo. Due sessioni vere: sveglia, sonno, sveglia con il codice di ripresa."""
import re
from pathlib import Path

from playwright.sync_api import sync_playwright

KEY = Path("/opt/collaudo/test.env").read_text().strip().split("=", 1)[1]
LOG = Path("/opt/jarvis-v2/logs/actions.log")
size = LOG.stat().st_size
with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"])
    page = b.new_page()
    page.goto(f"http://localhost:8001/?key={KEY}")
    page.wait_for_function("document.querySelector('#nodes').children.length > 0", timeout=40000)
    page.click("#mic")
    page.wait_for_function("!document.querySelector('#parla').disabled")
    page.wait_for_timeout(4000)
    for _ in range(2):
        page.click("#parla")
        page.wait_for_timeout(6000)
        page.click("#dormi")
        page.wait_for_timeout(2500)
    b.close()
print(re.findall(r"TIMING tempo (live_\S+)", LOG.read_bytes()[size:].decode(errors="replace")))
