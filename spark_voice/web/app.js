"use strict";
const $ = id => document.getElementById(id), make = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
const S = { state: "idle", about: null, open: false, bubbles: {}, playEnd: 0, rate: 24000, played: 0, sent: 0, cuts: 0 };
let ws, ctx, out, meterOut, meterIn, mic, playing = new Set(), phrase = null, wait = 500, toastT;

const toast = t => { $("toast").textContent = t; $("toast").classList.add("on"); clearTimeout(toastT); toastT = setTimeout(() => $("toast").classList.remove("on"), 3800); };
async function api(path, body) {
  const r = await fetch("api/" + path, body ? { method: "POST", headers: { "Content-Type": "application/json", "X-Spark": "1" }, body: JSON.stringify(body) } : {});
  const o = await r.json(); if (!r.ok) throw Error(o.error || "error " + r.status); return o;
}
const say = m => { if (ws && ws.readyState === 1) ws.send(m instanceof ArrayBuffer ? m : JSON.stringify(m)); };

// ---- the live connection ----
function connect() {
  ws = new WebSocket(location.origin.replace(/^http/, "ws") + "/api/live"); ws.binaryType = "arraybuffer";
  ws.onopen = () => { $("lost").hidden = true; wait = 500; if (S.open) say({ type: "listen" }); };
  ws.onmessage = e => typeof e.data === "string" ? handle(JSON.parse(e.data)) : play(e.data);
  ws.onclose = () => { $("lost").hidden = false; hush(); show("idle"); setTimeout(connect, wait); wait = Math.min(8000, wait * 1.7); };
}
function handle(m) {
  if (m.type === "engines") about(m);
  else if (m.type === "state") show(m.state);
  else if (m.type === "speech") { S.hearing = true; words(); }
  else if (m.type === "heard") { S.hearing = false; line("me", m.text, m.turn); }
  else if (m.type === "say") sentence(m);
  else if (m.type === "audio") S.rate = m.rate;
  else if (m.type === "interrupted") cut(m);
  else if (m.type === "times" || m.type === "done") { if (m.type === "done") finished(m.turn); speed(m.ms); }
  else if (m.type === "unheard") note("I didn't catch any words.");
  else if (m.type === "error") { finished(m.turn); note(m.text, true); }
  else if (m.type === "home") house(m.home);
}
function about(m) {
  S.about = m; $("demo").hidden = !m.demo.length; $("demo").textContent = m.demo.length === 3 ? "Demo" : "Demo " + m.demo.join(" and ");
  $("where").textContent = m.cloud ? "Cloud brain: your words leave home" : "Local only"; $("where").className = "pill " + (m.cloud ? "warn" : "ok");
  const c = $("chips"); c.hidden = !m.phrases.length;
  if (c.childElementCount !== m.phrases.length) c.replaceChildren(...m.phrases.map(p => make("button", { textContent: p, onclick: () => sample(p) })));
  house(m.home); words();
}
function house(h) { $("house").hidden = !h; if (h) $("house").replaceChildren(...Object.entries(h).map(([k, v]) => make("div", {}, make("dt", { textContent: k }), make("dd", { textContent: v })))); }

