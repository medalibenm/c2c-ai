"""LLM layer. One call shape for the whole engine: system + user → JSON matching a schema.

Providers (env LLM_PROVIDER):
  anthropic      Claude via the official SDK, structured outputs (output_config.format)
  openai_compat  any OpenAI-compatible endpoint (DeepSeek, OpenCode, …), JSON mode
  offline        no LLM: callers fall back to deterministic heuristics
Two tiers: "extract" (light model: fields, facts, section fallback) and
"judge" (stronger model: rule judgement, regex confirmation, Q&A).
"""
import json
import logging
import re

from . import config

log = logging.getLogger("ouvrage.llm")


class LLMError(Exception):
    pass


def provider():
    p = config.LLM_PROVIDER
    if p == "auto":
        if config.ANTHROPIC_API_KEY:
            return "anthropic"
        if config.OPENAI_COMPAT_API_KEY:
            return "openai_compat"
        return "offline"
    return p


def is_offline():
    return provider() == "offline"


def describe():
    p = provider()
    if p == "anthropic":
        return {"provider": p, "extract_model": config.ANTHROPIC_EXTRACT_MODEL, "judge_model": config.ANTHROPIC_JUDGE_MODEL}
    if p == "openai_compat":
        return {"provider": p, "base_url": config.OPENAI_COMPAT_BASE_URL,
                "extract_model": config.OPENAI_COMPAT_EXTRACT_MODEL, "judge_model": config.OPENAI_COMPAT_JUDGE_MODEL}
    return {"provider": "offline", "note": "heuristic mode: no LLM key set"}


_clients = {}


def _anthropic():
    if "anthropic" not in _clients:
        import anthropic
        _clients["anthropic"] = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY, max_retries=3)
    return _clients["anthropic"]


def _openai():
    if "openai" not in _clients:
        from openai import OpenAI
        _clients["openai"] = OpenAI(api_key=config.OPENAI_COMPAT_API_KEY, base_url=config.OPENAI_COMPAT_BASE_URL, max_retries=3)
    return _clients["openai"]


def _first_json(text):
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            return json.loads(m.group(0))
        raise


def json_call(system, user, schema, tier="extract", max_tokens=8000):
    """Return a dict matching `schema`. Raises LLMError (callers degrade gracefully)."""
    p = provider()
    if p == "offline":
        raise LLMError("offline")
    if p == "anthropic":
        return _call_anthropic(system, user, schema, tier, max_tokens)
    if p == "openai_compat":
        return _call_openai(system, user, schema, tier, max_tokens)
    raise LLMError(f"unknown provider {p}")


def _call_anthropic(system, user, schema, tier, max_tokens):
    import anthropic
    client = _anthropic()
    model = config.ANTHROPIC_JUDGE_MODEL if tier == "judge" else config.ANTHROPIC_EXTRACT_MODEL
    output_config = {"format": {"type": "json_schema", "schema": schema}}
    if tier == "judge":
        output_config["effort"] = config.ANTHROPIC_JUDGE_EFFORT
    kwargs = dict(model=model, max_tokens=max_tokens, system=system,
                  messages=[{"role": "user", "content": user}], output_config=output_config,
                  cache_control={"type": "ephemeral"})
    try:
        if tier == "judge" and config.ANTHROPIC_FALLBACKS:
            try:
                with client.beta.messages.stream(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs) as s:
                    resp = s.get_final_message()
            except anthropic.BadRequestError as e:
                log.warning("fallbacks rejected (%s); retrying without", e)
                with client.messages.stream(**kwargs) as s:
                    resp = s.get_final_message()
        else:
            with client.messages.stream(**kwargs) as s:
                resp = s.get_final_message()
    except anthropic.APIStatusError as e:
        raise LLMError(f"anthropic {e.status_code}: {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise LLMError(f"anthropic connection: {e}") from e
    if resp.stop_reason == "refusal":
        raise LLMError("refusal")
    if resp.stop_reason == "max_tokens":
        raise LLMError("max_tokens reached")
    text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise LLMError(f"invalid JSON from model: {e}") from e


def _call_openai(system, user, schema, tier, max_tokens):
    from openai import APIError
    client = _openai()
    model = config.OPENAI_COMPAT_JUDGE_MODEL if tier == "judge" else config.OPENAI_COMPAT_EXTRACT_MODEL
    sys = (system + "\n\nRéponds UNIQUEMENT par un objet JSON valide conforme à ce schéma JSON "
           "(toutes les clés présentes, null si inconnu) :\n" + json.dumps(schema, ensure_ascii=False))
    kwargs = dict(model=model, max_tokens=min(max_tokens, 8000),
                  messages=[{"role": "system", "content": sys}, {"role": "user", "content": user}])
    if config.OPENAI_COMPAT_JSON_MODE:
        kwargs["response_format"] = {"type": "json_object"}
    last = None
    for _ in range(2):
        try:
            r = client.chat.completions.create(**kwargs)
        except APIError as e:
            raise LLMError(f"openai_compat: {e}") from e
        text = r.choices[0].message.content or ""
        try:
            return _first_json(text)
        except (json.JSONDecodeError, ValueError) as e:
            last = e
    raise LLMError(f"invalid JSON from model: {last}")


# ---------- schema helpers (structured-output friendly: all keys required, no extras) ----------
def obj(props, required=None):
    return {"type": "object", "properties": props, "required": required or list(props), "additionalProperties": False}


def nullable(t):
    return {"anyOf": [t, {"type": "null"}]}


STR = {"type": "string"}
NUM = {"type": "number"}
BOOL = {"type": "boolean"}


def arr(t):
    return {"type": "array", "items": t}


def enum(values):
    return {"type": "string", "enum": list(values)}
