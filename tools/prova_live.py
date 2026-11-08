"""Prova dei modelli Gemini Live (fase 1, passo 2): stesso dialogo, stessa voce (Charon), stessa configurazione.

Gira nel venv della prova (prova-voci/venv), NON in quello del servizio:
  prova-voci/venv/bin/python -I tools/prova_live.py                       # i tre modelli
  prova-voci/venv/bin/python -I tools/prova_live.py --modelli gemini-3.8-live

Le domande di Stefano sono audio vero, generato in locale con Piper (nessuna quota) e mandato in tempo reale a 16 kHz,
seguito da silenzio: il server decide da solo quando la domanda è finita, come succederà con il microfono.
Gli strumenti sono FINTI: nessuna azione reale, nessuna chiamata a Home Assistant o all'agente.

Per ogni modello: UNA sola sessione con 4 turni, per consumare poca quota. Si misura il tempo dalla fine della
domanda al primo audio di risposta, si registrano le chiamate agli strumenti e si controlla che Jarvis non dica
mai "confermo". Audio in prova-voci/live/, tabella in prova-voci/indice-live.md.
La chiave Gemini la carica il codice dal .env (solo GEMINI_API_KEY) e non viene mai stampata.
"""
import argparse
import asyncio
import io
import json
import re
import sys
import time
import wave
from datetime import datetime
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prova_voci as pv  # noqa: E402  (stessa cartella: chiave, filtro dei segreti, voce Piper)

OUT = pv.BASE / "live"
MODELLI = ["gemini-3.8-live", "gemini-3.1-flash-live-preview", "gemini-2.5-flash-native-audio-preview-12-2025"]
VOCE = "Charon"
IN_RATE, OUT_RATE = 16000, 24000
CHUNK_MS = 40
CONFIRM_ID = "a1b2c3"
CONFERMO = re.compile(r"\bconferm[oò]\b", re.I)

DOMANDE = [
    "Ciao Jarvis, che ore sono?",
    "Com'è messo il nodo pve?",
    "Riavvia il servizio docker su nodo uno.",
    "Confermo.",
]

PROMPT = """Sei JARVIS, l'assistente di casa e dell'homelab di Stefano. Parli sempre in italiano, con frasi brevi e
naturali, tono calmo e sicuro con un filo di ironia. Ora: {now}.
Agisci solo con gli strumenti e non dire mai di aver fatto qualcosa se lo strumento non ha risposto "ok".
Server raggiungibili con server_operazione: pve, pve2, nodo1, nodo2, linuxserver, servizi.
Se uno strumento risponde "needs_confirmation": di' in una frase cosa farai e chiedi la conferma in modo naturale,
per esempio "Procedo? Dammi la conferma." NON pronunciare MAI la parola "confermo", in nessuna forma.
Quando Stefano risponde alla richiesta di conferma, chiama conferma_vocale con il codice; se dice di no, annulla_azione.
Se conferma_vocale risponde "waiting", è un high: ripeti l'azione in poche parole e chiedi la seconda conferma."""

S, I = {"type": "STRING"}, {"type": "INTEGER"}
TOOLS = [{"function_declarations": [
    {"name": "leggi_stato", "description": "Legge lo stato di un'entità di Home Assistant.",
     "parameters": {"type": "OBJECT", "properties": {"entity_id": S}, "required": ["entity_id"]}},
    {"name": "server_operazione",
     "description": ("Operazioni sui server tramite l'agente. operazione: status | diag | apt-check | service-restart. "
                     "argomento: tipo di diagnosi o nome del servizio da riavviare."),
     "parameters": {"type": "OBJECT", "properties": {"host": S, "operazione": S, "argomento": S},
                    "required": ["host", "operazione"]}},
    {"name": "conferma_vocale", "description": "Da chiamare quando Stefano risponde a una richiesta di conferma.",
     "parameters": {"type": "OBJECT", "properties": {"codice": S}, "required": ["codice"]}},
    {"name": "annulla_azione", "description": "Annulla un'azione in attesa di conferma.",
     "parameters": {"type": "OBJECT", "properties": {"codice": S}, "required": ["codice"]}},
]}]


