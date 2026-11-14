"""Percorso veloce: dopo la sveglia i comandi noti si riconoscono nel codice, senza aprire Gemini Live.

Whisper locale trascrive (session.py), match() riconosce l'intento, run() esegue tramite hub e ops con le regole di
sempre e torna la frase per Piper. Passano di qui solo letture e azioni che rules.decide lascia partire subito (low):
quello che chiede una conferma a voce, due comandi nella stessa frase, o una frase non riconosciuta con certezza
tornano None, e la frase va a Live. Nel dubbio si sbaglia verso Live, mai verso un'azione.
"""
import asyncio
import difflib
import re
import time

from jarvis import house, ops, settings
from jarvis.policy import rules
from jarvis.voice.emergency import _IGNORE, _find_host, _stems
from jarvis.web import hub

BY = "veloce"
VERBS = {
    "turn_on": ("accendi", "accendere", "attiva"),
    "turn_off": ("spegni", "spegnere", "disattiva"),
    "media_pause": ("pausa", "ferma", "stoppa"),
    "media_play": ("riprendi", "riparti", "play"),
}
DOMAINS = {"light", "switch", "media_player"}
PC_WORDS = {"pc", "computer"}
GENERIC = {"luce", "luci"}
STOP = _IGNORE | {"jarvis", "hey", "ehi", "per", "favore", "puoi", "mi", "ti", "a", "in", "al", "alla", "alle", "nella",
                  "nel", "metti", "mette", "musica", "grazie", "ora", "subito", "tutte", "tutti", "un", "una", "po", "è", "accesa", "acceso",
                  "spenta", "spento"}
ORA = re.compile(r"\bche or[ae]\b|\bore sono\b|\bche ora è\b|\bl'ora\b")
METEO = re.compile(r"\bmeteo\b|\bche tempo\b|\bpiov|\bprevisioni\b")
STATO = re.compile(r"\bstato\b|\bcome sta\b|\bcom'è\b|\bè acces[ao]\b|\bè spent[ao]\b|\bfunziona\b|\brisponde\b")
STATES = {"on": "acceso", "off": "spento", "playing": "in riproduzione", "paused": "in pausa", "idle": "fermo",
          "standby": "in standby", "unavailable": "non raggiungibile", "unknown": "sconosciuto"}
SPOKEN = (("°", " gradi"), ("%", " per cento"), ("km/h", "chilometri orari"), (" mm", " millimetri"))


def _words(text: str) -> list[str]:
    return [w for w in re.split(r"[^\wàèéìòù']+", text.lower()) if w]


def _verbs(words: list[str]) -> list[str]:
    """Le azioni nominate. Tollerante: Whisper locale sbaglia lettere ("spenni", "accenni")."""
    found = []
    for w in words:
        for action, forms in VERBS.items():
            if difflib.get_close_matches(w, forms, n=1, cutoff=0.75):
                found.append(action)
    return found


def _entity(text: str, domains: set[str]) -> str | None:
    """L'entità nominata, se una sola e se nella frase non resta più di una parola non spiegata.

    "luce" e "luci" dicono solo che è una luce: decidono le altre parole (la stanza), loro servono a spareggiare.
    """
    words = [w for w in _words(text) if w not in STOP and not _verbs([w])]
    wanted = {w[:4] for w in words}
    generic, core = wanted & GENERIC, wanted - GENERIC
    if generic:
        domains = domains & {"light"}
    scores = {}
    for eid in rules.risk_table():
        if eid.split(".")[0] in domains:
            st = _stems(eid.split(".", 1)[1].replace("_", " "))
            if core & st:
                scores[eid] = (len(core & st), len(generic & st))
    best = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    if not best or (len(best) > 1 and best[0][1] == best[1][1]):
        return None
    eid = best[0][0]
    return eid if len(core - _stems(eid.split(".", 1)[1].replace("_", " "))) <= 1 else None


def _scene(text: str) -> str | None:
    norm = " ".join(_words(text))
    h = house.load()
    phrases = [(p, n) for src in (house.saved(), h["scene"], h["postazioni"]) for n, s in src.items()
               for p in s.get("frasi") or []]
    for phrase, name in phrases:
        p = " ".join(_words(phrase))
        if p and p in norm and len(norm.split()) <= len(p.split()) + 2:
            return name
    return None