// ---- what the page says ----
function show(state) { S.state = state; if (state !== "listening") S.hearing = false; Bubble.mode = document.body.dataset.state = state; words(); }
function words() {
  const t = { idle: "Tap to talk", listening: S.hearing || phrase ? "Hearing you" : "Listening", thinking: "Thinking", speaking: "Speaking" }[S.state], real = S.about && !S.about.demo.includes("ears");
  $("state").textContent = t;
  $("hint").textContent = S.state === "speaking" ? (S.open || phrase ? "Just start talking to interrupt, or tap" : real ? "Tap to interrupt" : "Press another phrase to talk over it, or tap") : S.state === "listening" && !phrase ? "Tap to switch the microphone off" : S.state === "idle" ? (real ? "The microphone is off" : "No microphone needed: press a sample phrase") : "";
  $("bubble").setAttribute("aria-label", S.state === "speaking" || S.state === "thinking" ? "Interrupt" : S.open ? "Switch the microphone off" : "Start talking");
}
const down = () => { const t = $("talk"); t.scrollTop = t.scrollHeight; };
function line(who, text, turn) { $("empty")?.remove(); const e = make("p", { className: who, textContent: text }); $("talk").append(e); S.bubbles[who + turn] = e; down(); return e; }
function note(text, bad) { $("empty")?.remove(); $("talk").append(make("p", { className: "note" + (bad ? " bad" : ""), textContent: text })); down(); }
function sentence(m) {
  const e = S.bubbles["it" + m.turn] || line("it", "", m.turn), s = make("span", { className: "later", textContent: m.text + " " });
  e.append(s); down();
  s.timer = setTimeout(() => s.classList.remove("later"), Math.max(0, m.in * 1000 - 60));
}
const spans = turn => [...(S.bubbles["it" + turn]?.querySelectorAll("span") || [])];
function finished(turn) { for (const s of spans(turn)) { clearTimeout(s.timer); s.classList.remove("later"); } }
function cut(m) {
  hush(); S.cuts++; Bubble.cut();
  if (m.again) { for (const s of spans(m.turn)) clearTimeout(s.timer); S.bubbles["me" + m.turn]?.remove(); S.bubbles["it" + m.turn]?.remove(); return; }
  const e = S.bubbles["it" + m.turn]; if (!e) return;
  for (const s of spans(m.turn)) clearTimeout(s.timer);
  e.classList.add("cut"); e.append(make("small", { textContent: "Interrupted" })); down();
}
const COLORS = { pause: ["#33566b", "Waiting for you to finish"], ears: ["#7dffc0", "Hearing"], brain: ["#50d7ff", "Thinking"], voice: ["#a9a2ff", "Voice"] };
function speed(ms) {
  $("speed").hidden = false; $("total").textContent = (ms.total / 1000).toFixed(2) + " s"; $("speednote").textContent = S.about.demo.length ? "to the first sound (demo engines, not a speed test)" : "from your last word to the first sound";
  $("bar").replaceChildren(...Object.keys(COLORS).filter(k => ms[k]).map(k => { const i = make("i"); i.style.cssText = `flex:${ms[k]};background:${COLORS[k][0]}`; return i; }));
  $("legend").replaceChildren(...Object.keys(COLORS).filter(k => k !== "pause" || ms.pause).map(k => { const i = make("i"); i.style.background = COLORS[k][0]; return make("span", { className: "num" }, i, `${COLORS[k][1]} ${ms[k]} ms`); }));
}

// ---- sound out ----
function sound() {
  if (!ctx) { ctx = new (window.AudioContext || window.webkitAudioContext)(); out = ctx.createGain(); meterOut = ctx.createAnalyser(); meterOut.fftSize = 512; out.connect(meterOut).connect(ctx.destination); }
  if (ctx.state !== "running") ctx.resume();
  return ctx;
}
function play(buf) {
  const c = sound(), a = new Int16Array(buf), b = c.createBuffer(1, a.length, S.rate), f = b.getChannelData(0); for (let i = 0; i < a.length; i++) f[i] = a[i] / 32768;
  const s = c.createBufferSource(); s.buffer = b; s.connect(out);
  S.playEnd = Math.max(S.playEnd, c.currentTime + .02); s.start(S.playEnd); S.playEnd += b.duration; S.played += a.length;
  playing.add(s); s.onended = () => playing.delete(s);
}
function hush() { for (const s of playing) { s.onended = null; try { s.stop(); } catch { } } playing.clear(); S.playEnd = 0; }

