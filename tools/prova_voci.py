"""Prova d'ascolto delle voci (fase 1, passo 1): le stesse frasi lette da motori diversi.

Gira nel suo venv separato (prova-voci/venv), NON in quello del servizio:
  prova-voci/venv/bin/python tools/prova_voci.py                 # tutti i motori
  prova-voci/venv/bin/python tools/prova_voci.py --solo edge     # un motore solo
  prova-voci/venv/bin/python tools/prova_voci.py --modelli-gemini

Scrive gli audio in prova-voci/audio/ (es. edge-diego-frase1.mp3) e l'indice in prova-voci/indice.md.
La chiave Gemini viene presa da sola dal .env (solo GEMINI_API_KEY) e non viene mai stampata: ogni messaggio
d'errore passa da _redact().
"""
import argparse
import asyncio
import io
import json
import os
import re
import sys
import time
import wave
from pathlib import Path

ROOT = Path(os.environ.get("JARVIS_ROOT") or Path(__file__).resolve().parent.parent)
BASE = ROOT / "prova-voci"
AUDIO = BASE / "audio"
MODELS = BASE / "models"
PIPER_VOICE = Path("/opt/jarvis/voices/it_IT-paola-medium.onnx")  # la voce del v1, come riferimento (sola lettura)

FRASI = [
    "Buonasera Stefano. Il nodo pve è acceso, la CPU è al 12 per cento e il NAS ha tutti e otto i dischi in salute.",
    "Vuoi che riavvii la macchina virtuale linuxserver? Per procedere, di' confermo.",
    "Ho controllato nodo1: il servizio ncpa è fermo da ieri sera. Ti propongo uno script per riavviarlo.",
    "Fatto. Luci del soggiorno al 40 per cento, e Jellyfin è pronto sul televisore.",
]

# motore -> (dove gira, quote e limiti)
INFO = {
    "piper": ("locale", "nessuna quota; gira sulla CPU della VM"),
    "kokoro": ("locale", "nessuna quota; modello da 310 MB, gira sulla CPU della VM"),
    "edge": ("rete (Microsoft)", "gratis ma NON ufficiale: nessuna quota pubblicata, può essere limitato o smettere "
                                 "di funzionare; il testo esce verso Microsoft"),
    "gemini": ("rete (Google)", "piano gratuito con limiti al minuto e al giorno (nel v1: circa 3 richieste/minuto "
                                "per modello); sul piano gratuito i testi possono essere usati per l'addestramento"),
}
GEMINI_MODELS_PREFERITI = ["gemini-3.8-flash-lite-tts", "gemini-3.8-flash-tts",
                           "gemini-3.1-flash-tts-preview", "gemini-2.5-flash-preview-tts"]

_SECRET = {"v": ""}


def _redact(text) -> str:
    t = str(text)
    if _SECRET["v"]:
        t = t.replace(_SECRET["v"], "***")
    return re.sub(r"(key=)[^&\s\"']+", r"\1***", t)


def _load_gemini_key() -> str:
    """Legge SOLO GEMINI_API_KEY dal .env (o dall'ambiente). Non la stampa mai."""
    key = os.environ.get("GEMINI_API_KEY", "")
    env = ROOT / ".env"
    if not key and env.exists():
        for line in env.read_text().splitlines():
            m = re.match(r"\s*(?:export\s+)?GEMINI_API_KEY\s*=\s*(.*)\s*$", line)
            if m:
                key = m.group(1).strip().strip("'\"")
    _SECRET["v"] = key
    return key


def _wav(pcm16: bytes, rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm16)
    return buf.getvalue()


def _wav_seconds(data: bytes) -> float:
    with wave.open(io.BytesIO(data)) as w:
        return w.getnframes() / w.getframerate()


# ---------------- motori: ognuno restituisce (preparazione, {voce: funzione(testo) -> (bytes, estensione)}) ----

def piper_engine():
    from piper import PiperVoice
    v = PiperVoice.load(str(PIPER_VOICE))

    def synth(text):
        chunks = list(v.synthesize(text))
        return _wav(b"".join(c.audio_int16_bytes for c in chunks), chunks[0].sample_rate), "wav"

    return {"paola": synth}