def match(text: str) -> tuple | None:
    """(tipo, argomenti) o None se la frase va a Live."""
    low = text.lower()
    words = _words(low)
    if not words:
        return None
    if ORA.search(low):
        return ("ora",)
    if METEO.search(low):
        eid = next((e for e in rules.risk_table() if e.startswith("weather.")), None)
        return ("meteo", eid, "domani" in words) if eid else None
    name = _scene(low)
    if name is not None:
        steps = house.steps_of(name) or []
        ok = steps and all(rules.decide(str(s.get("entity", "")), str(s.get("azione", ""))) == "allow" for s in steps)
        return ("scena", name) if ok else None
    verbs = _verbs(words)
    if len(verbs) > 1:
        return None                                     # due comandi in una frase: li capisce Live
    if verbs:
        action = verbs[0]
        if action == "turn_on" and PC_WORDS & set(words) and "wol.pc_windows" in rules.risk_table():
            eid, action = "wol.pc_windows", "press"
        else:
            eid = _entity(low, DOMAINS)
        if eid and rules.decide(eid, action) == "allow":
            return ("azione", eid, action)
        return None
    if STATO.search(low):
        host = _find_host(low)
        if host:
            return ("server", host)
        eid = _entity(low, DOMAINS)
        if eid and rules.decide(eid, "read") == "allow":
            return ("leggi", eid)
    return None


def _clock(now: time.struct_time) -> str:
    h, m = now.tm_hour, now.tm_min
    start = "È l'una" if h == 1 else "È mezzanotte" if h == 0 else f"Sono le {h}"
    return f"{start} in punto." if m == 0 else f"{start} e {m}."


def _spoken(text: str) -> str:
    """Numeri arrotondati e niente date: frase più corta, Piper parte prima (e non spezza "14.0" sul punto)."""
    text = re.sub(r"\d+\.\d+", lambda m: str(round(float(m.group()))), re.sub(r" \d{1,2}/\d{1,2}", "", text))
    for a, b in SPOKEN:
        text = text.replace(a, b)
    return text


async def run(plan: tuple) -> str:
    """Esegue l'intento e torna la frase da dire. Le azioni passano da hub, cioè da actions e dalle regole."""
    kind = plan[0]
    if kind == "ora":
        return _clock(time.localtime())
    if kind == "meteo":
        res = await hub.handle_request(plan[1], "read", BY)
        if res.get("status") != "ok":
            return "Il meteo adesso non risponde."
        days = res.get("previsioni")
        if plan[2] and isinstance(days, list) and len(days) > 1:
            return _spoken(days[1].capitalize() + ".")
        return _spoken(f"Adesso {res.get('adesso')}.")
    if kind == "scena":
        res = await hub.run_scene(plan[1], BY)
        return "Fatto." if res.get("status") == "ok" else "Non tutto è andato: guarda la dashboard."
    if kind == "azione":
        res = await hub.handle_request(plan[1], plan[2], BY)
        if res.get("status") != "ok":
            return "Non ci sono riuscito."
        return "Ho mandato l'accensione al PC." if plan[1] == "wol.pc_windows" else "Fatto."
    if kind == "server":
        res = await asyncio.to_thread(ops.server_op, plan[1], "status", by=BY)
        return f"{plan[1]} risponde." if res.get("status") == "ok" else f"{plan[1]} non risponde."
    if kind == "leggi":
        res = await hub.handle_request(plan[1], "read", BY)
        state = str(res.get("state", ""))
        if res.get("status") == "ok" and state in STATES:
            return f"È {STATES[state]}."
        return "Non lo so."
    return "Non ho capito."


def enabled() -> bool:
    return bool((settings.get().config["voice"].get("veloce") or {}).get("attivo", False))


def hint() -> str:
    """Parole da suggerire a Whisper tiny: i comandi, le stanze e i server. Solo parole, mai frasi intere."""
    names = list(house.load()["stanze"]) + list(settings.get().hosts)
    return ("Jarvis, accendi, spegni, accesa, spenta, luci, luce, lampada, PC, meteo, che tempo fa, che ore sono, pausa, "
            "musica, "
            + ", ".join(names) + ".")


def echo_of_hint(text: str) -> bool:
    """Sul rumore Whisper ripete le parole suggerite: un elenco di almeno tre voci preso da hint() non è una frase."""
    t = text.strip(" .").lower()
    return t.count(",") >= 2 and t in hint().lower()
