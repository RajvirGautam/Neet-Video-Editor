"""One call: a system prompt + a user message in, JSON matching a schema out.

Two backends, chosen by `llm_backend` in config/settings.json:

  claude-cli  (default) — the Claude Code CLI in headless mode (`claude -p`), on the
              subscription this laptop is logged into. No API key needed. `--json-schema`
              validates the answer; tools, MCP servers and session history are switched off.
  anthropic   — the Anthropic API through the official SDK. Needs ANTHROPIC_API_KEY (or an
              `ant auth login` profile). This is the one to use on a cloud worker later.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

from . import config
from .util import StepError


class LLMRefused(StepError):
    pass


def complete_json(system: str, user: str, schema: dict) -> tuple[dict, dict]:
    """Returns (parsed JSON, meta: backend, model, cost/usage when known)."""
    backend = config.get("llm_backend")
    if backend == "claude-cli":
        return _claude_cli(system, user, schema)
    if backend == "anthropic":
        return _anthropic(system, user, schema)
    raise StepError(f"unknown llm_backend {backend!r} (use claude-cli or anthropic)")


def _claude_cli(system: str, user: str, schema: dict) -> tuple[dict, dict]:
    exe = shutil.which(os.path.expanduser(config.get("claude_cli"))) or os.path.expanduser(config.get("claude_cli"))
    # The long instructions travel on stdin with the transcript, not on the command line: Windows
    # caps a command line at 32k characters and a .cmd shim re-parses quotes.
    cmd = [exe, "-p", "--model", config.get("llm_model"), "--effort", config.get("llm_effort"),
           "--output-format", "json", "--json-schema", json.dumps(schema, separators=(",", ":")),
           "--system-prompt", "Follow the instructions at the top of the user's message exactly.",
           "--tools", "", "--strict-mcp-config", "--no-session-persistence"]
    stdin = f"<instructions>\n{system}\n</instructions>\n\n{user}"
    try:
        r = subprocess.run(cmd, input=stdin, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=1800, cwd=config.DATA)
    except FileNotFoundError:
        raise StepError("The `claude` CLI was not found. Install Claude Code, or set llm_backend to "
                        "\"anthropic\" in config/settings.local.json.")
    except subprocess.TimeoutExpired:
        raise StepError("claude -p timed out after 30 minutes")
    try:
        out = json.loads(r.stdout)
    except json.JSONDecodeError:
        raise StepError(f"claude -p returned no JSON (exit {r.returncode}):\n{(r.stderr or r.stdout)[-1500:]}")
    if out.get("is_error") or out.get("subtype") != "success":
        raise StepError(f"claude -p failed: {out.get('subtype')} {str(out.get('result'))[:800]}")
    data = out.get("structured_output")
    if data is None:
        try:
            data = json.loads(out.get("result") or "")
        except json.JSONDecodeError:
            raise StepError("claude -p answered without structured output:\n" + str(out.get("result"))[:800])
    meta = {"backend": "claude-cli", "model": config.get("llm_model"),
            "cost_usd": out.get("total_cost_usd"), "duration_ms": out.get("duration_ms")}
    return data, meta


def _anthropic(system: str, user: str, schema: dict) -> tuple[dict, dict]:
    try:
        import anthropic
    except ImportError:
        raise StepError("The anthropic package is missing: .venv/bin/pip install -r requirements.txt")
    client = anthropic.Anthropic()
    try:
        # Streaming: a long transcript in, several thousand tokens out — avoids HTTP timeouts.
        # Server-side fallback re-runs a refused request on another model inside the same call.
        with client.beta.messages.stream(
            model=config.get("llm_model"),
            max_tokens=32000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=system,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": config.get("llm_effort"),
                           "format": {"type": "json_schema", "schema": schema}},
        ) as stream:
            msg = stream.get_final_message()
    except anthropic.AuthenticationError:
        raise StepError("Anthropic API: no valid credentials. Set ANTHROPIC_API_KEY, or use llm_backend claude-cli.")
    except anthropic.RateLimitError as e:
        raise StepError(f"Anthropic API rate limit: {e}")
    except anthropic.APIStatusError as e:
        raise StepError(f"Anthropic API error {e.status_code}: {e.message}")
    except anthropic.APIConnectionError as e:
        raise StepError(f"Anthropic API unreachable: {e}")
    if msg.stop_reason == "refusal":
        cat = getattr(msg.stop_details, "category", None) if msg.stop_details else None
        raise LLMRefused(f"the model declined this transcript (category: {cat})")
    if msg.stop_reason == "max_tokens":
        raise StepError("the answer was cut off at max_tokens; lower window_s in settings")
    text = next((b.text for b in msg.content if b.type == "text"), "")
    meta = {"backend": "anthropic", "model": msg.model,
            "input_tokens": msg.usage.input_tokens, "output_tokens": msg.usage.output_tokens}
    return json.loads(text), meta