// ---- sound in ----
async function openMic() {
  if (!navigator.mediaDevices?.getUserMedia) throw Error(isSecureContext ? "This browser has no microphone access." : "Browsers only give a microphone to encrypted pages. Open the https address Spark Voice printed, or use localhost.");
  const c = sound();
  let stream; try { stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } }); }
  catch (e) { throw Error(e.name === "NotAllowedError" ? "The browser refused the microphone. Allow it for this page and tap again." : e.name === "NotFoundError" ? "No microphone found on this device." : "The microphone didn't start: " + e.message); }
  if (!c.micReady) { await c.audioWorklet.addModule("mic.js"); c.micReady = true; }
  const src = c.createMediaStreamSource(stream), node = new AudioWorkletNode(c, "mic", { numberOfOutputs: 0 });
  meterIn = c.createAnalyser(); meterIn.fftSize = 512; src.connect(meterIn); src.connect(node);
  node.port.onmessage = e => { if (S.open && !phrase) { S.sent += e.data.byteLength; say(e.data); } };
  stream.getAudioTracks()[0].onended = () => { if (S.open) { micOff(); toast("The microphone went away."); } };
  mic = { stream, src, node };
}
function micOff() { S.open = false; say({ type: "stop" }); if (mic) { mic.stream.getTracks().forEach(t => t.stop()); mic.src.disconnect(); mic.node.port.close(); mic = null; } meterIn = null; words(); }
$("bubble").onclick = async () => {
  sound();
  if (S.state === "speaking" || S.state === "thinking") return say({ type: "interrupt" });
  if (S.open) return micOff();
  try { await openMic(); S.open = true; say({ type: "listen" }); } catch (e) { toast(e.message); }
};

// ---- the demo's phrases: beeps that take the microphone's place, at the speed of speech ----
async function sample(text) {
  if (phrase) return; const c = sound(), id = phrase = { text }; words();
  const chip = [...$("chips").children].find(b => b.textContent === text); chip.setAttribute("aria-pressed", "true");
  try {
    const raw = await (await fetch("api/phrase?text=" + encodeURIComponent(text))).arrayBuffer(), pcm = raw.slice(44), a = new Int16Array(pcm), b = c.createBuffer(1, a.length, 16000), f = b.getChannelData(0);
    for (let i = 0; i < a.length; i++) f[i] = a[i] / 32768 * .22;
    if (!S.open && S.state === "idle") say({ type: "listen" }); else if (!S.open) say({ type: "listen", keep: true });
    const s = c.createBufferSource(); s.buffer = b; id.meter = c.createAnalyser(); id.meter.fftSize = 512; s.connect(id.meter).connect(c.destination); s.start();
    const quiet = new ArrayBuffer(1280), t0 = performance.now(); let sent = 0; const end = pcm.byteLength + (S.about.pause_ms + 200) * 32;
    while (sent < end && !(sent >= pcm.byteLength && S.state !== "listening")) {      // the answer is on its way: make room for the next phrase
      const due = (performance.now() - t0) * 32;
      while (sent < end && sent <= due) { say(sent + 1280 <= pcm.byteLength ? pcm.slice(sent, sent + 1280) : quiet); sent += 1280; }
      await new Promise(r => setTimeout(r, 20));
    }
  } catch (e) { toast(e.message); }
  chip.removeAttribute("aria-pressed"); phrase = null; if (!S.open) say({ type: "stop" }); words();
}
$("type").onsubmit = e => { e.preventDefault(); sound(); const t = $("text").value.trim(); if (t) { say({ type: "text", text: t }); $("text").value = ""; } };

const buf = new Float32Array(512), loud = m => { m.getFloatTimeDomainData(buf); let s = 0; for (const x of buf) s += x * x; return Math.sqrt(s / 512); };
setInterval(() => { Bubble.level = S.state === "speaking" && meterOut ? loud(meterOut) * 5 : phrase?.meter ? loud(phrase.meter) * 9 : meterIn && S.open ? loud(meterIn) * 6 : 0; }, 33);
connect();
