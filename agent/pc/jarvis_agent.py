"""Agent di Jarvis per Windows e Mac. Solo libreria standard di Python 3.10+.

Parte al login nella sessione dell'utente (Utilità di pianificazione su Windows, LaunchAgent su Mac), così può aprire
programmi sul suo schermo. Si collega lui alla VM: sul computer non si apre nessuna porta. Il canale è HTTPS con il
certificato verificato dalla CA di Jarvis (ca.crt accanto a questo file); il token del computer sta in token.txt,
leggibile solo dall'utente, e si revoca dalla dashboard.

Uso:  python jarvis_agent.py --enroll 123456 --name pc-windows     (una volta, codice dalla dashboard)
      python jarvis_agent.py                                       (ciclo normale)
"""
import argparse
import base64
import json
import os
import platform
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVER = (HERE / "server.txt").read_text().strip() if (HERE / "server.txt").exists() else "https://192.168.1.230"
TOKEN_FILE = HERE / "token.txt"
MAC = platform.system() == "Darwin"
TIMEOUT = 60
CTX = ssl.create_default_context(cafile=str(HERE / "ca.crt"))      # solo la CA di Jarvis: niente MITM in casa


def call(path: str, body: dict | None = None, token: str | None = None, timeout: float = 40):
    req = urllib.request.Request(SERVER + path, method="POST" if body is not None else "GET",
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", **({"X-Jarvis-Agent": token} if token else {})})
    with urllib.request.urlopen(req, context=CTX, timeout=timeout) as r:
        return r.status, (json.loads(r.read() or b"null") if r.status != 204 else None)


def run(args: list[str], timeout: int = TIMEOUT) -> tuple[bool, str]:
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode == 0, (r.stdout + r.stderr).strip()[-4000:] or "fatto"
    except subprocess.TimeoutExpired:
        return False, f"tempo scaduto dopo {timeout} secondi"
    except OSError as e:
        return False, str(e)


def detach(args: list[str]) -> tuple[bool, str]:
    """Programmi e terminali: partono e restano aperti, l'agent non li aspetta."""
    try:
        subprocess.Popen(args, close_fds=True, creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
        return True, "aperto"
    except OSError as e:
        return False, str(e)


def ps(script: str) -> list[str]:
    return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script]


def screenshot() -> tuple[bool, str, str | None]:
    path = Path(tempfile.gettempdir()) / "jarvis-screenshot.png"
    if MAC:
        ok, out = run(["screencapture", "-x", str(path)])
    else:
        ok, out = run(ps(
            "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
            "$b=[System.Windows.Forms.SystemInformation]::VirtualScreen;"
            "$i=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
            "$g=[System.Drawing.Graphics]::FromImage($i);$g.CopyFromScreen($b.Left,$b.Top,0,0,$i.Size);"
            f"$i.Save('{path}',[System.Drawing.Imaging.ImageFormat]::Png)"))
    if not ok or not path.exists():
        return False, out, None
    data = base64.b64encode(path.read_bytes()).decode()
    path.unlink(missing_ok=True)
    return True, "screenshot fatto", data


def volume(arg: str) -> tuple[bool, str]:
    if MAC:
        script = {"su": "set volume output volume ((output volume of (get volume settings)) + 10)",
                  "giù": "set volume output volume ((output volume of (get volume settings)) - 10)",
                  "muto": "set volume with output muted"}.get(arg.replace("giu", "giù"), f"set volume output volume {int(arg)}")
        return run(["osascript", "-e", script])
    if arg.isdigit():                         # Windows non ha un comando standard: 50 colpi giù, poi su a passi di 2
        return run(ps("$w=New-Object -ComObject WScript.Shell;1..50|%{$w.SendKeys([char]174)};"
                      f"1..{max(0, min(100, int(arg))) // 2}|%{{$w.SendKeys([char]175)}}"))
    key = {"su": 175, "giù": 174, "giu": 174, "muto": 173}[arg]
    return run(ps(f"$w=New-Object -ComObject WScript.Shell;1..5|%{{$w.SendKeys([char]{key})}}"))


def do(action: str, arg: str) -> tuple[bool, str, str | None]:
    if action == "programma":
        return (*detach(["open", "-a", arg] if MAC else ["cmd", "/c", "start", "", arg]), None)
    if action == "comando":
        return (*run(["/bin/zsh", "-lc", arg] if MAC else ps(arg)), None)
    if action == "ssh":
        # Termius e il Terminale si registrano per gli indirizzi ssh://; su Windows senza Termius, Windows Terminal o cmd
        if MAC:
            return (*detach(["open", f"ssh://{arg}"]), None)
        ok, out = detach(["cmd", "/c", "start", "", f"ssh://{arg}"])
        return (ok, out, None) if ok else (*detach(["cmd", "/c", "start", "ssh", arg]), None)
    if action == "spegni":
        return (*run(["osascript", "-e", 'tell app "System Events" to shut down'] if MAC else ["shutdown", "/s", "/t", "5"]), None)
    if action == "sospendi":
        return (*run(["pmset", "sleepnow"] if MAC else ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"]), None)
    if action == "volume":
        return (*volume(arg), None)
    if action == "screenshot":
        return screenshot()
    return False, "azione sconosciuta", None


def enroll(code: str, name: str) -> None:
    status, data = call("/api/pc/enroll", {"code": code, "name": name, "os": "mac" if MAC else "windows"})
    TOKEN_FILE.write_text(data["token"])
    os.chmod(TOKEN_FILE, 0o600)
    print("Computer abbinato a Jarvis.")


def loop() -> None:
    token = TOKEN_FILE.read_text().strip()
    pause = 2
    while True:
        try:
            status, cmd = call("/api/pc/next", token=token, timeout=40)
            pause = 2
            if not cmd:
                continue
            ok, out, image = do(cmd.get("action", ""), str(cmd.get("arg", "")))
            call("/api/pc/result", {"id": cmd["id"], "ok": ok, "output": out, "image": image}, token=token)
        except urllib.error.HTTPError as e:
            if e.code == 401:                  # revocato dalla dashboard: si ferma, niente tentativi a vuoto
                print("Token revocato: serve un nuovo abbinamento.", file=sys.stderr)
                return
            time.sleep(pause)
            pause = min(pause * 2, 60)
        except (urllib.error.URLError, OSError, ValueError):
            time.sleep(pause)              # VM irraggiungibile o in riavvio: riprova con pause crescenti
            pause = min(pause * 2, 60)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--enroll")
    p.add_argument("--name", default="computer")
    a = p.parse_args()
    enroll(a.enroll, a.name) if a.enroll else loop()