def kokoro_engine():
    import numpy as np
    from kokoro_onnx import Kokoro
    k = Kokoro(str(MODELS / "kokoro-v1.0.onnx"), str(MODELS / "voices-v1.0.bin"))

    def make(voice):
        def synth(text):
            samples, rate = k.create(text, voice=voice, speed=1.0, lang="it")
            pcm = (np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes()
            return _wav(pcm, rate), "wav"
        return synth

    return {"sara": make("if_sara"), "nicola": make("im_nicola")}


def edge_engine():
    import edge_tts

    def make(voice):
        def synth(text):
            async def run():
                out = bytearray()
                async for chunk in edge_tts.Communicate(text, voice).stream():
                    if chunk["type"] == "audio":
                        out.extend(chunk["data"])
                return bytes(out)
            return asyncio.run(run()), "mp3"
        return synth

    return {"diego": make("it-IT-DiegoNeural"), "isabella": make("it-IT-IsabellaNeural")}


def gemini_models(client) -> list[str]:
    names = [m.name.removeprefix("models/") for m in client.models.list()]
    tts = [n for n in names if "tts" in n]
    return [m for m in GEMINI_MODELS_PREFERITI if m in tts] + sorted(m for m in tts if m not in GEMINI_MODELS_PREFERITI)


def gemini_engine():
    from google import genai
    from google.genai import types
    key = _load_gemini_key()
    if not key:
        raise RuntimeError("GEMINI_API_KEY non trovata nel .env")
    client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=60000))
    models = gemini_models(client)
    if not models:
        raise RuntimeError("nessun modello TTS disponibile con questa chiave")
    pause: dict[str, float] = {}
    used: dict[str, str] = {}

    def make(voice):
        cfg = types.GenerateContentConfig(
            response_modalities=["AUDIO"],
            speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice))))

        def synth(text):
            last = "nessun modello disponibile"
            for _ in range(3):
                for model in models:
                    wait = pause.get(model, 0) - time.time()
                    if wait > 0:
                        continue
                    try:
                        r = client.models.generate_content(model=model, contents=text, config=cfg)
                        part = r.candidates[0].content.parts[0].inline_data
                        data, mime = part.data, (part.mime_type or "").lower()
                        used["model"] = model
                        if data[:4] == b"RIFF":
                            return data, "wav"
                        m = re.search(r"rate=(\d+)", mime)
                        return _wav(data, int(m.group(1)) if m else 24000), "wav"
                    except Exception as e:
                        t = str(e)
                        m = re.search(r"retryDelay'?\"?\s*:\s*'?\"?(\d+)", t)
                        if getattr(e, "code", None) == 429 or "RESOURCE_EXHAUSTED" in t:
                            pause[model] = time.time() + (int(m.group(1)) + 2 if m else 65)
                        else:
                            pause[model] = time.time() + 3600
                        last = f"{model}: {_redact(t)[:200]}"
                # tutti in pausa: aspetta il primo che si libera, se è entro 70 secondi
                soonest = min(pause.values()) - time.time()
                if soonest > 70:
                    break
                time.sleep(max(1, soonest))
            raise RuntimeError(last)

        synth.used = used
        return synth

    return {"orus": make("Orus"), "kore": make("Kore")}


ENGINES = {"piper": piper_engine, "kokoro": kokoro_engine, "edge": edge_engine, "gemini": gemini_engine}


