"""Collaudo E.4: screenshot dell'HUD alle tre misure, console senza errori, ogni pannello con dati. Python del venv di prova."""
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

KEY = os.environ.get("JARVIS_TEST_KEY") or Path("/opt/collaudo/test.env").read_text().strip().split("=", 1)[1]
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8001"
OUT = Path(__file__).resolve().parent.parent / "collaudo"
OUT.mkdir(exist_ok=True)
SIZES = {"1920x1080": (1920, 1080), "1280x720": (1280, 720), "orangepi-1024x600": (1024, 600),
         "tablet-orizzontale": (1180, 820), "tablet-verticale": (820, 1180), "mobile": (390, 844)}
SCROLLS = ("mobile", "tablet-verticale")      # sotto i 1000 px di larghezza la pagina scorre in verticale
PANELS = ("nodes", "guests", "nas", "voce", "attese", "ha", "term", "log")

bad = 0
with sync_playwright() as p:
    b = p.chromium.launch()
    for name, (w, h) in SIZES.items():
        touch = name in SCROLLS
        page = b.new_page(viewport={"width": w, "height": h}, has_touch=touch, is_mobile=name == "mobile")
        errors = []
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{BASE}/?key={KEY}")
        page.wait_for_function("document.querySelector('#nodes').children.length > 0", timeout=40000)
        page.wait_for_timeout(1000)
        page.screenshot(path=str(OUT / f"hud-{name}.png"), full_page=touch)
        empty = [x for x in PANELS if not page.locator(f"#{x}").inner_text().strip()]
        wide = page.evaluate("document.documentElement.scrollWidth > innerWidth")
        clipped = [] if touch else page.evaluate(
            "[...document.querySelectorAll('.panel:not(.grow)')].filter(e=>e.scrollHeight>e.clientHeight+2).map(e=>e.innerText.slice(0,20))")
        tall = not touch and page.evaluate("document.documentElement.scrollHeight > innerHeight + 1")
        clipped += [] if touch else page.evaluate(
            "document.querySelector('#cambtn').getBoundingClientRect().bottom > document.querySelector('#mid-reactor').getBoundingClientRect().bottom ? ['bottoni'] : []")
        if name == "mobile" and not page.locator("#talk").is_visible():
            clipped.append("pulsante Parla")
        ok = not (errors or empty or wide or clipped or tall)
        bad += not ok
        print(name, "OK" if ok else "FAIL", {"errori": errors[:3], "vuoti": empty, "larga": wide, "tagliati": clipped, "alta": tall})
        page.close()
    b.close()
sys.exit(1 if bad else 0)
