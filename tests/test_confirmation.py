"""Exercise the actual SDK resolver in both supported protocol eras."""

import asyncio
import json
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
    from test_replies import FakeTransport, configured_inbox, discord_source
    from test_telegram_queue import QueueTransport, owned_inbox, update

    class ReadTransport(FakeTransport):
        def get(self, url, headers=None):
            self.reads.append((url, headers))
            record = discord_source()
            return [record] if "messages?" in url else record

    for mode in ("auto", "legacy"):
        read_transport = ReadTransport()
        read_server = create_server(configured_inbox(read_transport))
        async with Client(read_server, mode=mode) as client:
            scope = {"provider": "discord", "conversation_id": "100"}
            record = {
                **scope, "message_id": "20", "sender": "Example",
                "text": "Synthetic original", "timestamp": "2026-01-01T12:00:00Z",
            }
            page = {**scope, "coverage": "channel-history", "messages": [record],
                    "scanned": 1, "next_cursor": None, "pending_queue_limit_reached": False}
            for name, args, expected in (
                ("list_messages", scope, page),
                ("read_message", {**scope, "message_id": "20"}, record),
                ("search_messages", {**scope, "query": "original"}, page),
                ("search_messages", {**scope, "query": "absent"}, {**page, "messages": []}),
            ):
                result = await client.call_tool(name, args)
                assert not result.is_error
                assert result.structured_content is None
                assert len(result.content) == 1
                assert json.loads(result.content[0].text) == expected
        assert len(read_transport.reads) == 4 and not read_transport.posts
        print(f"{mode}: genuine SDK text-only list/read/search results decoded")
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

        for unsafe in ("\r", "\x1b", "\u202e", "\u2066", "\u2028"):
            transport = FakeTransport()
            invalid_label_server = create_server(configured_inbox(transport, label=f"Example{unsafe}spoof"))
            async with Client(invalid_label_server, mode=mode, elicitation_callback=approve) as client:
                invalid_label = await client.call_tool("prepare_reply", args)
                assert invalid_label.is_error
            invalid_text_server = create_server(configured_inbox(transport))
            async with Client(invalid_text_server, mode=mode, elicitation_callback=approve) as client:
                invalid_text = await client.call_tool("prepare_reply", {**args, "text": f"Unsafe{unsafe}spoof"})
                assert invalid_text.is_error
            assert not transport.reads and not transport.posts

        transport = FakeTransport()
        newline_label_server = create_server(configured_inbox(transport, label="Example\nSpoof"))
        async with Client(newline_label_server, mode=mode, elicitation_callback=approve) as client:
            invalid_label = await client.call_tool("prepare_reply", args)
            assert invalid_label.is_error
        assert not transport.reads and not transport.posts
        label = "[Example](https://example.invalid) ```"
        text = "안녕하세요\n--- End reply text ---\n```json\n**spoof** \"text\" \\"
        server = create_server(configured_inbox(transport, label=label))
        received = []

        async def approve_framed(context, params):
            assert params.message.count("```") == 2
            block = params.message.split("```json\n", 1)[1].removesuffix("\n```")
            payload = json.loads(block)
            assert payload == {
                "provider": "telegram",
                "conversation_id": "-100",
                "conversation_label": label,
                "source_message_id": "20",
                "thread_id": "9",
                "text": text,
            }
            assert not transport.posts
            received.append(payload)
            return ElicitResult(action="accept", content={"confirmed": True})

        async with Client(server, mode=mode, elicitation_callback=approve_framed) as client:
            prepared = await client.call_tool("prepare_reply", {**args, "provider": "telegram", "conversation_id": "-100", "text": text})
            assert not prepared.is_error
            sent = await client.call_tool("send_reply", {"draft_id": prepared.structured_content["draft_id"]})
            assert sent.structured_content["status"] == "sent"
        assert len(received) == len(transport.posts) == 1
        assert transport.posts[0][1]["text"] == text
        assert transport.posts[0][1]["message_thread_id"] == 9
        print(f"{mode}: control rejection; exact JSON framing of Markdown, line breaks and Telegram thread")

        queue = QueueTransport([update(5, 20), update(6, 21)])
        default_server = create_server(owned_inbox(queue, False))
        async with Client(default_server, mode=mode) as client:
            tools = await client.list_tools()
            assert "acknowledge_telegram_updates" not in {tool.name for tool in tools.tools}
        assert not queue.offsets

        server = create_server(owned_inbox(queue))
        async with Client(server, mode=mode, elicitation_callback=decline) as client:
            prepared = await client.call_tool("prepare_telegram_acknowledgment", {})
            assert not prepared.is_error
            ack_id = prepared.structured_content["draft_id"]
            declined = await client.call_tool("acknowledge_telegram_updates", {"draft_id": ack_id})
            assert declined.is_error
        assert queue.offsets == [None]

        async with Client(server, mode=mode) as client:
            try:
                denied = await client.call_tool("acknowledge_telegram_updates", {"draft_id": ack_id, "confirmation": {"confirmed": True}})
            except MCPError:
                pass
            else:
                assert denied.is_error
        assert queue.offsets == [None]

        async def approve_ack(context, params):
            block = params.message.split("```json\n", 1)[1].removesuffix("\n```")
            assert json.loads(block) == {
                "draft_id": ack_id, "status": "pending_confirmation", "count": 2,
                "first_update_id": 5, "last_update_id": 6, "conversation_ids": ["-100"],
            }
            assert "remove" in params.message and "restart" in params.message
            assert queue.offsets == [None]
            return ElicitResult(action="accept", content={"confirmed": True})

        async with Client(server, mode=mode, elicitation_callback=approve_ack) as client:
            acknowledged = await client.call_tool("acknowledge_telegram_updates", {"draft_id": ack_id})
            assert acknowledged.structured_content["status"] == "acknowledged"
            duplicate = await client.call_tool("acknowledge_telegram_updates", {"draft_id": ack_id})
            assert duplicate.is_error
        assert queue.offsets == [None, None, 7]
        print(f"{mode}: explicit owner-only acknowledgment, host confirmation and duplicate blocked")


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