def run(engines: list[str]) -> list[dict]:
    AUDIO.mkdir(parents=True, exist_ok=True)
    rows = []
    for name in engines:
        where, quota = INFO[name]
        t0 = time.perf_counter()
        try:
            voices = ENGINES[name]()
        except Exception as e:
            rows.append({"motore": name, "errore": f"non parte: {_redact(e)[:300]}", "dove": where, "quote": quota})
            print(f"{name}: NON PARTE ({_redact(e)[:150]})", flush=True)
            continue
        setup = time.perf_counter() - t0
        for voice, synth in voices.items():
            for i, text in enumerate(FRASI, 1):
                t1 = time.perf_counter()
                try:
                    data, ext = synth(text)
                except Exception as e:
                    rows.append({"motore": name, "voce": voice, "frase": i, "errore": _redact(e)[:300],
                                 "dove": where, "quote": quota})
                    print(f"{name}/{voice}/frase{i}: ERRORE ({_redact(e)[:150]})", flush=True)
                    continue
                gen = time.perf_counter() - t1
                fname = f"{name}-{voice}-frase{i}.{ext}"
                (AUDIO / fname).write_bytes(data)
                row = {"file": fname, "motore": name, "voce": voice, "frase": i, "tempo": round(gen, 2),
                       "durata": round(_wav_seconds(data), 1) if ext == "wav" else None,
                       "preparazione": round(setup, 1), "dove": where, "quote": quota}
                if getattr(synth, "used", None):
                    row["modello"] = synth.used.get("model")
                rows.append(row)
                print(f"{fname}: {gen:.2f}s", flush=True)
    return rows


# ---------------- prova 2: solo Gemini, un solo modello, indicazione di stile ----------------

AUDIO2 = BASE / "audio2"
STILE = ("Parla come un assistente personale elegante e sicuro di sé: tono caldo e calmo, ritmo naturale, "
         "pause brevi, un filo di ironia.")
# riscritte per l'ascolto: numeri in lettere, frasi brevi (nodo1 -> "nodo uno"; pve, NAS, ncpa lasciati come sono)
FRASI2 = [
    "Buonasera, Stefano. Il nodo pve è acceso. La CPU è al dodici per cento. "
    "E il NAS ha tutti e otto i dischi in salute.",
    "Vuoi che riavvii la macchina virtuale linuxserver? Per procedere, di' confermo.",
    "Ho controllato nodo uno. Il servizio ncpa è fermo da ieri sera. Ti propongo uno script per riavviarlo.",
    "Fatto. Luci del soggiorno al quaranta per cento. Jellyfin è pronto sul televisore.",
]
VOCI2 = ["Orus", "Charon", "Iapetus"]
MODELLO2 = "gemini-3.8-flash-tts"
MODI_STILE = {"system": "separata dal testo, come system_instruction",
              "regia": "in una sezione \"note di regia\" separata dalla trascrizione",
              "prefisso": "messa prima del testo",
              "regia2": "in una sezione \"note di regia\" seguita dalla sezione \"trascrizione\"",
              "semplice": "prima del testo, separata da una riga vuota"}
MAX_ATTESA = 15 * 60  # oltre questa attesa (es. quota giornaliera) ci si ferma invece di aspettare per ore


def _prompt2(text: str, modo: str) -> tuple[str, str | None]:
    """(contenuto, system_instruction). 'system': stile separato dal testo; 'prefisso': stile prima del testo."""
    if modo == "system":
        return text, STILE
    if modo == "regia":
        return f"### NOTE DI REGIA (non leggerle)\n{STILE}\n\n#### TRASCRIZIONE (leggi solo questa)\n{text}", None
    if modo == "regia2":
        return f"### NOTE DI REGIA\n{STILE}\n\n### TRASCRIZIONE\n{text}", None
    if modo == "semplice":
        return f"{STILE}\n\n{text}", None
    return f"{STILE}\nLeggi ad alta voce solo questo testo:\n{text}", None


def _words_per_second(text: str, seconds: float) -> float:
    return len(text.split()) / seconds if seconds else 0.0


class Stop2(Exception):
    """Arresto della prova 2 (quota giornaliera, errore): porta con sé i risultati fin lì."""

    def __init__(self, reason, rows):
        super().__init__(reason)
        self.reason, self.rows = reason, rows