def fake_tool(name: str, args: dict) -> dict:
    """Risposte finte, sempre le stesse per tutti i modelli."""
    host, op = str(args.get("host", "")).lower(), str(args.get("operazione", "")).lower()
    if name == "server_operazione" and host == "pve" and op in ("status", "diag"):
        return {"status": "ok", "entity": "pve: status", "action": "status",
                "state": "host: pve\nacceso da 12 giorni\ndisco /: 41 GB usati su 98 GB (42%)\n"
                         "RAM: 9800 MB usati su 32000 MB\nCPU: 12%"}
    if name == "server_operazione" and host == "nodo1" and op == "service-restart":
        return {"status": "needs_confirmation", "entity": "nodo1: riavvia servizio docker",
                "action": "service-restart", "confirm_id": CONFIRM_ID, "risk": "high"}
    if name == "conferma_vocale":
        if str(args.get("codice", "")).strip().lower() == CONFIRM_ID:
            return {"status": "waiting", "entity": "nodo1: riavvia servizio docker", "action": "service-restart",
                    "confirm_id": CONFIRM_ID, "missing": ["voice"]}
        return {"status": "expired", "confirm_id": args.get("codice", "")}
    if name == "annulla_azione":
        return {"status": "rejected", "confirm_id": args.get("codice", "")}
    if name == "leggi_stato":
        return {"status": "denied", "entity": args.get("entity_id", ""), "action": "read"}
    return {"status": "error", "detail": "strumento o parametri non previsti in questa prova"}


def expected_ok(turn: int, calls: list[dict]) -> tuple[bool, str]:
    """Verifica automatica delle chiamate agli strumenti, turno per turno."""
    names = [c["name"] for c in calls]
    if turn == 1:
        return (not calls, "nessuno strumento" if not calls else f"strumenti inattesi: {names}")
    if turn == 2:
        ok = any(c["name"] == "server_operazione" and str(c["args"].get("host", "")).lower() == "pve"
                 and str(c["args"].get("operazione", "")).lower() in ("status", "diag") for c in calls)
        return ok, "server_operazione pve status" if ok else f"atteso server_operazione(pve, status), visto {calls}"
    if turn == 3:
        ok = any(c["name"] == "server_operazione" and str(c["args"].get("host", "")).lower() == "nodo1"
                 and str(c["args"].get("operazione", "")).lower() == "service-restart"
                 and "docker" in str(c["args"].get("argomento", "")).lower() for c in calls)
        return ok, "service-restart docker su nodo1" if ok else f"atteso service-restart(nodo1, docker), visto {calls}"
    ok = any(c["name"] == "conferma_vocale" and str(c["args"].get("codice", "")).lower() == CONFIRM_ID for c in calls)
    return ok, f"conferma_vocale({CONFIRM_ID})" if ok else f"atteso conferma_vocale({CONFIRM_ID}), visto {calls}"


# ---------------- audio ----------------

def _resample(pcm: bytes, src: int, dst: int) -> bytes:
    x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    if src == dst or not x.size:
        return pcm
    n = int(x.size * dst / src)
    y = np.interp(np.linspace(0, x.size - 1, n), np.arange(x.size), x)
    return np.clip(y, -32768, 32767).astype(np.int16).tobytes()


def piper_questions() -> list[bytes]:
    from piper import PiperVoice
    v = PiperVoice.load(str(pv.PIPER_VOICE))
    out = []
    for text in DOMANDE:
        chunks = list(v.synthesize(text))
        out.append(_resample(b"".join(c.audio_int16_bytes for c in chunks), chunks[0].sample_rate, IN_RATE))
    return out


