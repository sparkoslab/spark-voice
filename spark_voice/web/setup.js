"use strict";
// The Setup card: three parts, each with Find, Try it and Use this. Nothing is stored until you press Use this.
const PARTS = {
  ears: { title: "1. Ears", about: "Turns your voice into words.", kinds: {
    demo: ["Demo", [], "Knows the sample phrases only."],
    faster_whisper: ["In this app", ["model", "language"], "Whisper runs inside Spark Voice. Good first models: base.en (small and quick), small.en (better)."],
    whisper_http: ["Whisper server", ["url", "model", "language", "key"], "Speaches, LocalAI, vLLM or anything else with /v1/audio/transcriptions."],
    whisper_cpp: ["whisper.cpp", ["url", "language"], "The server that comes with whisper.cpp."] } },
  brain: { title: "2. Brain", about: "Thinks up the answer.", kinds: {
    demo: ["Demo", [], "Runs the made-up home."],
    openai_http: ["Local model", ["url", "model", "key", "instructions"], "Ollama, llama.cpp, vLLM, LM Studio or anything else with /v1/chat/completions."] } },
  voice: { title: "3. Voice", about: "Says it out loud.", kinds: {
    demo: ["Demo", [], "Hums, so you can see when it speaks."],
    speech_http: ["Kokoro or Qwen3-TTS", ["url", "model", "voice", "speed", "key"], "Kokoro-FastAPI, Qwen3-TTS on vLLM-Omni, or anything else with /v1/audio/speech."],
    piper_http: ["Piper", ["url", "voice", "speed"], "Piper's own small server."] } },
};
const USUAL = { faster_whisper: { model: "base.en", language: "en" }, whisper_http: { url: "http://127.0.0.1:8000", model: "Systran/faster-whisper-base.en", language: "en" }, whisper_cpp: { url: "http://127.0.0.1:8080", language: "en" },
  openai_http: { url: "http://127.0.0.1:11434" }, speech_http: { url: "http://127.0.0.1:8880", model: "kokoro", voice: "af_heart" }, piper_http: { url: "http://127.0.0.1:5000" } };
const LABEL = { url: "Address", model: "Model", language: "Language, like en (empty = any)", key: "Key, if it wants one", instructions: "How it should answer (optional)", voice: "Voice", speed: "Speed (1 = normal)" };
let conf, draft;

const box = $("box");
box.onclick = e => { if (e.target === box) box.close(); };
function dialog(title, ...body) {
  const x = make("button", { textContent: "Done", onclick: () => box.close() });
  box.replaceChildren(make("div", { className: "dhead" }, make("h2", { id: "boxh", textContent: title }), make("span", { className: "grow" }), x), make("div", { className: "dbody" }, ...body));
  if (!box.open) box.showModal();
}
const p = (text, cls = "dim") => make("p", { textContent: text, className: cls });