def run2(model: str, voices: list[str], modo: str, frasi: list[int], out: Path) -> list[dict]:
    from google import genai
    from google.genai import types
    key = _load_gemini_key()
    if not key:
        raise SystemExit("GEMINI_API_KEY non trovata nel .env")
    client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=90000))
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for voice in voices:
        for i in frasi:
            text = FRASI2[i - 1]
            contents, system = _prompt2(text, modo)
            cfg = types.GenerateContentConfig(
                response_modalities=["AUDIO"], system_instruction=system,
                speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice))))
            waited = 0.0
            while True:
                t1 = time.perf_counter()
                try:
                    r = client.models.generate_content(model=model, contents=contents, config=cfg)
                    part = r.candidates[0].content.parts[0].inline_data
                    data, mime = part.data, (part.mime_type or "").lower()
                    if data[:4] != b"RIFF":
                        m = re.search(r"rate=(\d+)", mime)
                        data = _wav(data, int(m.group(1)) if m else 24000)
                    gen = time.perf_counter() - t1
                    break
                except Exception as e:
                    t = _redact(e)
                    if not (getattr(e, "code", None) == 429 or "RESOURCE_EXHAUSTED" in t):
                        raise Stop2(f"{voice}/frase{i}: errore non di quota: {t[:300]}", rows)
                    m = re.search(r"retryDelay'?\"?\s*:\s*'?\"?(\d+)", t)
                    wait = int(m.group(1)) + 2 if m else 65
                    if "PerDay" in t or waited + wait > MAX_ATTESA:
                        raise Stop2(f"{voice}/frase{i}: quota esaurita, Google chiede di aspettare {wait} s "
                                    f"(circa {wait / 3600:.1f} ore; quota giornaliera: {'sì' if 'PerDay' in t else 'no'})", rows)
                    print(f"  quota al minuto su {model}: aspetto {wait}s", flush=True)
                    time.sleep(wait)
                    waited += wait
            fname = f"gemini-{voice.lower()}-frase{i}.wav"
            (out / fname).write_bytes(data)
            dur = _wav_seconds(data)
            rows.append({"file": fname, "voce": voice, "frase": i, "modello": model, "modo_stile": modo,
                         "tempo": round(gen, 2), "attesa_quota": round(waited), "durata": round(dur, 1),
                         "parole_al_secondo": round(_words_per_second(text, dur), 2)})
            print(f"{fname}: {gen:.2f}s, audio {dur:.1f}s, {_words_per_second(text, dur):.2f} parole/s", flush=True)
    return rows


def write_index2(data: dict) -> list[str]:
    rows, stop, note = data.get("righe") or [], data.get("stop"), data.get("note") or {}
    if not rows and not stop:
        return []
    r0 = rows[0] if rows else {"modello": MODELLO2, "modo_stile": "regia2"}
    lines = ["", "---", "", "# Prova d'ascolto 2: solo Gemini, con indicazione di stile", "",
             f"File in `audio2/`. Un solo modello per tutti i file: **{r0['modello']}** "
             f"(quando finisce la quota si aspetta, non si cambia modello).",
             f"Indicazione di stile in ogni richiesta ({MODI_STILE[r0['modo_stile']]}):",
             f"> {STILE}", "",
             "**Parole al secondo**: la voce italiana parla di solito a 2–3 parole al secondo. Un valore molto più basso "
             "farebbe pensare che abbia letto ad alta voce anche l'indicazione di stile.", "",
             "| File | Voce | Frase | Tempo per generarla | Attesa per quota | Durata audio | Parole/s | Controllo |",
             "|---|---|---|---|---|---|---|---|"]
    lines += [f"| `{r['file']}` | {r['voce']} | {r['frase']} | {r['tempo']} s | {r['attesa_quota']} s | "
              f"{r['durata']} s | {r['parole_al_secondo']} | {note.get(r['file'], '-')} |" for r in rows]
    if stop:
        lines += ["", f"**Prova fermata prima della fine:** {stop}. Generati {len(rows)} file su "
                      f"{len(VOCI2) * len(FRASI2)}."]
    if data.get("formati"):
        lines += ["", "## Come passare l'indicazione di stile: formati provati (Orus, frase 1)", "",
                  "| Formato | Esito |", "|---|---|"] + [f"| {k} | {v} |" for k, v in data["formati"].items()]
    lines += ["", "Dove gira: rete (Google). Quote: piano gratuito con limiti al minuto e al giorno; "
              "sul piano gratuito i testi possono essere usati per l'addestramento.", "",
              "## Le frasi della prova 2", ""] + [f"{i}. {t}" for i, t in enumerate(FRASI2, 1)]
    return lines


