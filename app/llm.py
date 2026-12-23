"""The only file that talks to the language model (Gemini). To add or swap a provider,
change this file: the rest of Genie only sees plain dicts.

Our message format:
  {"role": "user", "text": "..."}
  {"role": "model", "text": "...", "tool_calls": [{"name": ..., "args": {...}}], "raw": <Gemini data>,
   "usage": {"input_tokens": ..., "output_tokens": ...}}
  {"role": "tool", "name": "...", "result": {...}}
"""
import asyncio
import logging
import os

import httpx2
from google import genai
from google.genai import errors, types

MODEL = os.getenv("GENIE_MODEL", "gemini-3.8-flash")
TIMEOUT_MS = 30_000
RETRIES = 2  # extra tries after a 503 "busy"
NETWORK_RETRIES = 1  # extra tries after a connection error or timeout
# google-genai sends its requests with httpx2, so these are the errors a network problem raises.
NETWORK_ERRORS = (httpx2.ConnectError, httpx2.TimeoutException)
RETRY_DELAY = 2  # seconds between tries
log = logging.getLogger("genie")
_client = None


class LLMError(Exception):
    """The model could not answer. The message is safe to show the user."""


def _get_client():
    global _client
    if _client is None:  # created on first use, so tests without a key still import this file
        _client = genai.Client(http_options=types.HttpOptions(timeout=TIMEOUT_MS))
    return _client


def _to_gemini(messages: list[dict]) -> list[types.Content]:
    contents = []
    for m in messages:
        if m["role"] == "user":
            contents.append(types.Content(role="user", parts=[types.Part(text=m["text"])]))
        elif m["role"] == "model" and m.get("raw") is not None:
            contents.append(m["raw"])  # send Gemini's own reply back unchanged (keeps its signatures)
        elif m["role"] == "model":
            contents.append(types.Content(role="model", parts=[types.Part(text=m["text"])]))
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
    """One model call. Returns a model message in our format, or raises LLMError."""
    config = types.GenerateContentConfig(
        system_instruction=system, tools=_declarations(tools),
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True))
    try:
        response = await _generate(_to_gemini(messages), config)
    except errors.APIError as e:
        log.warning("Gemini error %s %s", e.code, e.status)  # never log the request: it has the key
        if e.code == 429:
            raise LLMError("Genie has used up its AI quota for now. Please try again in a minute.") from None
        if e.code in (500, 502, 503, 504):
            raise LLMError("Genie's AI service is busy right now. Please try again in a moment.") from None
        raise LLMError("Genie could not get an answer from its AI service.") from None
    except (httpx2.HTTPError, OSError) as e:
        log.warning("Gemini network error %s", type(e).__name__)
        raise LLMError("Genie could not reach its AI service. Check the connection and try again.") from None

    calls = [{"name": c.name, "args": dict(c.args or {})} for c in (response.function_calls or [])]
    content = response.candidates[0].content if response.candidates else None
    parts = (content.parts or []) if content else []  # Gemini can send a reply with no parts
    text = "".join(p.text for p in parts if p.text and not p.thought)
    return {"role": "model", "text": text, "tool_calls": calls, "raw": content if parts else None,
            "usage": _usage(response.usage_metadata)}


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
