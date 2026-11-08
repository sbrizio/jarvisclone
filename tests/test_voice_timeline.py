"""Linea del tempo e pulizia delle trascrizioni."""
from jarvis.policy import confirmations
from jarvis.voice.timeline import Timeline
from jarvis.voice.transcript import TurnText, clean, is_repeat_chunk


class Clock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


def test_audio_accodato_allunga_la_stima():
    c = Clock()
    tl = Timeline(clock=c, net_margin=0.3)
    sp = tl.jarvis_audio(1.0)
    c.t += 0.1
    tl.jarvis_audio(1.0)                      # arriva prima che il primo pezzo sia finito: si accoda
    assert sp.end == 100.0 + 2.0 + 0.3
    assert tl.jarvis_speaking(at=102.2) and not tl.jarvis_speaking(at=102.31)
    assert len(tl.jarvis) == 1


def test_turno_nuovo_dopo_una_pausa():
    c = Clock()
    tl = Timeline(clock=c, net_margin=0.0)
    tl.jarvis_audio(1.0)
    c.t += 5.0
    tl.jarvis_audio(1.0)
    assert len(tl.jarvis) == 2
    assert not tl.jarvis_speaking(at=103.0)


def test_blocco_con_margine():
    c = Clock()
    tl = Timeline(clock=c, net_margin=0.0)
    tl.jarvis_audio(2.0)
    assert tl.blocked_by_jarvis(101.0, 0.5)
    assert tl.blocked_by_jarvis(102.4, 0.5)
    assert not tl.blocked_by_jarvis(102.5, 0.5)
    assert not tl.blocked_by_jarvis(99.0, 0.5)


def test_trascrizione_in_ritardo_si_attacca_all_ultima_frase():
    c = Clock()
    tl = Timeline(clock=c, attach_window=2.0)
    u = tl.speech_start()
    c.t += 1.0
    tl.speech_end()
    c.t += 1.5
    assert tl.user_text("Confermo.") is u
    assert u.text == "Confermo."


def test_frase_nuova_chiude_quella_aperta():
    c = Clock()
    tl = Timeline(clock=c)
    a = tl.speech_start()
    c.t += 1.0
    b = tl.speech_start()
    assert a.end == 101.0 and b.end is None
    tl.user_text(" ciao")
    assert b.text == "ciao" and a.text == ""


def test_pezzi_con_spazi_originali_e_doppioni():
    c = Clock()
    tl = Timeline(clock=c)
    u = tl.speech_start()
    for ch in ["Riavvia il serv", "izio docker", "izio docker", " su nodo1."]:
        tl.user_text(ch)
    assert u.text == "Riavvia il servizio docker su nodo1."


def test_utterances_since_esclude_inizio_sconosciuto():
    c = Clock()
    tl = Timeline(clock=c)
    tl.user_text("orfana")
    c.t += 1
    tl.speech_start()
    assert [u.start for u in tl.utterances_since(0)] == [101.0]


def test_clean_e_doppioni():
    assert clean("ciao<ctrl46> mondo\x07") == "ciao mondo"
    assert is_repeat_chunk("sì", ["sì"]) and not is_repeat_chunk("sì", ["no"])
    assert is_repeat_chunk("il nodo pve è acceso", ["Il turno: ", "il nodo pve è acceso da ieri"])
    t = TurnText()
    assert t.add("Ok, confer") and t.add("mo") and not t.add("")
    assert t.raw == "Ok, confermo" and t.text == "Ok, confermo"


def test_last_change_si_muove_con_l_elenco_e_con_la_prima_conferma_high():
    cid = confirmations.add("x", "y", "high", "voce", lambda by: {"status": "ok"})["confirm_id"]
    t1 = confirmations.last_change()
    assert t1 > 0
    confirmations.list_pending()                         # leggere non cambia niente
    assert confirmations.last_change() == t1
    confirmations.confirm(cid, "voice", "voce")          # prima conferma: la seconda deve venire da una frase nuova
    assert confirmations.last_change() >= t1
    confirmations.reject(cid, "voce")
    assert confirmations.last_change() >= t1
    assert confirmations.reject(cid, "voce")["status"] == "expired"


def test_trascrizione_oltre_la_finestra_resta_orfana():
    c = Clock()
    tl = Timeline(clock=c, attach_window=2.0)
    u = tl.speech_start()
    c.t += 1.0
    tl.speech_end()
    c.t += 2.5
    orphan = tl.user_text("confermo")
    assert orphan is not u and orphan.start is None and u.text == ""
