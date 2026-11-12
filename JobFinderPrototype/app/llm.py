"""Thin wrapper over Claude (Anthropic SDK) and ChatGPT (OpenAI SDK).

Every call asks for JSON matching a schema and returns a parsed dict.
Keys come from the local Settings page; nothing is sent anywhere else.
"""
import json

from . import db


class LLMUnavailable(Exception):
    pass


class LLMError(Exception):
    pass


def provider() -> str | None:
    s = db.get_settings()
    p = s.get("llm_provider", "none")
    if p == "anthropic" and s.get("anthropic_api_key"):
        return "anthropic"
    if p == "openai" and s.get("openai_api_key"):
        return "openai"
    return None


def complete_json(system: str, user: str, schema: dict, max_tokens: int = 16000, effort: str = "low") -> dict:
    s = db.get_settings()
    p = provider()
    if p == "anthropic":
        return _anthropic(s, system, user, schema, max_tokens, effort)
    if p == "openai":
        return _openai(s, system, user, schema)
    raise LLMUnavailable("No LLM configured. Add an API key on the Settings page.")


def _anthropic(s, system, user, schema, max_tokens, effort):
    import anthropic

    client = anthropic.Anthropic(api_key=s["anthropic_api_key"])
    kwargs = dict(
        model=s.get("anthropic_model") or "claude-opus-5-5",
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
    )
    try:
        try:
            # Server-side fallback: if a safety classifier declines, the API retries on a fallback model.
            resp = client.beta.messages.create(
                betas=["server-side-fallback-2026-07-01"], extra_body={"fallbacks": "default"}, **kwargs)
        except anthropic.BadRequestError:
            # Models/accounts that don't accept the fallback parameter: plain request.
            resp = client.messages.create(**kwargs)
    except anthropic.AuthenticationError as e:
        raise LLMError("Anthropic rejected the API key. Check it on the Settings page.") from e
    except anthropic.RateLimitError as e:
        raise LLMError("Anthropic rate limit hit; try again in a minute.") from e
    except anthropic.APIConnectionError as e:
        raise LLMError("Could not reach the Anthropic API.") from e
    except anthropic.APIStatusError as e:
        raise LLMError(f"Anthropic API error {e.status_code}: {e.message}") from e

    if resp.stop_reason == "refusal":
        raise LLMError("The model declined this request.")
    if resp.stop_reason == "max_tokens":
        raise LLMError("The model ran out of output tokens.")
    text = next((b.text for b in resp.content if b.type == "text"), "")
    return _parse(text)


def _openai(s, system, user, schema):
    import openai

    client = openai.OpenAI(api_key=s["openai_api_key"])
    try:
        resp = client.chat.completions.create(
            model=s.get("openai_model") or "gpt-5",
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            response_format={"type": "json_schema",
                             "json_schema": {"name": "result", "schema": schema, "strict": True}},
        )
    except openai.AuthenticationError as e:
        raise LLMError("OpenAI rejected the API key. Check it on the Settings page.") from e
    except openai.RateLimitError as e:
        raise LLMError("OpenAI rate limit or quota hit.") from e
    except openai.APIConnectionError as e:
        raise LLMError("Could not reach the OpenAI API.") from e
    except openai.APIStatusError as e:
        raise LLMError(f"OpenAI API error {e.status_code}: {e.message}") from e
    msg = resp.choices[0].message
    if getattr(msg, "refusal", None):
        raise LLMError("The model declined this request.")
    return _parse(msg.content or "")


def _parse(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("{"):]
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise LLMError("The model returned invalid JSON.") from e