$("setup").onclick = openSetup;
async function openSetup() {
  try { conf = await api("setup"); } catch (e) { return toast(e.message); }
  draft = {}; for (const part in PARTS) { const { has_key, ...rest } = conf[part]; draft[part] = { ...rest }; }
  const found = make("div", { className: "found" }), look = make("button", { id: "find", textContent: "Look on this computer", onclick: () => find(found, look) });
  dialog("Setup", p("Each part can stay on Demo until you have something better. Start the program first, then press Look."), make("div", { className: "row" }, look), found, ...Object.keys(PARTS).map(card), cloud(), orbs(),
    p("Saved in " + conf.file + ", a file you can read and edit."));
}
async function find(where, button) {
  button.disabled = true; button.textContent = "Looking"; where.replaceChildren();
  try {
    const { found } = await api("setup/find", { all: true });
    where.replaceChildren(...found.map(({ part, name, ...s }) => make("button", { textContent: `${PARTS[part].title.slice(3)}: ${name}${s.model ? ", " + s.model : ""}`, onclick: () => { draft[part] = { ...USUAL[s.engine], ...s }; redraw(part); $("part-" + part).scrollIntoView({ behavior: "smooth", block: "center" }); } })));
    if (!found.length) where.append(p("Nothing answered at the usual places on this computer. You can still type an address below."));
  } catch (e) { where.append(p(e.message)); }
  button.disabled = false; button.textContent = "Look on this computer";
}
function redraw(part) { $("part-" + part).replaceWith(card(part)); }
function card(part) {
  const P = PARTS[part], d = draft[part], [, fields, about] = P.kinds[d.engine], line = make("p", { className: "say", role: "status" }), used = JSON.stringify(strip(d)) === JSON.stringify(strip(conf[part]));
  const kinds = make("div", { className: "seg kinds" }, ...Object.entries(P.kinds).map(([k, [name]]) => { const b = make("button", { type: "button", textContent: name, onclick: () => { draft[part] = k === conf[part].engine ? { ...conf[part], has_key: undefined } : { engine: k, ...USUAL[k] }; redraw(part); } }); b.setAttribute("aria-pressed", k === d.engine); return b; }));
  const list = make("datalist", { id: "list-" + part }), pick = part === "voice" ? "voice" : "model";
  const inputs = fields.map(f => { const i = make("input", { value: d[f] ?? "", name: f, type: f === "key" ? "password" : "text", autocomplete: "off", spellcheck: false, placeholder: f === "key" && conf[part].has_key ? "Stored" : "", oninput: () => { const v = i.value.trim(); d[f] = f === "speed" && v ? Number(v) : v; if (f !== "key") use.disabled = false; } });
    if (f === pick && fields.includes("url")) { i.setAttribute("list", list.id); i.onfocus = () => offer(part, list); } return make("label", { textContent: LABEL[f] }, i); });
  const busy = async (b, fn) => { b.disabled = true; line.className = "say"; line.textContent = "One moment"; try { await fn(); } catch (e) { line.className = "say bad"; line.textContent = e.message; } b.disabled = false; };
  const test = make("button", { type: "button", textContent: "Try it", onclick: () => busy(test, async () => { sound(); const o = await api("setup/test", { part, settings: strip(d) }); line.className = "say " + (o.error ? "bad" : "good"); line.textContent = o.error || o.say; if (o.wav) { const b = await ctx.decodeAudioData(Uint8Array.from(atob(o.wav), c => c.charCodeAt(0)).buffer), s = ctx.createBufferSource(); s.buffer = b; s.connect(out); s.start(); } }) });
  const use = make("button", { type: "button", className: "primary", textContent: used ? "In use" : "Use this", disabled: used, onclick: () => busy(use, async () => { conf = await api("setup/save", { part, settings: strip(d) }); const { has_key, ...rest } = conf[part]; draft[part] = { ...rest }; redraw(part); $("part-" + part).querySelector(".say").className = "say good"; $("part-" + part).querySelector(".say").textContent = "Saved. In use now."; }) });
  use.oninput = null; const watch = () => { use.textContent = "Use this"; }; inputs.forEach(l => l.addEventListener("input", watch));
  const more = d.engine === "faster_whisper" ? make("p", { className: "dim" }, ...(conf.faster_whisper ? ["The model has to be on this computer. Fetch it once with ", make("code", { textContent: "python3 -m spark_voice --get-whisper " + (d.model || "base.en") })] : ["Needs one free package: ", make("code", { textContent: "python3 -m pip install faster-whisper" }), " Then start Spark Voice again."])) : "";
  return make("section", { className: "part", id: "part-" + part }, make("div", { className: "row" }, make("h3", { textContent: P.title }), make("span", { className: "dim grow", textContent: P.about })), kinds, p(about), more, make("div", { className: "fields" }, ...inputs), list, make("div", { className: "row" }, test, use), line);
}
const strip = d => Object.fromEntries(Object.entries(d).filter(([k, v]) => k !== "has_key" && v !== "" && v != null).sort());
async function offer(part, list) { try { const { names } = await api("setup/options", { part, settings: strip(draft[part]) }); list.replaceChildren(...names.map(n => make("option", { value: n }))); } catch { } }
function cloud() {
  const on = conf.cloud_brain, t = make("button", { type: "button", id: "cloud", className: "toggle", role: "switch" }), sure = make("input", { type: "checkbox", id: "sure" });
  t.setAttribute("aria-checked", on); t.setAttribute("aria-label", "Allow a cloud brain");
  t.onclick = async () => { if (!on && !sure.checked) return toast("Tick the box first. It says where your words would go."); try { conf = await api("setup/save", { cloud_brain: !on, understood: sure.checked }); toast(on ? "Off. Only local brains work now." : "On. Now give the brain above a cloud address, a model and your key."); draft.brain = { ...conf.brain }; delete draft.brain.has_key; $("cloudcard").replaceWith(cloud()); redraw("brain"); } catch (e) { toast(e.message); } };
  return make("section", { className: "part" + (on ? " warn" : ""), id: "cloudcard" }, make("div", { className: "row" }, make("div", { className: "grow" }, make("h3", { textContent: "Cloud brain" }), p(on ? "On. With a cloud address above, your words leave home." : "Off. This is the private way.")), t),
    p("With a cloud brain and your own key, every sentence you say and the conversation so far go to that company as text, and it may charge you. The sound of your voice never leaves your home, with or without this."),
    on ? "" : make("label", { className: "sure" }, sure, "I understand that my words would leave my home."));
}
function orbs() {
  const list = conf.orbs.map(o => p(`${o.id} (${o.room}): ` + (o.mic ? "microphone connected" : "microphone not connected") + ", " + (o.player ? "speaker connected" : "speaker not connected")));
  return make("section", { className: "part", id: "orbcard" }, make("h3", { textContent: "Spark Orb" }), ...(list.length ? list : [make("p", { className: "dim" }, "Voice for a Spark Orb V1 is set up in the file, with the keys from the orb. The guide is docs/ORB.md in ", make("code", { textContent: "sparkoslab/spark-voice" }), ".")]));
}
$("where").onclick = () => {
  const a = S.about, c = a.cloud;
  dialog(c ? "Your words leave home" : "Local only", p(c ? "The brain is on the internet. Every sentence goes there as text. The sound of your voice does not." : "Your voice, your words and the answers stay on this computer and your own network. Spark Voice refuses internet addresses.", ""),
    make("div", { className: "part" }, p("Ears: " + a.ears), p("Brain: " + a.brain + (c ? " (cloud)" : "")), p("Voice: " + a.voice)), p("Nothing is recorded. The conversation is kept in memory until you close the page."),
    make("div", { className: "row" }, make("button", { textContent: "Forget this conversation", onclick: () => { say({ type: "forget" }); $("talk").replaceChildren(p("Forgotten.")); box.close(); } })));
};
