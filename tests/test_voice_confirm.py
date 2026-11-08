"""La regola del "confermo" a voce (docs/voce-struttura.md). I numeri dei test sono quelli del documento.

Tutto con orologio finto: nessun audio, nessuna rete. Lo schema tipico di ogni scena:
  azione in attesa  ->  Jarvis chiede la conferma (audio di N secondi)  ->  Stefano parla  ->  conferma_vocale(codice)
"""
import asyncio

import pytest

from jarvis.policy import confirmations, phrases
from jarvis.voice.confirm import VoiceConfirmer
from jarvis.voice.timeline import Timeline


class Clock:
    def __init__(self, t: float = 1000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> None:
        self.t += dt


class Runner:
    def __init__(self):
        self.calls = []

    def __call__(self, by):
        self.calls.append(by)
        return {"status": "ok", "by": by}


class Scene:
    """Una conversazione finta con il tempo sotto controllo."""

    def __init__(self, clock: Clock, net_margin: float = 0.0):
        self.c = clock
        self.tl = Timeline(clock=clock, net_margin=net_margin)
        self.events: list[tuple[float, callable]] = []   # cose che succedono mentre conferma_vocale aspetta
        self.vc = VoiceConfirmer(self.tl, clock=clock, sleep=self._sleep)
        self.runs: dict[str, Runner] = {}

    async def _sleep(self, dt: float) -> None:
        self.c.advance(dt)
        for ev in [e for e in self.events if e[0] <= self.c.t]:
            self.events.remove(ev)
            ev[1]()

    def pending(self, entity="switch.media", action="turn_on", risk="medium") -> str:
        run = Runner()
        cid = confirmations.add(entity, action, risk, "voce", run)["confirm_id"]
        self.runs[cid] = run
        self.c.advance(0.2)
        return cid

    def jarvis(self, seconds=3.0, playback_done_after=None):
        """Jarvis parla per `seconds`; l'orologio va alla fine del suo audio."""
        self.tl.jarvis_audio(seconds)
        self.c.advance(seconds)
        if playback_done_after is not None:
            self.tl.playback_done(at=self.c.t + playback_done_after)

    def stefano(self, text, after=0.6, duration=1.0, transcript_delay=0.0):
        """Stefano inizia a parlare `after` secondi da adesso; la trascrizione arriva alla fine della frase."""
        self.c.advance(after)
        self.tl.speech_start()
        self.c.advance(duration)
        self.tl.speech_end()
        if transcript_delay:
            when = self.c.t + transcript_delay
            self.events.append((when, lambda: self.tl.user_text(text, at=when)))
        else:
            self.tl.user_text(text)

    def confirm(self, cid):
        return asyncio.run(self.vc.confirm(cid))


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(confirmations.time, "time", c)  # stesso orologio anche per le attese e le scadenze
    return c


@pytest.fixture
def scene(clock):
    return Scene(clock)


def got(cid):
    p = confirmations.get(cid)
    return p["got"] if p else None


# ---------------- Tempi ----------------

def test_01_conferma_dopo_la_fine_di_jarvis(scene):
    cid = scene.pending()
    scene.jarvis(3.0)
    scene.stefano("Confermo.", after=0.6)
    assert scene.confirm(cid) == {"status": "ok", "by": "voce"}
    assert scene.runs[cid].calls == ["voce"]


def test_02_frase_iniziata_mentre_jarvis_parla(scene, actions_log):
    cid = scene.pending()
    scene.tl.jarvis_audio(3.0)
    scene.c.advance(2.0)                 # Jarvis sta ancora parlando
    scene.stefano("confermo", after=0.0, duration=1.5)
    res = scene.confirm(cid)
    assert res["status"] == "not_confirmed"
    assert got(cid) == [] and scene.runs[cid].calls == []
    assert actions_log()[-1].endswith("VOICE_NOT_CONFIRMED switch.media turn_on by=voce:durante_jarvis")


@pytest.mark.parametrize("after,ok", [(0.3, False), (0.49, False), (0.5, True), (0.8, True)])
def test_03_margine_di_mezzo_secondo(scene, after, ok):
    cid = scene.pending()
    scene.jarvis(2.0)
    scene.stefano("confermo", after=after)
    assert (scene.confirm(cid)["status"] == "ok") is ok


def test_04_playback_done_piu_tardi_della_stima(scene):
    cid = scene.pending()
    scene.jarvis(2.0, playback_done_after=1.0)   # il browser finisce 1 s dopo la stima
    scene.stefano("confermo", after=0.7)          # 0,7 s dopo la stima, ma ancora dentro il playback
    assert scene.confirm(cid)["status"] == "not_confirmed"


def test_04_playback_done_prima_della_stima_vale_la_stima(scene):
    cid = scene.pending()
    scene.tl.jarvis_audio(2.0)
    scene.tl.playback_done(at=scene.c.t + 1.0)    # prima della stima: vale la più tarda
    scene.c.advance(2.0)
    scene.stefano("confermo", after=0.3)
    assert scene.confirm(cid)["status"] == "not_confirmed"


def test_04_senza_playback_done_vale_la_stima_con_margine_di_rete(clock):
    s = Scene(clock, net_margin=0.3)
    cid = s.pending()
    s.jarvis(2.0)                                  # fine stimata = 2,0 + 0,3 di rete
    s.stefano("confermo", after=0.6)               # 0,6 < 0,3 + 0,5
    assert s.confirm(cid)["status"] == "not_confirmed"


def test_04_senza_playback_done_oltre_stima_e_margine(clock):
    s = Scene(clock, net_margin=0.3)
    cid = s.pending()
    s.jarvis(2.0)
    s.stefano("confermo", after=0.85)
    assert s.confirm(cid)["status"] == "ok"


def test_04_interruzione_chiude_l_audio_in_quell_istante(scene):
    cid = scene.pending()
    scene.tl.jarvis_audio(10.0)
    scene.c.advance(1.0)
    scene.tl.jarvis_interrupted()                  # pulsante "zitto" dopo 1 s
    scene.stefano("confermo", after=0.6)
    assert scene.confirm(cid)["status"] == "ok"


def test_05_frase_prima_dell_attesa_non_conta(scene):
    scene.jarvis(2.0)
    scene.stefano("confermo", after=0.6)           # detto prima che esista l'azione
    cid = scene.pending()
    scene.c.advance(2.0)
    assert scene.vc.late_wait == 1.5
    assert scene.confirm(cid)["status"] == "not_confirmed"
    assert scene.runs[cid].calls == []


def test_06_trascrizione_in_ritardo_entro_1_5_s(scene):
    cid = scene.pending()
    scene.jarvis(2.0)
    scene.stefano("confermo", after=0.6, transcript_delay=1.2)
    assert scene.confirm(cid)["status"] == "ok"


def test_06_trascrizione_troppo_in_ritardo(scene, actions_log):
    cid = scene.pending()
    scene.jarvis(2.0)
    scene.stefano("confermo", after=0.6, transcript_delay=2.0)
    assert scene.confirm(cid)["status"] == "not_confirmed"
    assert got(cid) == []
    assert actions_log()[-1].endswith("by=voce:nessuna_trascrizione")


def test_07_pezzi_di_frasi_diverse_non_si_sommano(scene):
    cid = scene.pending()
    scene.jarvis(2.0)
    scene.stefano("con", after=0.6)
    scene.stefano("fermo", after=3.0)              # frase nuova, ben oltre la finestra di attacco
    assert scene.confirm(cid)["status"] == "not_confirmed"


def test_07_trascrizione_senza_frase_non_conferma(scene):
    cid = scene.pending()
    scene.jarvis(2.0)
    scene.c.advance(5.0)
    scene.tl.user_text("confermo")                 # nessuna frase rilevata dal VAD: inizio sconosciuto
    assert scene.confirm(cid)["status"] == "not_confirmed"


# ---------------- Contenuto ----------------

def test_08_confermo_detto_da_jarvis_non_vale_come_stefano(scene):
    cid = scene.pending()
    scene.vc.jarvis_turn_end()
    scene.tl.jarvis_audio(2.0)
    scene.c.advance(2.6)
    # nessuna frase di Stefano: solo la trascrizione di Jarvis (gestita come eco, vedi test 12)
    assert scene.confirm(cid)["status"] in ("not_confirmed",)
    assert scene.runs[cid].calls == []


@pytest.mark.parametrize("text", ["non confermo", "Confermo... no, aspetta", "annulla", "no", "confermo, stop"])
def test_09_rifiuti(scene, text, actions_log):
    cid = scene.pending()
    scene.jarvis(2.0)
    scene.stefano(text)
    assert scene.confirm(cid)["status"] == "not_confirmed"
    assert got(cid) == []


@pytest.mark.parametrize("text", ["Confirmo.", "confermato", "conferma", "confermare"])
def test_10_parole_simili_non_valgono_ma_si_registrano(scene, text, actions_log):
    cid = scene.pending()
    scene.jarvis(2.0)
    scene.stefano(text)
    assert scene.confirm(cid)["status"] == "not_confirmed"
    last = actions_log()[-1]
    assert last.endswith("VOICE_NOT_CONFIRMED switch.media turn_on by=voce:parola_simile")
    assert text.lower().strip(".") not in last.lower()        # il testo detto non finisce nel registro


def test_11_conferma_vocale_senza_che_stefano_abbia_parlato(scene, actions_log):
    cid = scene.pending()
    scene.jarvis(2.0)
    assert scene.confirm(cid)["status"] == "not_confirmed"
    assert scene.runs[cid].calls == []
    assert actions_log()[-1].endswith("by=voce:nessuna_frase")


# ---------------- Eco ----------------

@pytest.mark.parametrize("chunks", [["Procedo con il riavvio, confermo."], ["Ok, confer", "mo il riavvio"],
                                    [" CONFERMO!"], ["dimmi: «confermo»"]])
def test_12_confermo_nella_voce_di_jarvis_annulla_tutto(scene, actions_log, chunks):
    a = scene.pending()
    b = scene.pending("button.riavvia", "press", "high")
    cancelled = []
    for ch in chunks:
        cancelled += scene.vc.jarvis_text(ch)
    assert {r["confirm_id"] for r in cancelled} == {a, b}
    assert confirmations.list_pending() == []
    log = actions_log()
    assert sum("ECHO_CONFERMO" in line for line in log) == 2
    assert any(line.endswith("ECHO_CONFERMO button.riavvia press by=sistema") for line in log)


@pytest.mark.parametrize("text", ["Procedo? Dammi la conferma.", "Vuoi confermare?", "Confermato il riavvio.",
                                  "Mi serve una conferma dalla dashboard."])
def test_12_non_scatta_per_parole_simili(scene, text):
    cid = scene.pending()
    assert scene.vc.jarvis_text(text) == []
    assert confirmations.get(cid) is not None


def test_12_si_azzera_a_fine_turno(scene):
    scene.pending()
    scene.vc.jarvis_text("Ok, confer")
    scene.vc.jarvis_turn_end()
    assert scene.vc.jarvis_text("mo che va bene") == []   # "confer" e "mo" in turni diversi
    assert len(confirmations.list_pending()) == 1


def test_12_eco_senza_attese_si_registra(scene, actions_log):
    assert scene.vc.jarvis_text("confermo") == []
    assert actions_log()[-1].endswith("ECHO_CONFERMO voce output_transcription by=sistema")


def test_09_il_no_dopo_il_confermo_vince(scene):
    cid = scene.pending()
    scene.jarvis()
    scene.stefano("confermo")
    scene.stefano("no, aspetta")
    assert scene.confirm(cid)["status"] == "not_confirmed"


def test_12_scatta_di_nuovo_nel_turno_dopo(scene):
    scene.pending()
    assert len(scene.vc.jarvis_text("confermo")) == 1
    scene.vc.jarvis_turn_end()
    scene.pending("switch.altro")
    assert len(scene.vc.jarvis_text("confermo")) == 1


def test_12_una_riga_sola_per_turno(scene, actions_log):
    scene.vc.jarvis_text("confermo")
    scene.vc.jarvis_text(", confermo davvero")
    assert len(actions_log()) == 1


def test_13_dopo_l_eco_il_confermo_di_stefano_e_scaduto(scene):
    cid = scene.pending()
    scene.vc.jarvis_text("confermo")
    scene.jarvis(2.0)
    scene.stefano("confermo")
    assert scene.confirm(cid)["status"] == "expired"
    assert scene.runs[cid].calls == []


# ---------------- Più azioni in attesa ----------------

def test_14_due_attese_ambiguous(scene, actions_log):
    a = scene.pending()
    b = scene.pending("button.riavvia", "press", "high")
    scene.jarvis(2.0)
    scene.stefano("confermo")
    res = scene.confirm(a)
    assert res["status"] == "ambiguous"
    assert {i["confirm_id"] for i in res["items"]} == {a, b}
    assert {i["entity"] for i in res["items"]} == {"switch.media", "button.riavvia"}
    assert "annullare" in res["detail"]
    assert got(a) == [] and got(b) == []
    assert scene.runs[a].calls == [] and scene.runs[b].calls == []
    assert actions_log()[-1].endswith("VOICE_AMBIGUOUS switch.media turn_on by=voce")


def test_15_codice_sbagliato(scene):
    cid = scene.pending()
    scene.jarvis(2.0)
    scene.stefano("confermo")
    assert scene.confirm("zzzzzz")["status"] == "not_confirmed"
    assert got(cid) == []


def test_15_nessuna_attesa(scene):
    scene.jarvis(2.0)
    scene.stefano("confermo")
    assert scene.confirm("abcdef")["status"] == "expired"


# ---------------- Rischio ----------------

def test_16_medium_basta_la_voce(scene):
    cid = scene.pending(risk="medium")
    scene.jarvis(2.0)
    scene.stefano("confermo")
    assert scene.confirm(cid)["status"] == "ok"


def test_16_high_doppia_conferma_a_voce(scene):
    cid = scene.pending("button.riavvia", "press", "high")
    scene.jarvis(3.0)                                           # Jarvis legge l'azione precisa
    scene.stefano("confermo")
    w = scene.confirm(cid)
    assert w["status"] == "waiting" and w["missing"] == ["voice"] and got(cid) == ["voice"]
    assert scene.runs[cid].calls == []
    scene.jarvis(1.5)                                           # ripetizione breve
    scene.stefano("confermo")
    assert scene.confirm(cid) == {"status": "ok", "by": "voce"}
    assert scene.runs[cid].calls == ["voce"]


def test_16_high_una_sola_frase_non_conferma_due_volte(scene, actions_log):
    """Sessione finta: il modello chiama conferma_vocale due volte di fila sulla stessa frase."""
    cid = scene.pending("button.riavvia", "press", "high")
    scene.jarvis(3.0)
    scene.stefano("confermo, confermo")
    assert scene.confirm(cid)["status"] == "waiting"
    assert scene.confirm(cid)["status"] == "not_confirmed"      # stessa frase: iniziata prima della prima conferma
    assert scene.confirm(cid)["status"] == "not_confirmed"
    assert got(cid) == ["voice"] and scene.runs[cid].calls == []


def test_16_high_seconda_conferma_senza_ripetizione_di_jarvis(scene, actions_log):
    cid = scene.pending("button.riavvia", "press", "high")
    scene.jarvis(3.0)
    scene.stefano("confermo")
    assert scene.confirm(cid)["status"] == "waiting"
    scene.stefano("confermo", after=1.0)                        # frase nuova, ma Jarvis non ha ripetuto l'azione
    assert scene.confirm(cid)["status"] == "not_confirmed"
    assert actions_log()[-1].endswith("VOICE_NOT_CONFIRMED button.riavvia press by=voce:prima_di_jarvis")
    assert scene.runs[cid].calls == []


def test_16_prima_conferma_prima_che_jarvis_legga_l_azione(scene):
    cid = scene.pending()
    scene.stefano("confermo")                                   # Jarvis non ha ancora detto cosa farà
    assert scene.confirm(cid)["status"] == "not_confirmed"
    assert scene.runs[cid].calls == []


def test_16_echo_dopo_la_prima_conferma_annulla_l_high(scene):
    cid = scene.pending("button.riavvia", "press", "high")
    scene.jarvis(3.0)
    scene.stefano("confermo")
    assert scene.confirm(cid)["status"] == "waiting"
    scene.vc.jarvis_text("Dimmi confermo per procedere")        # Jarvis pronuncia la parola: si annulla tutto
    assert confirmations.get(cid) is None and scene.runs[cid].calls == []


# ---------------- Annullamento a voce ----------------

def test_20_annulla_solo_quella(scene):
    a = scene.pending()
    b = scene.pending("button.riavvia", "press", "high")
    confirmations.confirm(b, "voice", "voce")              # b ha già la prima conferma
    assert scene.vc.cancel(a)["status"] == "rejected"
    assert confirmations.get(a) is None
    assert got(b) == ["voice"]


def test_21_il_confermo_detto_prima_dell_annullamento_non_vale(scene):
    a = scene.pending()
    b = scene.pending("switch.alta", "turn_off", "medium")
    scene.jarvis(2.0)
    scene.stefano("confermo")                                   # due attese: ambiguous
    assert scene.confirm(a)["status"] == "ambiguous"
    scene.jarvis(2.0)                                           # "Quale annullo?"
    scene.stefano("annulla la presa media")
    assert scene.vc.cancel(a)["status"] == "rejected"
    res = scene.confirm(b)                                      # resta b: il vecchio "confermo" non vale
    assert res["status"] == "not_confirmed"
    assert scene.runs[b].calls == []


def test_22_confermo_nuovo_dopo_l_annullamento(scene):
    a = scene.pending()
    b = scene.pending("switch.alta", "turn_off", "medium")
    scene.jarvis(2.0)
    scene.stefano("confermo")
    scene.confirm(a)
    scene.jarvis(2.0)
    scene.stefano("annulla la presa media")
    scene.vc.cancel(a)
    scene.jarvis(2.0)                                           # "Fatto. Procedo con l'altra? Dammi la conferma."
    scene.stefano("confermo", after=0.6)
    assert scene.confirm(b)["status"] == "ok"
    assert scene.runs[b].calls == ["voce"]


def test_22_confermo_subito_dopo_la_risposta_di_jarvis_no(scene):
    a = scene.pending()
    b = scene.pending("switch.alta", "turn_off", "medium")
    scene.vc.cancel(a)
    scene.jarvis(2.0)
    scene.stefano("confermo", after=0.2)                        # dentro il mezzo secondo
    assert scene.confirm(b)["status"] == "not_confirmed"


def test_23_annulla_codice_inesistente(scene):
    a = scene.pending()
    before = confirmations.last_change()
    assert scene.vc.cancel("zzzzzz")["status"] == "expired"
    assert confirmations.get(a) is not None
    assert confirmations.last_change() == before


def test_24_annulla_non_conferma_mai(scene):
    a = scene.pending()
    b = scene.pending("button.riavvia", "press", "high")
    confirmations.confirm(b, "voice", "voce")
    scene.vc.cancel(a)
    assert got(b) == ["voice"]
    assert scene.runs[b].calls == [] and scene.runs[a].calls == []


def test_25_annulla_con_una_sola_attesa_senza_confermo(scene):
    cid = scene.pending()
    scene.jarvis(2.0)
    scene.stefano("no, lascia stare")
    assert scene.vc.cancel(cid)["status"] == "rejected"
    assert confirmations.list_pending() == []
    assert scene.runs[cid].calls == []


def test_21_anche_una_conferma_da_mark_lv_azzera_i_vecchi_confermo(scene):
    a = scene.pending()
    b = scene.pending("switch.alta", "turn_off", "medium")
    scene.jarvis(2.0)
    scene.stefano("confermo")                                   # due attese: ambiguous
    assert scene.confirm(a)["status"] == "ambiguous"
    scene.c.advance(1.0)
    assert confirmations.confirm(a, "voice", "mark-lv-voice")["status"] == "ok"   # a parte da Mark LV
    assert scene.confirm(b)["status"] == "not_confirmed"        # il "confermo" di prima non vale per b
    assert scene.runs[b].calls == []


def test_07_trascrizione_arrivata_troppo_dopo_la_frase_non_conferma(scene):
    cid = scene.pending()
    scene.jarvis(2.0)
    scene.stefano("", after=0.6)                                # il VAD sente una frase, nessuna trascrizione
    scene.c.advance(3.0)                                        # oltre la finestra di 2 s
    scene.tl.user_text("confermo")                              # testo senza frase: inizio sconosciuto
    assert scene.confirm(cid)["status"] == "not_confirmed"
    assert scene.runs[cid].calls == []


def test_parola_simile_e_parola_giusta_insieme():
    assert phrases.is_near_miss("confermato") is True
    assert phrases.is_near_miss("confermo, confermato") is False
    assert phrases.is_near_miss("ciao") is False
