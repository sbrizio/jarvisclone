"""Dashboard collegate (WebSocket /ws), resoconto degli esiti e azioni asincrone condivise da API e voce."""
import asyncio

from jarvis import actions, events, house, hud, shell
from jarvis.policy import confirmations

clients: set = set()


async def send_all(msg: dict) -> None:
    """Iscritto al bus: manda ogni evento a tutte le dashboard collegate."""
    if msg.get("type") == "voice":
        hud.voice.update(engine=msg.get("engine"), model=msg.get("model"), paused=msg.get("paused") or {})
    elif msg.get("type") == "voice_state":
        hud.voice["awake"] = msg.get("awake", False)
    for ws in list(clients):
        try:
            await ws.send_json(msg)
        except Exception:
            clients.discard(ws)


async def push_pending() -> None:
    await events.publish({"type": "pending", "items": confirmations.list_pending()})


async def report(res: dict) -> None:
    """Traduce l'esito di un'azione in un messaggio leggibile per la dashboard (testi identici al v1)."""
    st = res.get("status")
    what = f"{res.get('entity', '')} {res.get('action', '')}".strip()
    cid = res.get("confirm_id", "")
    ev = events.ev
    if st == "ok":
        extra = f" (stato: {res['state']})" if "state" in res else ""
        await events.publish(ev("result", f"{what} eseguito{extra}"))
    elif st == "needs_confirmation":
        await events.publish(ev("confirm", f"{what}: serve conferma, codice {cid}"))
    elif st == "waiting":
        await events.publish(ev("confirm", f"{what}: codice {cid}, prima conferma a voce, manca la seconda"))
    elif st == "denied":
        await events.publish(ev("denied", f"{what}: non consentito"))
    elif st == "rejected":
        await events.publish(ev("denied", f"{what}: rifiutato"))
    elif st == "expired":
        await events.publish(ev("error", f"codice {cid}: scaduto o inesistente"))
    elif st == "not_confirmed":
        await events.publish(ev("confirm", f"codice {cid}: non confermato, serve la parola 'confermo'"))
    else:
        await events.publish(ev("error", f"{what}: {res.get('detail', st)}"))
    await push_pending()


async def handle_request(entity: str, action: str, by: str, *extra) -> dict:
    """extra: la luminosità, solo da esegui_azione."""
    await events.publish(events.ev("tool", f"{entity} → {action}", by=by))
    res = await asyncio.to_thread(actions.request_action, entity, action, by, *extra)
    await report(res)
    return res


async def run_scene(name: str, by: str) -> dict:
    """Ogni passo è una richiesta normale: rules e conferme valgono come per le azioni fatte una per una."""
    steps = house.steps_of(name)
    if steps is None:
        res = {"status": "error", "entity": f"scena {name}", "action": "attiva",
               "detail": f"scena sconosciuta. Scene: {', '.join(house.scenes()) or 'nessuna'}"}
        await report(res)
        return res
    results = []
    for step in steps:
        extra = (step["luminosita"],) if step.get("luminosita") else ()
        r = await handle_request(str(step.get("entity", "")), str(step.get("azione", "")), by, *extra)
        results.append({k: r.get(k) for k in ("entity", "action", "status", "confirm_id", "risk") if r.get(k)})
    house.mark_active(name)
    waiting = sum(r["status"] == "needs_confirmation" for r in results)
    done = sum(r["status"] == "ok" for r in results)
    return {"status": "ok" if done == len(results) else "partial", "entity": f"scena {name}", "action": "attiva",
            "state": f"{done} azioni fatte su {len(results)}" + (f", {waiting} in attesa di conferma" if waiting else ""),
            "passi": results}


async def do_confirm(cid: str, channel: str, by: str) -> dict:
    res = await asyncio.to_thread(confirmations.confirm, cid, channel, by)
    await report(res)
    return res


async def do_reject(cid: str, by: str) -> dict:
    res = await asyncio.to_thread(confirmations.reject, cid, by)
    await report(res)
    return res


async def expiry_loop(interval: float = 2.0) -> None:
    """Avvisa le dashboard quando l'elenco delle attese cambia (anche per scadenza)."""
    last = last_root = None
    while True:
        await asyncio.sleep(interval)
        ids = [p["confirm_id"] for p in confirmations.list_pending()]
        if ids != last:
            last = ids
            await push_pending()
        rooted = shell.list_sessions()
        if rooted != last_root:
            last_root = rooted
            await events.publish({"type": "root_sessions", "items": rooted})
