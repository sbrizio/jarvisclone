"""Chat scritta: stesso cervello, strumenti e memoria della voce, via il router llm.py.

La chat non conferma mai: conferma_vocale non esiste qui, e anche se il modello la chiamasse verrebbe negata.
Le conferme nascono solo dalla trascrizione di Stefano nella sessione vocale. Annullare si può.
Una domanda alla volta: la conversazione condivisa resta in ordine.
"""
import asyncio
import json
import logging

from jarvis import events, llm
from jarvis.brain import conversation
from jarvis.policy import phrases
from jarvis.voice import prompt
from jarvis.voice.tools import DECLARATIONS, ToolBox
from jarvis.web import hub

log = logging.getLogger("jarvis.chat")
MAX_ROUNDS = 6          # giri di strumenti per una domanda
MAX_INPUT = 2000
NOT_IN_CHAT = {"conferma_vocale", "dormi", "telecamera"}
_lock = asyncio.Lock()


def _lower(schema):
    """Le dichiarazioni sono nel formato Gemini (tipi in maiuscolo); i servizi OpenAI li vogliono in minuscolo."""
    if isinstance(schema, dict):
        return {k: (v.lower() if k == "type" and isinstance(v, str) else _lower(v)) for k, v in schema.items()}
    return schema


TOOLS = [{"type": "function", "function": {"name": d["name"], "description": d["description"],
                                           "parameters": _lower(d["parameters"])}}
         for d in DECLARATIONS if d["name"] not in NOT_IN_CHAT]


class ChatToolBox(ToolBox):
    by = "chat"

    def __init__(self) -> None:
        super().__init__(confirmer=None, on_sleep=lambda: None)

    async def _dispatch(self, name: str, a: dict) -> dict:
        if name in NOT_IN_CHAT:
            return {"status": "denied", "detail": "in chat non si conferma: la conferma si dà solo a voce"}
        if name == "annulla_azione":
            return await hub.do_reject(str(a.get("codice", "")).strip().lower(), "chat")
        return await super()._dispatch(name, a)


def _history() -> list[dict]:
    rows = conversation.recent(limit=16)
    return [{"role": "user" if who == "stefano" else "assistant",
             "content": f"[{channel}] {text}" if channel == "voce" else text} for _, who, channel, text in rows]


def _args(raw) -> dict:
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


async def ask(text: str, chat=llm.chat) -> dict:
    text = str(text or "").strip()[:MAX_INPUT]
    if not text:
        return {"status": "error", "detail": "messaggio vuoto"}
    async with _lock:
        history = _history()
        conversation.add("stefano", "chat", text)
        await events.publish(events.ev("heard", text, by="chat"))
        msgs = [{"role": "system", "content": prompt.build("chat")}, *history,
                {"role": "user", "content": conversation.clean(text)}]
        box, service, reply = ChatToolBox(), "", ""
        try:
            for _ in range(MAX_ROUNDS):
                service, msg, _ = await asyncio.to_thread(chat, msgs, tools=TOOLS, max_tokens=1500)
                calls = msg.get("tool_calls") or []
                reply = (msg.get("content") or "").strip()
                if not calls:
                    break
                msgs.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
                for c in calls:
                    fn = c.get("function") or {}
                    res = await box.run(str(fn.get("name", "")), _args(fn.get("arguments")))
                    msgs.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                 "content": json.dumps(res, ensure_ascii=False)[:6000]})
            else:
                reply = reply or "Mi sono fermato: troppi passaggi per una domanda sola."
        except RuntimeError as e:
            log.warning("chat: nessun servizio ha risposto: %s", str(e)[:80])
            await events.publish(events.ev("error", "Chat: nessun servizio LLM disponibile"))
            return {"status": "error", "detail": "Nessun servizio LLM disponibile adesso: riprova tra poco."}
        reply = phrases.YES.sub("conferma", reply) or "Fatto."      # la parola spetta solo a Stefano
        conversation.add("jarvis", "chat", reply)
        await events.publish(events.ev("say", reply, by="chat"))
        return {"status": "ok", "reply": reply, "service": service}
