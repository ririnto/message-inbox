"""Exercise the actual SDK resolver in both supported protocol eras."""

import asyncio
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


async def check_confirmation():
    sys.path.insert(0, str(ROOT))
    from mcp import Client
    from mcp.shared.exceptions import MCPError
    from mcp.types import ElicitResult
    from server import create_server
    from test_replies import FakeTransport, configured_inbox

    for mode in ("auto", "legacy"):
        transport = FakeTransport()
        server = create_server(configured_inbox(transport))
        shown = []

        async def approve(context, params):
            shown.append(params.message)
            assert "discord" in params.message and "100" in params.message
            assert "20" in params.message and "Synthetic chosen reply" in params.message
            assert not transport.posts
            return ElicitResult(action="accept", content={"confirmed": True})

        async def decline(context, params):
            return ElicitResult(action="decline")

        async def not_approved(context, params):
            return ElicitResult(action="accept", content={"confirmed": False})

        args = {"provider": "discord", "conversation_id": "100", "message_id": "20", "text": "Synthetic chosen reply"}
        async with Client(server, mode=mode, elicitation_callback=decline) as client:
            prepared = await client.call_tool("prepare_reply", args)
            assert not prepared.is_error
            draft_id = prepared.structured_content["draft_id"]
            declined = await client.call_tool("send_reply", {"draft_id": draft_id})
            assert declined.is_error
            assert not transport.posts

        async with Client(server, mode=mode) as client:
            try:
                denied = await client.call_tool("send_reply", {"draft_id": draft_id, "confirmation": {"confirmed": True}})
            except MCPError:
                pass
            else:
                assert denied.is_error
            assert not transport.posts

        async with Client(server, mode=mode, elicitation_callback=not_approved) as client:
            not_sent = await client.call_tool("send_reply", {"draft_id": draft_id})
            assert not_sent.structured_content["status"] == "not_confirmed"
            assert not transport.posts

        async with Client(server, mode=mode, elicitation_callback=approve) as client:
            sent = await client.call_tool("send_reply", {"draft_id": draft_id})
            assert not sent.is_error
            assert sent.structured_content["status"] == "sent"
            assert sent.structured_content["message_id"] == "21"
            duplicate = await client.call_tool("send_reply", {"draft_id": draft_id})
            assert duplicate.is_error
            status = await client.call_tool("reply_status", {"draft_id": draft_id})
            assert status.structured_content["status"] == "sent"
        assert len(transport.posts) == 1
        assert len(shown) == 1
        print(f"{mode}: decline, missing confirmation capability, unchecked form, explicit accept, duplicate blocked")


class ConfirmationTests(unittest.TestCase):
    def test_sdk_confirmation_gate(self):
        with tempfile.TemporaryDirectory() as folder:
            requirements = Path(folder) / "requirements.txt"
            subprocess.run([
                "uv", "export", "--script", str(ROOT / "server.py"), "--locked",
                "--no-hashes", "--output-file", str(requirements), "--quiet",
            ], cwd=ROOT, check=True, timeout=90)
            subprocess.run([
                "uv", "run", "--no-project", "--with-requirements", str(requirements),
                "python", str(Path(__file__).resolve()), "--sdk-check",
            ], cwd=ROOT, check=True, timeout=120)


if __name__ == "__main__":
    if sys.argv[1:] == ["--sdk-check"]:
        asyncio.run(check_confirmation())
    else:
        unittest.main()
