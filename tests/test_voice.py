"""Voice ordering in the browser (Web Speech API). The page logic in app/static/voice.js runs in
node with a fake page, so the unsupported-browser path and the microphone errors are tested."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parent.parent / "app" / "static"
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
JS = (STATIC / "app.js").read_text(encoding="utf-8")
VOICE = (STATIC / "voice.js").read_text(encoding="utf-8")
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")


@pytest.fixture(scope="module")
def run():
    result = subprocess.run(["node", str(Path(__file__).parent / "voice_check.js")],
                            capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@needs_node
def test_the_voice_script_parses():
    result = subprocess.run(["node", "--check", str(STATIC / "voice.js")], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_the_page_has_the_controls_hidden_until_the_script_checks_support():
    form = HTML[HTML.index('<form id="chat-form"'):HTML.index("</form>", HTML.index('<form id="chat-form"'))]
    assert form.index('id="voice-mic"') < form.index('type="submit"')  # next to Send
    for id_ in ("voice-mic", "voice-settings", "voice-lang-label", "voice-read-label", "voice-note"):
        tag = HTML[HTML.index(f'id="{id_}"'):]
        assert tag[:tag.index(">")].rstrip().endswith("hidden"), id_
    # English and Hinglish are heard best with en-IN, the default; hi-IN is for Hindi in Devanagari.
    assert '<option value="en-IN" selected>English / Hinglish (en-IN)</option>' in HTML
    assert '<option value="hi-IN">Hindi (hi-IN)</option>' in HTML
    assert HTML.index('value="en-IN"') < HTML.index('value="hi-IN"')
    assert HTML.index("/static/app.js") < HTML.index("/static/voice.js")


def test_text_only_and_no_way_to_confirm_from_voice():
    assert "innerHTML" not in VOICE and "insertAdjacentHTML" not in VOICE
    assert "confirm-order" not in VOICE and "/api/genie/confirm" not in VOICE  # never presses Confirm
    assert "form.requestSubmit()" in VOICE  # a transcript is sent exactly like pressing Send


def test_only_the_reply_text_is_read_aloud():
    assert "window.voice.speak(answer.reply)" in JS
    assert JS.count("window.voice.speak(") == 1


def test_the_input_row_is_text_box_mic_send_and_settings_are_a_closed_toggle_below():
    form = HTML[HTML.index('<form id="chat-form"'):HTML.index("</form>", HTML.index('<form id="chat-form"'))]
    assert form.index('id="chat-input"') < form.index('id="voice-mic"') < form.index('type="submit"')
    assert "voice-lang" not in form and "voice-read" not in form  # not in the input row
    settings = HTML[HTML.index('<details id="voice-settings"'):HTML.index("</details>")]
    assert "<summary>Voice settings</summary>" in settings and " open" not in settings.split(">")[0]
    assert 'id="voice-lang"' in settings and 'id="voice-read"' in settings
    assert HTML.index("</form>") < HTML.index('<details id="voice-settings"')


def test_nothing_is_written_on_first_load():
    status = HTML[HTML.index('id="voice-status"'):]
    assert status[status.index(">") + 1:].startswith("</p>")  # empty until the mic is pressed


@needs_node
def test_first_load_in_a_supported_browser_shows_no_message(run):
    view = run["both"]
    assert view["status"] == "" and view["note_hidden"] and view["note"] == ""
    assert not view["settings_hidden"] and not view["settings_open"]


@needs_node
def test_unsupported_browser_hides_everything_with_a_note(run):
    view = run["unsupported"]
    assert view["mic_hidden"] and view["lang_hidden"] and view["read_hidden"] and view["settings_hidden"]
    assert view["status"] == ""
    assert not view["note_hidden"] and view["note"].startswith("Voice is not supported in this browser")
    assert view["spoken"] == 0


@needs_node
def test_partly_supported_browsers_show_what_works(run):
    assert run["speak_only"]["mic_hidden"] and not run["speak_only"]["read_hidden"]
    assert run["speak_only"]["note"].startswith("Voice input is not supported")
    assert not run["speak_only"]["settings_hidden"]  # read aloud still works
    assert not run["listen_only"]["mic_hidden"] and run["listen_only"]["read_hidden"]
    assert run["listen_only"]["note_hidden"] and run["listen_only"]["note"] == ""  # nothing on first load
    assert run["both"]["note_hidden"] and not run["both"]["mic_hidden"] and not run["both"]["read_hidden"]


@needs_node
def test_the_transcript_shows_and_is_sent_after_a_pause(run):
    assert run["listening"] == {"started": True, "lang": "hi-IN", "pressed": "true", "status": "Listening…",
                                "red": True}
    before = run["heard_before_pause"]
    assert before["input"] == "haan" and before["submitted"] == 0  # visible, not sent yet
    assert run["heard_after_pause"]["submitted"] == 1
    assert 1000 <= run["send_after_ms"] <= 3000


@needs_node
def test_editing_the_transcript_stops_the_send(run):
    assert run["edited"]["submitted"] == 0 and run["edited"]["input"] == "yes but two"
    assert run["edited"]["status"] == "Not sent yet: press Send when ready."


@needs_node
def test_permission_denied_and_no_speech_are_messages_not_errors(run):
    assert run["error_not-allowed"]["status"].startswith("Microphone permission was denied")
    assert run["error_no-speech"]["status"].startswith("I didn't hear anything")
    for name in ("error_not-allowed", "error_no-speech", "error_aborted"):
        assert run[name]["submitted"] == 0 and not run[name]["listening"]


@needs_node
def test_busy_and_failed_start(run):
    assert run["busy"]["made"] == 0 and run["busy"]["status"] == "Wait for Genie's answer, then speak."
    assert run["start_fails"]["status"].startswith("The microphone could not start")
    assert not run["start_fails"]["listening"]


@needs_node
def test_read_aloud_is_off_until_chosen(run):
    assert run["read_aloud"]["spoken"] == [{"text": "Here is your order preview.", "lang": "en-IN"}]
    assert run["read_aloud"]["saved"] == "on"


@needs_node
def test_en_in_is_the_default_and_an_old_saved_hi_in_is_not_kept(run):
    assert run["saved_nothing_saved"] == "en-IN"
    assert run["saved_old_key_hi"] == "en-IN"  # from when hi-IN also meant Hinglish
    assert run["saved_new_key_hi"] == "hi-IN"  # a choice made with the new labels is kept
    assert run["saved_choice"] == {"voiceLanguage": "hi-IN"}


def test_the_mic_is_an_inline_svg_that_draws_without_css():
    button = HTML[HTML.index('id="voice-mic"'):HTML.index("</button>", HTML.index('id="voice-mic"'))]
    assert "🎤" not in button and "<img" not in button and "src=" not in button
    svg = button[button.index("<svg"):button.index(">", button.index("<svg"))]
    for attribute in ('width="22"', 'height="22"', 'fill="none"', 'stroke="currentColor"', 'aria-hidden="true"'):
        assert attribute in svg, attribute
    assert 'aria-label="Speak"' in button and 'title="' in button


def test_listening_turns_the_button_red_and_the_icon_white():
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    rule = css[css.index(".chat-form .mic.listening {"):]
    rule = rule[:rule.index("}")]
    assert "background: var(--tomato)" in rule and "color: var(--white)" in rule  # the icon is currentColor
