"""Private single-user drafting worker. No Jobsearch database or application access."""
import hmac
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading

from waitress import serve


CLAUDE_TOKEN = Path("/credentials/claude/token")
CODEX_AUTH = Path("/auth/auth.json")
MODELS = {"claude-sonnet": "sonnet", "claude-haiku": "haiku", "claude-opus": "opus",
          "chatgpt-codex": None}
BUSY = threading.Lock()


def connected():
    available = []
    if CLAUDE_TOKEN.is_file() and CLAUDE_TOKEN.stat().st_size:
        available.extend(k for k in MODELS if k.startswith("claude-"))
    if CODEX_AUTH.is_file():
        auth = json.loads(CODEX_AUTH.read_text())
        if auth.get("auth_mode") == "chatgpt" and auth.get("tokens") and not auth.get("OPENAI_API_KEY"):
            available.append("chatgpt-codex")
    return available


def complete(model, instructions, context):
    with tempfile.TemporaryDirectory() as home:
        env = {"HOME": home, "PATH": "/tools:/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"}
        prompt = json.dumps(context, ensure_ascii=False)
        if model == "chatgpt-codex":
            # Keep only login state across requests, including any refreshed credentials.
            auth = Path(home) / "auth.json"
            previous = CODEX_AUTH.read_bytes()
            auth.write_bytes(previous)
            env["CODEX_HOME"] = home
            cmd = ["codex", "exec", "--ephemeral", "--ignore-user-config",
                   "--skip-git-repo-check", "--sandbox", "read-only", "--disable", "shell_tool",
                   "--disable", "code_mode", "--disable", "code_mode_host", "-c", 'approval_policy="never"',
                   "--disable", "apps", "--disable", "plugins", "--disable", "multi_agent",
                   "--disable", "shell_snapshot", "-c", 'forced_login_method="chatgpt"',
                   "-c", 'web_search="disabled"', "-c", "analytics.enabled=false",
                   "-c", 'history.persistence="none"', "--json", "-"]
            prompt = instructions + "\n\n" + prompt
        else:
            env.update(CLAUDE_CODE_OAUTH_TOKEN=CLAUDE_TOKEN.read_text().strip(),
                       CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", CLAUDE_CODE_SKIP_PROMPT_HISTORY="1")
            cmd = ["claude", "-p", "--model", MODELS[model], "--safe-mode", "--tools", "",
                   "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence",
                   "--max-turns", "1", "--system-prompt", instructions, "--output-format", "json"]
        try:
            result = subprocess.run(cmd, input=prompt, cwd=home, env=env, text=True,
                                    capture_output=True, check=True, timeout=65)
        finally:
            if model == "chatgpt-codex" and auth.is_file() and CODEX_AUTH.read_bytes() == previous:
                updated = auth.read_bytes()
                if updated != previous and json.loads(updated).get("auth_mode") == "chatgpt":
                    pending = CODEX_AUTH.with_suffix(".new")
                    pending.write_bytes(updated)
                    pending.replace(CODEX_AUTH)
        if model != "chatgpt-codex":
            response = json.loads(result.stdout)
            if response.get("is_error") is not False or response.get("subtype") != "success":
                raise ValueError
            return response["result"].strip()
        return codex_answer(result.stdout)


def codex_answer(output):
    messages = []
    started = finished = False
    for line in output.splitlines():
        event = json.loads(line)
        item = event.get("item", {})
        kind = event["type"]
        # Codex 0.177.4 reports our deliberately disabled code host as a startup error.
        if (not started and kind == "item.completed" and item.get("type") == "error"
                and item.get("message", "").startswith(
                    "Code Mode is unavailable because code-mode host is disabled. Code mode will fail closed;")):
            continue
        if kind in {"error", "turn.failed"} or (item and item.get("type") not in {"agent_message", "reasoning"}):
            raise ValueError
        if kind == "turn.started":
            started = True
        elif kind == "turn.completed":
            finished = True
        elif kind == "item.completed" and item["type"] == "agent_message":
            messages.append(item["text"])
    if not started or not finished or len(messages) != 1:
        raise ValueError
    return messages[0].strip()


def application(environ, start_response):
    def reply(status, **data):
        start_response(status, [("Content-Type", "application/json"), ("Cache-Control", "no-store")])
        return [json.dumps(data).encode()]

    key = os.environ["BRIDGE_KEY"]
    supplied = environ.get("HTTP_AUTHORIZATION", "").encode()
    if not key or not hmac.compare_digest(supplied, f"Bearer {key}".encode()):
        return reply("403 Forbidden")
    route = (environ["REQUEST_METHOD"], environ["PATH_INFO"])
    try:
        if route == ("GET", "/models"):
            return reply("200 OK", models=connected())
        if route != ("POST", "/draft"):
            return reply("404 Not Found")
        body = json.load(environ["wsgi.input"])
        model, instructions, context = body["model"], body["instructions"], body["context"]
        if (model not in MODELS or not isinstance(instructions, str) or len(instructions) > 2000
                or not isinstance(context, dict) or set(context) != {
                    "role", "company", "requirements", "question", "approved_examples"}):
            return reply("400 Bad Request")
        if model not in connected():
            return reply("409 Conflict")
    except (ValueError, TypeError, AttributeError, KeyError, OSError):
        return reply("400 Bad Request")
    if not BUSY.acquire(blocking=False):
        return reply("429 Too Many Requests")
    try:
        text = complete(model, instructions, context)
        return reply("200 OK", text=text)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
        return reply("502 Bad Gateway")
    finally:
        BUSY.release()


if __name__ == "__main__":
    os.umask(0o077)
    if len(os.environ.get("BRIDGE_KEY", "")) < 32:
        raise SystemExit("Missing bridge key")
    serve(application, listen="0.0.0.0:8740", max_request_body_size=131072, channel_timeout=90)
