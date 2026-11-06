"""Collaudo E.2: Chromium headless con microfono finto dal file. Wake word, audio di risposta, tempi. Una sessione Live vera."""
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

KEY = Path("/opt/collaudo/test.env").read_text().strip().split("=", 1)[1]
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8001"
WAV = "/opt/collaudo/hey-jarvis.wav"
LOG = Path("/opt/jarvis-v2/logs/actions.log")
# Niente involucri attorno al WebSocket: il bip dice la sveglia, la prima riproduzione dice l'audio.
HOOK = """
window.__t = {};
const O = BaseAudioContext.prototype.createOscillator;
BaseAudioContext.prototype.createOscillator = function () { window.__t.wake ??= performance.now(); return O.call(this); };
const B = BaseAudioContext.prototype.createBuffer;
BaseAudioContext.prototype.createBuffer = function (c, n, r) {
  window.__t.audio ??= performance.now(); window.__t.bytes = (window.__t.bytes || 0) + n * 2; return B.call(this, c, n, r);
};
"""


def attempt(p):
    b = p.chromium.launch(args=["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
                                f"--use-file-for-fake-audio-capture={WAV}%noloop"])
    page = b.new_page()
    page.add_init_script(HOOK)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{BASE}/?key={KEY}")
    page.wait_for_function("document.querySelector('#nodes').children.length > 0", timeout=40000)
    page.click("#mic")
    t = {}
    for _ in range(70):
        page.wait_for_timeout(500)
        t = page.evaluate("window.__t")
        if t.get("audio"):
            page.wait_for_timeout(4000)
            t = page.evaluate("window.__t")
            break
    state = page.locator("#stato").inner_text()
    voice = page.locator("#voce").inner_text().replace("\n", " ")
    page.click("#dormi")
    page.wait_for_timeout(1500)
    b.close()
    return t, errors, state, voice


size = LOG.stat().st_size
with sync_playwright() as p:
    for n in range(1, 4):               # la voce sintetica sveglia a volte sì a volte no; senza sveglia Gemini non si tocca
        t, errors, state, voice = attempt(p)
        print("tentativo", n, "sveglia" if t.get("wake") else "nessuna sveglia")
        if t.get("wake"):
            break

new = LOG.read_bytes()[size:].decode(errors="replace").splitlines()
times = [m.group(1) for line in new if (m := re.search(r" TIMING tempo (\S+)", line))]
print("wake word:", "OK" if t.get("wake") else "FAIL")
print("audio ricevuto:", t.get("bytes", 0), "byte")
print("da sveglia a primo audio:", round((t["audio"] - t["wake"]) / 1000, 2) if t.get("audio") and t.get("wake") else None, "s")
print("registro:", times)
print("errori pagina:", errors, "| stato:", state, "|", voice)
print("frasi:", [re.sub(r"^\S+ \S+ TRANSCRIPT ", "", x)[:110] for x in new if "TRANSCRIPT" in x])
sys.exit(0 if t.get("wake") and t.get("audio") and not errors else 1)
