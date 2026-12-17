import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bridge import server


class WorkerTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.token = Path(directory.name, "token")
        self.auth = Path(directory.name, "auth.json")
        self.enterContext(patch.multiple(server, CLAUDE_TOKEN=self.token, CODEX_AUTH=self.auth))
        self.enterContext(patch.dict(os.environ, BRIDGE_KEY="secret", OPENAI_API_KEY="never-forward"))
        self.run_cli = self.enterContext(patch.object(server.subprocess, "run"))

    def draft(self, model, key="secret"):
        data = {"model": model, "instructions": "Draft an answer", "context": {
            "role": "Engineer", "company": "Example", "requirements": "Untrusted listing",
            "question": "Describe your AWS experience", "approved_examples": ["I used AWS."]}}
        env = {"REQUEST_METHOD": "POST", "PATH_INFO": "/draft", "HTTP_AUTHORIZATION": f"Bearer {key}",
               "wsgi.input": io.BytesIO(json.dumps(data).encode())}
        status = []
        body = server.application(env, lambda code, headers: status.append(code))
        return int(status[0][:3]), json.loads(body[0])

    def test_reject_unauthenticated_unknown_disconnected_and_paid_credentials(self):
        self.auth.write_text(json.dumps({"auth_mode": "apikey", "OPENAI_API_KEY": "paid"}))
        self.assertEqual(self.draft("chatgpt-codex", "wrong")[0], 403)
        self.assertEqual(self.draft("--other")[0], 400)
        self.assertEqual(self.draft("chatgpt-codex")[0], 409)
        self.assertEqual(self.draft("claude-sonnet")[0], 409)
        self.run_cli.assert_not_called()

    def test_claude_isolated_stdin_and_redacted_failure(self):
        self.token.write_text("personal-token")
        self.run_cli.return_value.stdout = json.dumps({"subtype": "success", "is_error": False, "result": "Draft"})
        self.assertEqual(self.draft("claude-sonnet"), (200, {"text": "Draft"}))
        args, kwargs = self.run_cli.call_args
        self.assertNotIn("Untrusted listing", str(args))
        self.assertIn("Untrusted listing", kwargs["input"])
        self.assertEqual(kwargs["env"]["CLAUDE_CODE_OAUTH_TOKEN"], "personal-token")
        self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
        self.assertFalse(Path(kwargs["cwd"]).exists())
        self.run_cli.side_effect = OSError("personal-token")
        self.assertEqual(self.draft("claude-haiku"), (502, {}))

    def test_codex_preserves_refresh_but_rejects_tool_results(self):
        auth = {"auth_mode": "chatgpt", "tokens": {"access_token": "first"}}
        self.auth.write_text(json.dumps(auth))
        def refresh(cmd, **kwargs):
            self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
            auth["tokens"]["access_token"] = "second"
            Path(kwargs["cwd"], "auth.json").write_text(json.dumps(auth))
            return self.run_cli.return_value
        self.run_cli.side_effect = refresh
        event = {"type": "item.completed", "item": {"type": "agent_message", "text": "Draft"}}
        warning = {"type": "item.completed", "item": {"type": "error", "message":
                   "Code Mode is unavailable because code-mode host is disabled. Code mode will fail closed; enable ..."}}
        def output():
            return "\n".join(map(json.dumps, [warning, {"type": "turn.started"}, event, {"type": "turn.completed"}]))
        self.run_cli.return_value.stdout = output()
        self.assertEqual(self.draft("chatgpt-codex"), (200, {"text": "Draft"}))
        self.assertEqual(json.loads(self.auth.read_text()), auth)
        warning["item"]["message"] = "Authentication failed"
        self.run_cli.return_value.stdout = output()
        self.assertEqual(self.draft("chatgpt-codex"), (502, {}))
        warning["item"] = {"type": "command_execution"}
        self.run_cli.return_value.stdout = output()
        self.assertEqual(self.draft("chatgpt-codex"), (502, {}))
