// Voice ordering, in the browser only (Web Speech API). The microphone writes what it heard into
// the chat box and, after a short pause, submits the same form as typing: a spoken "yes" is a
// typed "yes", so it only works while a valid preview is waiting, and the Confirm button stays.
// "Read replies aloud" speaks only Genie's reply text, never the safety checklist rows.

const SEND_AFTER_MS = 1500;  // the pause before a transcript is sent; editing it cancels the send

const MIC_ERRORS = {
  "not-allowed": "Microphone permission was denied. Allow it in the site settings, or type instead.",
  "service-not-allowed": "Microphone permission was denied. Allow it in the site settings, or type instead.",
  "no-speech": "I didn't hear anything. Press the microphone and try again.",
  "audio-capture": "No microphone was found. You can type instead.",
  "network": "Voice input needs a network connection. You can type instead.",
};

function voiceSupport(win) {
  return {
    listen: Boolean(win.SpeechRecognition || win.webkitSpeechRecognition),
    speak: Boolean(win.speechSynthesis && win.SpeechSynthesisUtterance),
  };
}

// The only message on first load: voice input does not work here (e.g. Firefox), so the mic is hidden.
// Without read-aloud support the checkbox is simply hidden; other messages wait for a mic press.
function voiceNote(support) {
  if (support.listen) return "";
  if (support.speak) return "Voice input is not supported in this browser. Try Chrome or Edge.";
  return "Voice is not supported in this browser. Try Chrome or Edge, or type instead.";
}

// The page's Language picker sets the voice: Hindi listens and speaks hi-IN; English and Hinglish
// use en-IN, which hears Hinglish in Roman letters best.
function voiceLanguage(picked) {
  return picked === "hindi" ? "hi-IN" : "en-IN";
}

function setupVoice(win, doc) {
  const el = (id) => doc.getElementById(id);
  const mic = el("voice-mic"), picker = el("language-pick"), read = el("voice-read");
  const input = el("chat-input"), form = el("chat-form"), status = el("voice-status"), note = el("voice-note");
  const support = voiceSupport(win);
  const store = win.localStorage;

  note.textContent = voiceNote(support);
  note.hidden = !note.textContent;
  mic.hidden = !support.listen;
  el("voice-lang-note").hidden = !support.listen;
  el("voice-read-label").hidden = !support.speak;
  el("voice-settings").hidden = !support.listen && !support.speak;  // closed until the user opens it
  read.checked = Boolean(store && store.getItem("voiceRead") === "on");
  read.addEventListener("change", () => {
    if (store) store.setItem("voiceRead", read.checked ? "on" : "off");
    if (!read.checked && support.speak) win.speechSynthesis.cancel();
  });

  let recognition = null;  // set while listening
  let sendTimer = null;
  let heard = "";

  function say(text) { status.textContent = text; }

  function cancelSend() {
    if (sendTimer) win.clearTimeout(sendTimer);
    sendTimer = null;
  }

  function stopped() {
    recognition = null;
    mic.classList.remove("listening");
    mic.setAttribute("aria-pressed", "false");
  }

  function listen() {
    if (recognition) { recognition.stop(); return; }  // a second press stops listening
    if (input.disabled) { say("Wait for Genie's answer, then speak."); return; }
    cancelSend();
    if (support.speak) win.speechSynthesis.cancel();  // do not listen to our own voice
    const Recognition = win.SpeechRecognition || win.webkitSpeechRecognition;
    recognition = new Recognition();
    recognition.lang = voiceLanguage(picker.value);
    recognition.interimResults = true;
    recognition.continuous = false;
    heard = "";
    recognition.onresult = (event) => {
      heard = Array.from(event.results).map((result) => result[0].transcript).join(" ").trim();
      input.value = heard;  // always visible, and editable
    };
    recognition.onerror = (event) => say(MIC_ERRORS[event.error] || "");
    recognition.onend = () => {
      stopped();
      if (!heard) return;  // nothing heard: the error (if any) is already shown
      say("Sending in a moment. Edit the text to stop it.");
      sendTimer = win.setTimeout(() => {
        sendTimer = null;
        if (input.value.trim() === heard && !input.disabled) {
          say("");
          form.requestSubmit();  // exactly what pressing Send does
        }
      }, SEND_AFTER_MS);
    };
    try {
      recognition.start();
      mic.classList.add("listening");
      mic.setAttribute("aria-pressed", "true");
      say("Listening…");
    } catch (error) {
      stopped();
      say("The microphone could not start. You can type instead.");
    }
  }

  mic.addEventListener("click", listen);
  input.addEventListener("input", () => {  // the user edits the transcript: it waits for Send
    if (sendTimer) { cancelSend(); say("Not sent yet: press Send when ready."); }
  });
  form.addEventListener("submit", () => { cancelSend(); say(""); });

  return {
    support,
    speak(text) {
      if (!support.speak || !read.checked || !text) return;
      win.speechSynthesis.cancel();
      const utterance = new win.SpeechSynthesisUtterance(text);
      utterance.lang = voiceLanguage(picker.value);
      win.speechSynthesis.speak(utterance);
    },
  };
}

if (typeof module !== "undefined") {
  module.exports = { voiceSupport, voiceNote, voiceLanguage, setupVoice, SEND_AFTER_MS };  // for the tests (node)
} else {
  window.voice = setupVoice(window, document);
}
