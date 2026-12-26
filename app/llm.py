"""The only file that talks to the language models. Gemini is the main provider; Groq is the
backup, used only when Gemini has a provider problem (quota, 5xx, timeout, connection) and
GROQ_API_KEY is set. One fallback per model call, never a loop. The rest of Genie only sees
plain dicts, the same from either provider.

Our message format:
  {"role": "user", "text": "..."}
  {"role": "model", "text": "...", "tool_calls": [{"name": ..., "args": {...}}], "raw": <Gemini data>,
   "usage": {"input_tokens": ..., "output_tokens": ...}, "provider": "gemini" or "groq"}
  {"role": "tool", "name": "...", "result": {...}}
"""
import asyncio
import json
import logging
import os

import httpx2
from google import genai
from google.genai import errors, types

MODEL = os.getenv("GENIE_MODEL", "gemini-3.5-flash-lite")
TIMEOUT_MS = 30_000
RETRIES = 2  # extra tries after a 503 "busy"
NETWORK_RETRIES = 1  # extra tries after a connection error or timeout
# google-genai sends its requests with httpx2, so these are the errors a network problem raises.
NETWORK_ERRORS = (httpx2.ConnectError, httpx2.TimeoutException)
RETRY_DELAY = 2  # seconds between tries
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"  # Groq's OpenAI-compatible API
# A production Groq model with tool use (console.groq.com/docs/tool-use). It makes one tool call
# at a time (no parallel calls), which Genie's loop handles. llama-3.3-70b-versatile is also listed
# there, but the key we tested had no access to it ("model_not_found").
GROQ_DEFAULT_MODEL = "openai/gpt-oss-120b"
QUOTA = "Genie has used up its AI quota for now. Please try again in a minute."
BUSY = "Genie's AI service is busy right now. Please try again in a moment."
NO_ANSWER = "Genie could not get an answer from its AI service."
OFFLINE = "Genie could not reach its AI service. Check the connection and try again."
log = logging.getLogger("genie")
_client = None


class LLMError(Exception):
    """The model could not answer. The message is safe to show the user."""


class ProviderDown(Exception):
    """Gemini could not answer for a reason the backup might not share. The message is the
    friendly error to show if the backup cannot answer either."""


class BackupFailed(Exception):
    """Groq answered with an error status. Only the status is kept: never the request (key)."""


def _get_client():
    global _client
    if _client is None:  # created on first use, so tests without a key still import this file
        _client = genai.Client(http_options=types.HttpOptions(timeout=TIMEOUT_MS))
    return _client


def _to_gemini(messages: list[dict]) -> list[types.Content]:
    contents = []
    plain = False  # True after a tool call Gemini did not make (Groq's): its results go as text
    for m in messages:
        if m["role"] == "user":
            contents.append(types.Content(role="user", parts=[types.Part(text=m["text"])]))
        elif m["role"] == "model" and m.get("raw") is not None:
            contents.append(m["raw"])  # send Gemini's own reply back unchanged (keeps its signatures)
            plain = False
        elif m["role"] == "model":
            # Written by our code, or by Groq. Gemini's docs say nothing about function calls it
            # did not make (they have no thought signature), so Groq's calls are told as text.
            calls = [f"[called {c['name']} with {json.dumps(c['args'])}]" for c in m.get("tool_calls") or []]
            text = "\n".join(([m["text"]] if m["text"] else []) + calls)
            contents.append(types.Content(role="model", parts=[types.Part(text=text)]))
            plain = bool(calls)
        elif plain:
            text = f"[result of {m['name']}: {json.dumps(m['result'], default=str)}]"
            contents.append(types.Content(role="user", parts=[types.Part(text=text)]))
        else:
            part = types.Part.from_function_response(name=m["name"], response=m["result"])
            contents.append(types.Content(role="user", parts=[part]))
    return contents


def _declarations(tools) -> list[types.Tool]:
    """MCP tools already carry a JSON schema for their arguments; Gemini accepts it as is."""
    return [types.Tool(function_declarations=[
        types.FunctionDeclaration(name=t.name, description=t.description or "",
                                  parameters_json_schema=t.input_schema)
        for t in tools])]


async def ask(system: str, messages: list[dict], tools) -> dict:
    """One model call. Returns a model message in our format, or raises LLMError.
    Gemini first; after a provider problem, one try with Groq if GROQ_API_KEY is set."""
    try:
        return await _ask_gemini(system, messages, tools)
    except ProviderDown as e:
        if not os.getenv("GROQ_API_KEY"):
            raise LLMError(str(e)) from None  # no backup: exactly as before
        try:
            return await _ask_groq(system, messages, tools)
        except (BackupFailed, httpx2.HTTPError, OSError, ValueError, KeyError, IndexError) as backup:
            log.warning("Groq backup failed too: %s", backup if isinstance(backup, BackupFailed)
                        else type(backup).__name__)  # never the request: it has the key
            raise LLMError(str(e)) from None  # the same friendly error as without a backup