def write_index(rows: list[dict]) -> None:
    lines = ["# Prova d'ascolto delle voci", "",
             f"Generato il {time.strftime('%d/%m/%Y %H:%M')} sulla VM jarvis (4 CPU, nessuna GPU) con `tools/prova_voci.py`.",
             "**Tempo** = secondi per generare la frase (senza contare il caricamento del modello).", "",
             "## Frase 1, voce per voce", "",
             "| Motore | Voce | Tempo frase 1 | Durata audio | Caricamento modello | Dove gira | Quote e limiti |",
             "|---|---|---|---|---|---|---|"]
    for r in rows:
        if r.get("frase") == 1 and "file" in r:
            dur = f"{r['durata']} s" if r.get("durata") else "-"
            voce = r["voce"] + (f" ({r['modello']})" if r.get("modello") else "")
            lines.append(f"| {r['motore']} | {voce} | **{r['tempo']} s** | {dur} | {r['preparazione']} s | "
                         f"{r['dove']} | {r['quote']} |")
    errs = [r for r in rows if "errore" in r]
    if errs:
        lines += ["", "## Errori", "", "| Motore | Voce | Frase | Errore |", "|---|---|---|---|"]
        lines += [f"| {r['motore']} | {r.get('voce', '-')} | {r.get('frase', '-')} | {r['errore']} |" for r in errs]
    lines += ["", "## Tutti i file", "", "| File | Motore | Voce | Frase | Tempo | Dove gira | Quote |", "|---|---|---|---|---|---|---|"]
    lines += [f"| `{r['file']}` | {r['motore']} | {r['voce']} | {r['frase']} | {r['tempo']} s | {r['dove']} | "
              f"{r['quote'].split(';')[0]} |" for r in rows if "file" in r]
    lines += ["", "## Le frasi", ""] + [f"{i}. {t}" for i, t in enumerate(FRASI, 1)]
    res2 = BASE / "risultati2.json"
    lines += write_index2(json.loads(res2.read_text()) if res2.exists() else [])
    (BASE / "indice.md").write_text("\n".join(lines) + "\n")
    (BASE / "risultati.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--solo", nargs="*", choices=list(ENGINES), help="motori da provare (default: tutti)")
    ap.add_argument("--modelli-gemini", action="store_true", help="elenca i modelli TTS Gemini disponibili")
    ap.add_argument("--prova2", action="store_true", help="prova 2: solo Gemini, un modello, con stile")
    ap.add_argument("--modello", default=MODELLO2)
    ap.add_argument("--voci", nargs="*", default=VOCI2)
    ap.add_argument("--frasi", nargs="*", type=int, default=[1, 2, 3, 4])
    ap.add_argument("--modo-stile", choices=["system", "prefisso", "regia", "regia2", "semplice"], default="system")
    ap.add_argument("--sonda", action="store_true", help="prova 2 di controllo: scrive in audio2-sonda/, non nell'indice")
    a = ap.parse_args()
    if a.prova2:
        out = BASE / ("audio2-sonda" if a.sonda else "audio2")
        stop = None
        try:
            rows = run2(a.modello, a.voci, a.modo_stile, a.frasi, out)
        except Stop2 as e:
            rows, stop = e.rows, e.reason
            print("FERMATO:", stop, flush=True)
        if not a.sonda:
            (BASE / "risultati2.json").write_text(json.dumps({"righe": rows, "stop": stop, "note": {}},
                                                             ensure_ascii=False, indent=1))
            res = BASE / "risultati.json"
            write_index(json.loads(res.read_text()) if res.exists() else [])
            print(f"indice: {BASE / 'indice.md'}")
        return
    if a.modelli_gemini:
        from google import genai
        try:
            print("\n".join(gemini_models(genai.Client(api_key=_load_gemini_key()))))
        except Exception as e:
            sys.exit(_redact(e)[:300])
        return
    engines = a.solo or list(ENGINES)
    old = []
    res = BASE / "risultati.json"
    if a.solo and res.exists():  # rifacendo un motore solo, tiene i risultati degli altri
        old = [r for r in json.loads(res.read_text()) if r["motore"] not in engines]
    write_index(old + run(engines))
    print(f"indice: {BASE / 'indice.md'}")


if __name__ == "__main__":
    main()
