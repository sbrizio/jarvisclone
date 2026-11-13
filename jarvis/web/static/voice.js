// Il browser come microfono e casse di Jarvis: 16 kHz in entrata, 24 kHz in uscita, AudioWorklet. Lo usano HUD e /voce.
function JarvisVoice({key, log, state, controls}) {
  const WORKLET = `class Mic extends AudioWorkletProcessor {
    process(inputs) { const c = inputs[0][0]; if (c) this.port.postMessage(c.slice()); return true; }
  }
  registerProcessor('mic', Mic);`;
  const wsBase = () => (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host;
  let audio = null, wantWake = false, lock = null;
  // schermo acceso mentre la sessione è attiva (dove il browser lo consente: HTTPS)
  async function keepAwake() {
    try { if (audio && navigator.wakeLock && document.visibilityState === 'visible') lock = await navigator.wakeLock.request('screen'); } catch (e) {}
  }
  document.addEventListener('visibilitychange', keepAwake);

  function send(type) { if (audio && audio.ws.readyState === 1) audio.ws.send(JSON.stringify({type})); }
  function beep(ctx) {
    const o = ctx.createOscillator(), g = ctx.createGain();
    o.frequency.value = 880; g.gain.value = 0.06;
    o.connect(g); g.connect(ctx.destination); o.start(); o.stop(ctx.currentTime + 0.12);
  }
  function rms(analyser) {
    const d = new Float32Array(analyser.fftSize);
    analyser.getFloatTimeDomainData(d);
    return Math.sqrt(d.reduce((s, x) => s + x * x, 0) / d.length);
  }
  async function start() {
    if (!navigator.mediaDevices) {
      alert('Il browser blocca il microfono su http: serve il flag di Chrome o HTTPS.');
      return;
    }
    const stream = await navigator.mediaDevices.getUserMedia({audio: {channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true}});
    const inCtx = new AudioContext({sampleRate: 16000});
    await inCtx.audioWorklet.addModule(URL.createObjectURL(new Blob([WORKLET], {type: 'application/javascript'})));
    const node = new AudioWorkletNode(inCtx, 'mic');
    const source = inCtx.createMediaStreamSource(stream);
    source.connect(node);
    const micLevel = inCtx.createAnalyser(); source.connect(micLevel);
    const outCtx = new AudioContext({sampleRate: 24000});
    const out = outCtx.createAnalyser(); out.connect(outCtx.destination);
    await inCtx.resume(); await outCtx.resume();
    const ws = new WebSocket(wsBase() + '/audio?key=' + encodeURIComponent(key));
    ws.binaryType = 'arraybuffer';
    ws.onopen = () => { if (wantWake) send('wake'); wantWake = false; };
    audio = {ws, stream, inCtx, outCtx, micLevel, out};
    keepAwake();
    controls(true);
    state('Collegamento...');

    let buf = [], n = 0;
    node.port.onmessage = e => {
      buf.push(e.data); n += e.data.length;
      if (n < 1600) return;
      const pcm = new Int16Array(n); let o = 0;
      for (const b of buf) for (let i = 0; i < b.length; i++) { const s = Math.max(-1, Math.min(1, b[i])); pcm[o++] = s < 0 ? s * 0x8000 : s * 0x7fff; }
      buf = []; n = 0;
      if (ws.readyState === 1) ws.send(pcm.buffer);
    };

    let next = 0; const playing = new Set();
    ws.onmessage = m => {
      if (typeof m.data === 'string') {
        const e = JSON.parse(m.data);
        if (e.type === 'state') { state(e.awake ? 'In ascolto' : "Dorme: di' Hey Jarvis"); if (e.awake) beep(outCtx); }
        if (e.type === 'interrupted') { playing.forEach(s => { s.onended = null; try { s.stop(); } catch (x) {} }); playing.clear(); next = 0; send('playback_done'); }
        if (e.type === 'busy') { log('error', 'Un altro dispositivo sta già usando la voce'); stop(); }
        return;
      }
      const pcm = new Int16Array(m.data), f = new Float32Array(pcm.length);
      for (let i = 0; i < pcm.length; i++) f[i] = pcm[i] / 32768;
      const b = outCtx.createBuffer(1, f.length, 24000);
      b.copyToChannel(f, 0);
      const s = outCtx.createBufferSource();
      s.buffer = b; s.connect(out);
      const t = Math.max(outCtx.currentTime, next);
      s.start(t); next = t + b.duration;
      playing.add(s);
      s.onended = () => { playing.delete(s); if (!playing.size) send('playback_done'); };
    };
    ws.onclose = stop;
  }
  function stop() {
    if (!audio) return;
    const a = audio; audio = null;
    if (lock) { lock.release().catch(() => {}); lock = null; }
    a.ws.onclose = null;
    try { a.ws.close(); } catch (e) {}
    a.stream.getTracks().forEach(t => t.stop());
    a.inCtx.close(); a.outCtx.close();
    controls(false);
    state('Microfono spento');
  }
  const begin = () => start().catch(e => { log('error', 'Microfono: ' + e.message); stop(); });
  return {
    send, stop, start: begin,
    toggle: () => audio ? stop() : begin(),
    // un tocco solo (iPhone): apre microfono e audio se servono, poi sveglia Jarvis senza la parola
    talk: () => { if (audio) send('wake'); else { wantWake = true; begin(); } },
    active: () => !!audio,
    level: () => audio ? Math.max(rms(audio.micLevel), rms(audio.out)) : 0,
  };
}
