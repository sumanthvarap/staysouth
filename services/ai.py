"""The Gemini client.

One job: send a prompt, ask for JSON, hand the caller a Python dict. Every
failure is raised as AIError so the caller can fall back to the rule-based
path instead of showing an error page.

Nothing in this module decides what is true. The prompts live in the modules
that use them, and every answer they get back is checked against the database
before it reaches a page (see nlsearch.py, reasons.py and planner.py).
"""
import json
import os
import re
import urllib.error
import urllib.request

DEFAULT_MODEL = "gemini-2.5-flash"
DEFAULT_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
TIMEOUT_SECONDS = 20


class AIError(Exception):
    """Anything that stopped the model from giving us usable JSON."""


def api_key():
    return os.environ.get("GEMINI_API_KEY", "").strip()


def model_name():
    return os.environ.get("GEMINI_MODEL", "").strip() or DEFAULT_MODEL


def enabled():
    return bool(api_key())


def status():
    """What the pages and the API report about the model."""
    if enabled():
        return {"enabled": True, "model": model_name(), "reason": ""}
    return {
        "enabled": False,
        "model": None,
        "reason": "No GEMINI_API_KEY is set on this copy, so it runs without the language model.",
    }


def generate_json(prompt, system=None, temperature=0.2, max_output_tokens=1200):
    """Ask the model for a JSON object and return it as a dict."""
    if not enabled():
        raise AIError("No GEMINI_API_KEY is set.")

    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": temperature,
            "maxOutputTokens": max_output_tokens,
            "responseMimeType": "application/json",
        },
    }
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}

    base = os.environ.get("GEMINI_API_BASE", "").strip() or DEFAULT_BASE
    url = "{}/{}:generateContent".format(base.rstrip("/"), model_name())
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key()},
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise AIError("Gemini returned HTTP {}: {}".format(exc.code, detail))
    except Exception as exc:  # DNS, TLS, timeout, bad JSON
        raise AIError("Could not reach Gemini: {}".format(exc))

    text = _text_of(payload)
    if not text:
        raise AIError("The model returned no text.")
    return _parse_json(text)


def _text_of(payload):
    feedback = payload.get("promptFeedback") or {}
    if feedback.get("blockReason"):
        raise AIError("The model blocked the request ({}).".format(feedback["blockReason"]))

    candidates = payload.get("candidates") or []
    if not candidates:
        raise AIError("The model returned no candidates.")

    content = candidates[0].get("content") or {}
    parts = content.get("parts") or []
    return "".join(part.get("text", "") for part in parts).strip()


def _parse_json(text):
    """Parse the reply, tolerating a fenced block or a sentence around it."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()

    try:
        return json.loads(cleaned)
    except ValueError:
        pass

    decoder = json.JSONDecoder()
    for index, char in enumerate(cleaned):
        if char in "{[":
            try:
                value, _ = decoder.raw_decode(cleaned[index:])
                return value
            except ValueError:
                continue
    raise AIError("The model did not return JSON.")
