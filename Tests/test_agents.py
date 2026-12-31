import asyncio
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from agents import CODEX_AGENT, AcpClient, AgentSpec, probe_agent
from session import BridgeError
from task_intent import Intent
from tasks import Tasks
from test_tasks import FakeClient


def fixture():
    return AgentSpec(
        "acp",
        "Fixture",
        sys.executable,
        ("-I", "-B", str(Path(__file__).with_name("acp_fixture.py").resolve())),
    )


class Adapters(unittest.IsolatedAsyncioTestCase):
    def test_default_and_invalid_settings(self):
        self.assertEqual(AgentSpec.load({}), CODEX_AGENT)
        for kw in (
            {"kind": "unknown"},
            {"kind": "acp", "path": "agent", "name": "Test"},
            {"kind": "acp", "name": "local", "path": "/test", "arguments": '["--api-key=secret"]'},
            {"kind": "acp", "name": "Codex", "path": "/test"},
            {
                "kind": "acp",
                "name": "local",
                "path": "/test",
                "arguments": '["--dangerously-skip-permissions"]',
            },
        ):
            with self.assertRaises(BridgeError):
                AgentSpec.load(kw)

    async def test_stdio_reject_host_access_filter_thoughts_and_other_sessions(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test", "OPENAI_API_KEY": "test"}):
            self.assertIn("ACP 1", await probe_agent(fixture()))
            client = AcpClient(fixture())
            try:
                await client.open()
                parts = []
                await client.prompt("sample", parts.append)
                self.assertEqual(parts, ["测试通过"])
                self.assertEqual(client.blocked, 2)
            finally:
                await client.close()
                self.assertFalse(Path(client.folder.name).exists())

    async def test_external_requires_screen_and_rejects_retargeting(self):
        t = Tasks("/unused", lambda *_: None, FakeClient())
        t.ready = True
        t.agent = fixture()
        await t.spoken("新建一个任务，写一首诗")
        self.assertFalse(t.pending.voice_ok)
        self.assertEqual(t.pending.display()["provider"], "Fixture")
        await t.spoken("确认创建")
        self.assertFalse(t.external)
        t.agent = CODEX_AGENT
        msg = await t.handle(Intent("confirm", t.pending.key), "screen")
        self.assertIn("变更", msg)
        self.assertFalse(t.client.actions)
        self.assertFalse(t.external)

    async def test_same_session_queue_and_no_repeat(self):
        t = Tasks("/unused", lambda *_: None, FakeClient())
        t.ready = True
        t.agent = fixture()
        try:
            await t.spoken("新建一个任务，写一首诗")
            key = t.pending.key
            await t.handle(Intent("confirm", key), "screen")
            job = next(iter(t.external.values()))
            old = job.turn
            self.assertEqual(job.route, "acp_queue")
            self.assertIs(await t.fetch(job.id), job)
            await t.spoken("给刚才的任务追加要求，只用两句")
            self.assertFalse(t.pending.voice_ok)
            msg = await t.handle(Intent("confirm", t.pending.key), "screen")
            self.assertIn("排入", msg)
            await t.handle(Intent("confirm", key), "screen")
            await asyncio.gather(*list(t.runners.values()))
            self.assertEqual(len(t.external), 1)
            self.assertNotEqual(job.turn, old)
            self.assertEqual(job.note, "测试通过")
            self.assertEqual(job.state, "completed")
            self.assertEqual(job.route, "")
            self.assertFalse(t.client.actions)
        finally:
            for cl in t.acp_clients.values():
                await cl.close()

    async def test_missing_external_never_tries_a_codex_thread(self):
        t = Tasks("/unused", lambda *_: None, FakeClient())
        self.assertIsNone(await t.fetch("acp_missing"))
        self.assertFalse(t.client.actions)


if __name__ == "__main__":
    unittest.main()