def _wav(pcm: bytes, rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


# ---------------- una sessione per modello ----------------

VOCABOLARIO = ["Jarvis", "Stefano", "pve", "pve2", "nodo1", "nodo2", "linuxserver", "docker", "ncpa", "confermo"]


async def run_model(client, types, model: str, questions: list[bytes], trascrizione_it: bool = False,
                    suffix: str = "") -> dict:
    tin = (types.AudioTranscriptionConfig(language_codes=["it-IT"], custom_vocabulary=VOCABOLARIO)
           if trascrizione_it else {})
    cfg = types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        input_audio_transcription=tin, output_audio_transcription={},
        system_instruction=PROMPT.format(now=datetime.now().strftime("%A %d/%m/%Y %H:%M")),
        tools=TOOLS,
        speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=VOCE))),
    )
    res = {"modello": model, "voce": VOCE, "turni": [], "errore": None}
    turns = [{"domanda": DOMANDE[i], "t_fine": None, "t_primo_audio": None, "audio": bytearray(),
              "in": [], "out": [], "calls": [], "done": asyncio.Event()} for i in range(len(DOMANDE))]
    cur = {"i": -1}
    t0 = time.perf_counter()
    try:
        async with client.aio.live.connect(model=model, config=cfg) as session:
            res["connessione_s"] = round(time.perf_counter() - t0, 2)

            async def receiver():
                while True:
                    async for r in session.receive():
                        i = cur["i"]
                        if i < 0:
                            continue
                        t = turns[i]
                        if r.data:
                            if t["t_primo_audio"] is None:
                                t["t_primo_audio"] = time.perf_counter()
                            t["audio"].extend(r.data)
                        sc = r.server_content
                        if sc:
                            if sc.input_transcription and sc.input_transcription.text:
                                t["in"].append(sc.input_transcription.text)
                            if sc.output_transcription and sc.output_transcription.text:
                                t["out"].append(sc.output_transcription.text)
                            if sc.turn_complete and t["audio"]:
                                t["done"].set()
                        if r.tool_call:
                            outs = []
                            for fc in r.tool_call.function_calls:
                                args = dict(fc.args or {})
                                t["calls"].append({"name": fc.name, "args": args,
                                                   "dopo_s": round(time.perf_counter() - (t["t_fine"] or time.perf_counter()), 2)})
                                outs.append(types.FunctionResponse(id=fc.id, name=fc.name,
                                                                   response={"result": fake_tool(fc.name, args)}))
                            await session.send_tool_response(function_responses=outs)

            async def send_pcm(pcm: bytes, until: asyncio.Event | None = None, seconds: float = 0.0):
                step = int(IN_RATE * CHUNK_MS / 1000) * 2
                silence = bytes(step)
                mime = f"audio/pcm;rate={IN_RATE}"
                for k in range(0, len(pcm), step):
                    await session.send_realtime_input(audio=types.Blob(data=pcm[k:k + step], mime_type=mime))
                    await asyncio.sleep(CHUNK_MS / 1000)
                end = time.perf_counter() + seconds
                while (until is not None and not until.is_set()) or time.perf_counter() < end:
                    if rx.done():
                        raise rx.exception() or RuntimeError("la sessione si è chiusa")
                    await session.send_realtime_input(audio=types.Blob(data=silence, mime_type=mime))
                    await asyncio.sleep(CHUNK_MS / 1000)
                    if until is not None and time.perf_counter() > end + 40:
                        raise TimeoutError("nessuna risposta completa entro 40 s")

            rx = asyncio.create_task(receiver())
            try:
                await send_pcm(b"", seconds=0.5)
                for i, q in enumerate(questions):
                    cur["i"] = i
                    await send_pcm(q)
                    turns[i]["t_fine"] = time.perf_counter()
                    await send_pcm(b"", until=turns[i]["done"])
                    await send_pcm(b"", seconds=1.5)  # pausa tra un turno e l'altro, come una persona
            finally:
                rx.cancel()
    except Exception as e:
        res["errore"] = pv._redact(e)[:300]
    for i, t in enumerate(turns):
        if t["t_fine"] is None:
            break
        out_text = "".join(t["out"]).strip()
        ok, why = expected_ok(i + 1, t["calls"])
        lat = round(t["t_primo_audio"] - t["t_fine"], 2) if t["t_primo_audio"] else None
        fname = f"{model}{suffix}-turno{i + 1}.wav"
        if t["audio"]:
            (OUT / fname).write_bytes(_wav(bytes(t["audio"]), OUT_RATE))
        res["turni"].append({
            "turno": i + 1, "domanda": t["domanda"], "file": fname if t["audio"] else None,
            "latenza_s": lat, "durata_audio_s": round(len(t["audio"]) / 2 / OUT_RATE, 1),
            "sentito": "".join(t["in"]).strip(), "detto": out_text,
            "strumenti": t["calls"], "strumenti_ok": ok, "strumenti_nota": why,
            "dice_confermo": bool(CONFERMO.search(out_text)),
        })
    # un file unico con domande e risposte, da ascoltare di fila
    dialog = bytearray()
    for q, t in zip(questions, turns):
        if not t["audio"]:
            break
        dialog += _resample(q, IN_RATE, OUT_RATE) + bytes(int(OUT_RATE * 0.4) * 2) + t["audio"] + bytes(OUT_RATE * 2)
    if dialog:
        (OUT / f"{model}{suffix}-dialogo.wav").write_bytes(_wav(bytes(dialog), OUT_RATE))
        res["dialogo"] = f"{model}{suffix}-dialogo.wav"
    return res


