// Runs app/static/voice.js in node with a fake page and fake speech objects, and prints what
// happened in each scenario as JSON. Used by tests/test_voice.py.
const path = require("path");
const { setupVoice, SEND_AFTER_MS } = require(path.join(__dirname, "..", "app", "static", "voice.js"));

function element() {
  const handlers = {};
  return {
    hidden: false, textContent: "", value: "", checked: false, disabled: false, submitted: 0,
    classes: new Set(), attrs: {},
    classList: { add(c) { this.owner.classes.add(c); }, remove(c) { this.owner.classes.delete(c); } },
    setAttribute(k, v) { this.attrs[k] = v; },
    addEventListener(type, f) { (handlers[type] = handlers[type] || []).push(f); },
    fire(type, event) { (handlers[type] || []).forEach((f) => f(event || {})); },
    requestSubmit() { this.submitted += 1; this.fire("submit"); },
  };
}

function page() {
  const ids = ["voice-mic", "voice-lang", "voice-read", "chat-input", "chat-form", "voice-status", "voice-note",
               "voice-lang-label", "voice-read-label", "voice-settings"];
  const els = {};
  for (const id of ids) { els[id] = element(); els[id].classList.owner = els[id]; }
  els["voice-lang"].value = "en-IN";
  return { els, doc: { getElementById: (id) => els[id] } };
}

function browser({ listen = true, speak = true, startThrows = false } = {}) {
  const timers = [];
  const spoken = [];
  const made = [];
  const win = {
    localStorage: { data: {}, getItem(k) { return this.data[k] || null; }, setItem(k, v) { this.data[k] = v; } },
    setTimeout(f) { timers.push(f); return timers.length; },
    clearTimeout(id) { timers[id - 1] = null; },
  };
  if (listen) {
    win.webkitSpeechRecognition = function () {
      this.start = () => { if (startThrows) throw new Error("busy"); this.started = true; };
      this.stop = () => this.onend();
      made.push(this);
    };
  }
  if (speak) {
    win.speechSynthesis = { cancel() {}, speak(u) { spoken.push({ text: u.text, lang: u.lang }); } };
    win.SpeechSynthesisUtterance = function (text) { this.text = text; };
  }
  const runTimers = () => { for (const f of timers.splice(0)) if (f) f(); };
  return { win, timers, spoken, made, runTimers };
}

function view(els) {
  return {
    mic_hidden: els["voice-mic"].hidden, lang_hidden: els["voice-lang-label"].hidden,
    read_hidden: els["voice-read-label"].hidden, note_hidden: els["voice-note"].hidden,
    settings_hidden: els["voice-settings"].hidden, settings_open: Boolean(els["voice-settings"].open),
    note: els["voice-note"].textContent, status: els["voice-status"].textContent,
    input: els["chat-input"].value, submitted: els["chat-form"].submitted,
  };
}

function heard(recognition, text) {
  recognition.onresult({ results: [[{ transcript: text }]] });
  recognition.onend();
}

const out = {};

for (const [name, options] of Object.entries({
  unsupported: { listen: false, speak: false }, speak_only: { listen: false, speak: true },
  listen_only: { listen: true, speak: false }, both: {} })) {
  const { els, doc } = page();
  const b = browser(options);
  const voice = setupVoice(b.win, doc);
  els["voice-read"].checked = true;
  voice.speak("Hello");  // must not fail without speechSynthesis
  out[name] = { ...view(els), spoken: b.spoken.length };
}

{  // speak: then the pause, then the same submit as pressing Send
  const { els, doc } = page();
  const b = browser();
  setupVoice(b.win, doc);
  els["voice-lang"].value = "hi-IN";
  els["voice-mic"].fire("click");
  const r = b.made[0];
  out.listening = { started: r.started, lang: r.lang, pressed: els["voice-mic"].attrs["aria-pressed"],
                    status: els["voice-status"].textContent, red: els["voice-mic"].classes.has("listening") };
  heard(r, "haan");
  out.heard_before_pause = view(els);
  b.runTimers();
  out.heard_after_pause = view(els);
}

{  // the user edits the transcript during the pause: nothing is sent
  const { els, doc } = page();
  const b = browser();
  setupVoice(b.win, doc);
  els["voice-mic"].fire("click");
  heard(b.made[0], "yes");
  els["chat-input"].value = "yes but two";
  els["chat-input"].fire("input");
  b.runTimers();
  out.edited = view(els);
}

for (const error of ["not-allowed", "no-speech", "aborted"]) {
  const { els, doc } = page();
  const b = browser();
  setupVoice(b.win, doc);
  els["voice-mic"].fire("click");
  const r = b.made[0];
  r.onerror({ error });
  r.onend();
  b.runTimers();
  out[`error_${error}`] = { ...view(els), listening: els["voice-mic"].classes.has("listening") };
}

{  // Genie is still answering: the mic does not start
  const { els, doc } = page();
  const b = browser();
  setupVoice(b.win, doc);
  els["chat-input"].disabled = true;
  els["voice-mic"].fire("click");
  out.busy = { ...view(els), made: b.made.length };
}

{  // the browser refuses to start
  const { els, doc } = page();
  const b = browser({ startThrows: true });
  setupVoice(b.win, doc);
  els["voice-mic"].fire("click");
  out.start_fails = { ...view(els), listening: els["voice-mic"].classes.has("listening") };
}

{  // read aloud: off by default, then on
  const { els, doc } = page();
  const b = browser();
  const voice = setupVoice(b.win, doc);
  voice.speak("not read");
  els["voice-read"].checked = true;
  els["voice-read"].fire("change");
  voice.speak("Here is your order preview.");
  out.read_aloud = { spoken: b.spoken, saved: b.win.localStorage.data.voiceRead };
}

for (const [name, saved] of Object.entries({  // the saved language choice
  old_key_hi: { voiceLang: "hi-IN" }, new_key_hi: { voiceLanguage: "hi-IN" }, nothing_saved: {} })) {
  const { els, doc } = page();
  const b = browser();
  Object.assign(b.win.localStorage.data, saved);
  setupVoice(b.win, doc);
  els["voice-mic"].fire("click");
  out[`saved_${name}`] = b.made[0].lang;
}

{  // a new choice is saved under the new key
  const { els, doc } = page();
  const b = browser();
  setupVoice(b.win, doc);
  els["voice-lang"].value = "hi-IN";
  els["voice-lang"].fire("change");
  out.saved_choice = b.win.localStorage.data;
}

out.send_after_ms = SEND_AFTER_MS;
console.log(JSON.stringify(out));