async def _ask_gemini(system: str, messages: list[dict], tools) -> dict:
    """Raises ProviderDown for problems the backup might not have, LLMError for the rest
    (a bad request would fail on both providers)."""
    if os.getenv("GEMINI_FORCE_FAIL") == "1":  # testing aid: act as if Gemini were down
        log.warning("GEMINI_FORCE_FAIL=1: treating Gemini as down")
        raise ProviderDown(BUSY)
    config = types.GenerateContentConfig(
        system_instruction=system, tools=_declarations(tools),
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True))
    try:
        response = await _generate(_to_gemini(messages), config)
    except errors.APIError as e:
        log.warning("Gemini error %s %s", e.code, e.status)  # never log the request: it has the key
        if e.code == 429:
            raise ProviderDown(QUOTA) from None
        if 500 <= e.code <= 599:
            raise ProviderDown(BUSY if e.code in (500, 502, 503, 504) else NO_ANSWER) from None
        raise LLMError(NO_ANSWER) from None
    except (httpx2.HTTPError, OSError) as e:
        log.warning("Gemini network error %s", type(e).__name__)
        raise ProviderDown(OFFLINE) from None

    calls = [{"name": c.name, "args": dict(c.args or {})} for c in (response.function_calls or [])]
    content = response.candidates[0].content if response.candidates else None
    parts = (content.parts or []) if content else []  # Gemini can send a reply with no parts
    text = "".join(p.text for p in parts if p.text and not p.thought)
    return {"role": "model", "text": text, "tool_calls": calls, "raw": content if parts else None,
            "usage": _usage(response.usage_metadata), "provider": "gemini"}


def _usage(meta) -> dict:
    """Tokens this call used. Gemini bills its thinking tokens as output, so they count there."""
    if meta is None:
        return {"input_tokens": 0, "output_tokens": 0}
    return {"input_tokens": meta.prompt_token_count or 0,
            "output_tokens": (meta.candidates_token_count or 0) + (meta.thoughts_token_count or 0)}


async def _generate(contents, config):
    """Call Gemini, trying again after a short wait if it is busy (503, up to 2 more tries)
    or could not be reached (connection error or timeout, 1 more try)."""
    busy_tries = network_tries = 0
    while True:
        try:
            return await _get_client().aio.models.generate_content(
                model=MODEL, contents=contents, config=config)
        except errors.APIError as e:
            if e.code != 503 or busy_tries == RETRIES:
                raise
            busy_tries += 1
            log.warning("Gemini busy (503), trying again in %s s", RETRY_DELAY)
        except NETWORK_ERRORS as e:
            if network_tries == NETWORK_RETRIES:
                raise
            network_tries += 1
            log.warning("Gemini network error %s, trying again in %s s", type(e).__name__, RETRY_DELAY)
        await asyncio.sleep(RETRY_DELAY)


# ---------- the backup: Groq, through its OpenAI-compatible chat API ----------

async def _ask_groq(system: str, messages: list[dict], tools) -> dict:
    payload = {"model": os.getenv("GROQ_MODEL") or GROQ_DEFAULT_MODEL,
               "messages": [{"role": "system", "content": system}] + to_openai(messages),
               "tools": openai_tools(tools)}
    return from_openai(await _groq_request(payload))


async def _groq_request(payload: dict) -> dict:
    """One POST, no retries. Raises BackupFailed with the status if Groq refuses."""
    headers = {"Authorization": f"Bearer {os.environ['GROQ_API_KEY']}"}
    async with httpx2.AsyncClient(timeout=TIMEOUT_MS / 1000) as http:
        response = await http.post(GROQ_URL, json=payload, headers=headers)
    if response.status_code != 200:
        raise BackupFailed(f"HTTP {response.status_code}")
    return response.json()


# ---------- the adapter: our message format <-> the OpenAI format ----------
# The only place that knows the differences: OpenAI tool calls need ids (Gemini's have none, so
# we make them up in order) and send their arguments as a JSON string, not an object.

def openai_tools(tools) -> list[dict]:
    return [{"type": "function", "function": {"name": t.name, "description": t.description or "",
                                              "parameters": t.input_schema}} for t in tools]


def to_openai(messages: list[dict]) -> list[dict]:
    """Our history in the OpenAI format. Each tool result answers the next unanswered call
    of the model message before it, in order: that is how Genie appends them."""
    out, waiting = [], []  # waiting: ids of calls whose results have not come yet
    for n, m in enumerate(messages):
        if m["role"] == "user":
            out.append({"role": "user", "content": m["text"]})
        elif m["role"] == "model":
            calls = m.get("tool_calls") or []
            ids = [c.get("id") or f"call_{n}_{k}" for k, c in enumerate(calls)]
            entry = {"role": "assistant", "content": m["text"] or ""}
            if calls:
                entry["tool_calls"] = [{"id": i, "type": "function",
                                        "function": {"name": c["name"], "arguments": json.dumps(c["args"])}}
                                       for i, c in zip(ids, calls)]
            out.append(entry)
            waiting = ids
        else:
            call_id = waiting.pop(0) if waiting else f"call_{n}"
            out.append({"role": "tool", "tool_call_id": call_id,
                        "content": json.dumps(m["result"], default=str)})
    return out


def from_openai(data: dict) -> dict:
    """An OpenAI-format reply as a model message in our format. Bad argument JSON raises
    ValueError, which ask() treats as the backup failing."""
    message = data["choices"][0]["message"]
    calls = []
    for call in message.get("tool_calls") or []:
        args = call["function"].get("arguments") or "{}"
        if isinstance(args, str):
            args = json.loads(args)
        if not isinstance(args, dict):
            raise ValueError("tool arguments are not an object")
        calls.append({"id": call.get("id"), "name": call["function"]["name"], "args": args})
    usage = data.get("usage") or {}
    return {"role": "model", "text": message.get("content") or "", "tool_calls": calls, "raw": None,
            "usage": {"input_tokens": usage.get("prompt_tokens") or 0,
                      "output_tokens": usage.get("completion_tokens") or 0},
            "provider": "groq"}