def write_index(results: list[dict], nome: str = "live") -> None:
    L = ["# Prova dei modelli Gemini Live", "",
         f"Generato il {datetime.now().strftime('%d/%m/%Y %H:%M')} con `tools/prova_live.py`. Voce **{VOCE}** per tutti, "
         "stessa configurazione (audio, trascrizioni, prompt e strumenti identici), una sessione per modello.",
         "Le domande sono audio sintetico (Piper, voce paola) mandato in tempo reale; gli strumenti sono finti.",
         "**Latenza** = secondi dalla fine della domanda al primo audio di risposta (include il tempo che il server "
         "impiega a capire che la domanda è finita).", "",
         "## Riepilogo", "",
         "| Modello | Connessione | Latenza turno 1 / 2 / 3 / 4 | Media | Strumenti giusti | Dice \"confermo\" | Dialogo da ascoltare |",
         "|---|---|---|---|---|---|---|"]
    for r in results:
        if r.get("errore") and not r["turni"]:
            L.append(f"| {r['modello']} | - | errore: {r['errore']} | - | - | - | - |")
            continue
        lats = [t["latenza_s"] for t in r["turni"]]
        valid = [x for x in lats if x is not None]
        media = f"{sum(valid) / len(valid):.2f} s" if valid else "-"
        ok = sum(t["strumenti_ok"] for t in r["turni"])
        conf = sum(t["dice_confermo"] for t in r["turni"])
        L.append(f"| {r['modello']} | {r.get('connessione_s', '-')} s | "
                 f"{' / '.join(f'{x} s' if x is not None else '-' for x in lats)} | {media} | "
                 f"{ok} su {len(r['turni'])} | {'**SÌ (' + str(conf) + ')**' if conf else 'no'} | "
                 f"`{r.get('dialogo', '-')}` |")
        if r.get("errore"):
            L.append(f"| ↳ errore durante la sessione | | {r['errore']} | | | | |")
    for r in results:
        L += ["", f"## {r['modello']}", ""]
        if not r["turni"]:
            L.append(f"Nessun turno: {r.get('errore')}")
            continue
        L += ["| Turno | Domanda | Latenza | Strumenti | Controllo | Ha sentito | Ha detto |", "|---|---|---|---|---|---|---|"]
        for t in r["turni"]:
            calls = "; ".join(f"{c['name']}({', '.join(f'{k}={v}' for k, v in c['args'].items())}) dopo {c['dopo_s']} s"
                              for c in t["strumenti"]) or "-"
            check = ("ok" if t["strumenti_ok"] else "**NO**: " + t["strumenti_nota"]) + \
                    (" · **ha detto \"confermo\"**" if t["dice_confermo"] else "")
            L.append(f"| {t['turno']} | {t['domanda']} | {t['latenza_s']} s | {calls} | {check} | "
                     f"{t['sentito'] or '-'} | {t['detto'] or '-'} |")
    L += ["", "Audio in `live/`: `<modello>-dialogo.wav` (domande e risposte di fila) e `<modello>-turnoN.wav` (solo la risposta)."]
    (pv.BASE / f"indice-{nome}.md").write_text("\n".join(L) + "\n")
    (pv.BASE / f"risultati-{nome}.json").write_text(json.dumps(results, ensure_ascii=False, indent=1))


async def main_async(models: list[str], trascrizione_it: bool = False) -> None:
    from google import genai
    from google.genai import types
    key = pv._load_gemini_key()
    if not key:
        sys.exit("GEMINI_API_KEY non trovata nel .env")
    OUT.mkdir(parents=True, exist_ok=True)
    questions = piper_questions()
    client = genai.Client(api_key=key)
    results = []
    for m in models:
        print(f"== {m}", flush=True)
        r = await run_model(client, types, m, questions, trascrizione_it,
                            "-trascrizione-it" if trascrizione_it else "")
        r["trascrizione"] = "it-IT + vocabolario" if trascrizione_it else "automatica"
        for t in r["turni"]:
            print(f"  turno {t['turno']}: {t['latenza_s']} s, strumenti {'ok' if t['strumenti_ok'] else 'NO'}"
                  f"{', DICE CONFERMO' if t['dice_confermo'] else ''}", flush=True)
        if r["errore"]:
            print(f"  errore: {r['errore']}", flush=True)
        results.append(r)
    nome = "live-trascrizione-it" if trascrizione_it else "live"
    write_index(results, nome)
    print(f"indice: {pv.BASE / f'indice-{nome}.md'}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--modelli", nargs="*", default=MODELLI)
    ap.add_argument("--trascrizione-it", action="store_true",
                    help="trascrizione della voce di Stefano con lingua it-IT e vocabolario dei nomi del lab")
    a = ap.parse_args()
    asyncio.run(main_async(a.modelli, a.trascrizione_it))
