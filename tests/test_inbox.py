import json
import os
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from socketserver import TCPServer, BaseRequestHandler
import tempfile
import unittest
from unittest.mock import patch

from inbox import Conversation, HttpTransport, Inbox, InboxError, ProviderConfig, read_config


class MockTransport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, headers=None):
        self.calls.append((url, headers))
        if not self.responses:
            raise AssertionError("Unexpected provider call")
        return self.responses.pop(0)


def discord_message(message_id, channel_id="100", text="A synthetic message"):
    return {
        "id": message_id, "channel_id": channel_id, "author": {"username": "Example"},
        "timestamp": "2026-01-01T12:00:00Z", "content": text,
        "attachments": [{"url": "https://example.invalid/private-image"}],
    }


def telegram_update(update_id, message_id, chat_id=-100, text="An example message", kind="message"):
    return {
        "update_id": update_id,
        kind: {
            "message_id": message_id, "chat": {"id": chat_id}, "date": 1767268800,
            "from": {"first_name": "Example"}, "text": text,
        },
    }


class InboxTests(unittest.TestCase):
    def create_inbox(self, responses, discord=True, telegram=True):
        configs = {
            "discord": ProviderConfig("PLACEHOLDER_DISCORD", (Conversation("100", "Example"),)) if discord else None,
            "telegram": ProviderConfig("PLACEHOLDER_TELEGRAM", (Conversation("-100", "Example chat"),)) if telegram else None,
        }
        transport = MockTransport(responses)
        return Inbox(configs, transport), transport

    def test_explicit_allowlist_before_transport(self):
        inbox, transport = self.create_inbox([])
        self.assertEqual([(row["provider"], row["conversation_id"]) for row in inbox.conversations()],
                         [("discord", "100"), ("telegram", "-100")])
        for provider, channel in [("discord", "999"), ("telegram", "100"), ("unknown", "100"), ("discord", "100/other")]:
            with self.assertRaises(InboxError):
                inbox.list(provider, channel)
        with self.assertRaises(InboxError):
            inbox.read("discord", "100", "../other")
        self.assertEqual(transport.calls, [])

    def test_discord_scoped_pagination_and_read(self):
        inbox, transport = self.create_inbox([
            [discord_message("12", text="First"), discord_message("11", text="Second")],
            [discord_message("10", text="Third")],
            discord_message("10", text="Third"),
        ])
        page = inbox.list("discord", "100", 2)
        self.assertEqual(page["next_cursor"], "discord:100:11")
        self.assertEqual(page["coverage"], "channel-history")
        self.assertEqual(page["messages"][0]["message_id"], "12")
        self.assertNotIn("attachments", page["messages"][0])
        next_page = inbox.list("discord", "100", 2, page["next_cursor"])
        self.assertEqual(next_page["next_cursor"], None)
        self.assertEqual(inbox.read("discord", "100", "10"), next_page["messages"][0])
        self.assertEqual(transport.calls, [
            ("https://discord.com/api/v10/channels/100/messages?limit=2", {"Authorization": "Bot PLACEHOLDER_DISCORD"}),
            ("https://discord.com/api/v10/channels/100/messages?limit=2&before=11", {"Authorization": "Bot PLACEHOLDER_DISCORD"}),
            ("https://discord.com/api/v10/channels/100/messages/10", {"Authorization": "Bot PLACEHOLDER_DISCORD"}),
        ])

    def test_discord_rejects_wrong_scope_from_provider(self):
        inbox, _ = self.create_inbox([[discord_message("12", channel_id="999")], discord_message("9")])
        with self.assertRaises(InboxError):
            inbox.list("discord", "100")
        with self.assertRaises(InboxError):
            inbox.read("discord", "100", "10")

    def test_search_preserves_underlying_page_even_when_empty(self):
        inbox, _ = self.create_inbox([
            [discord_message("12", text="One"), discord_message("11", text="Two")],
            [discord_message("10", text="HELLO world")],
        ])
        page = inbox.list("discord", "100", 2, query="hello")
        self.assertEqual(page["messages"], [])
        self.assertEqual(page["next_cursor"], "discord:100:11")
        self.assertEqual(page["scanned"], 2)
        next_page = inbox.list("discord", "100", 2, cursor=page["next_cursor"], query="hello")
        self.assertEqual(next_page["messages"][0]["message_id"], "10")

    def test_telegram_pending_only_no_acknowledgment_and_scope_isolation(self):
        pending = {"ok": True, "result": [
            telegram_update(1, 21, text="Original"),
            telegram_update(2, 22, chat_id=-999, text="Unrelated private text"),
            telegram_update(3, 21, text="Edited", kind="edited_message"),
            telegram_update(4, 20, text="Earlier message"),
        ]}
        inbox, transport = self.create_inbox([pending, pending, pending])
        first = inbox.list("telegram", "-100", 1)
        self.assertEqual(first["coverage"], "pending-bot-updates")
        self.assertEqual(first["messages"][0]["text"], "Edited")
        self.assertEqual(first["next_cursor"], "telegram:-100:21")
        second = inbox.list("telegram", "-100", 1, cursor=first["next_cursor"])
        self.assertEqual(second["messages"][0]["message_id"], "20")
        self.assertIsNone(second["next_cursor"])
        self.assertEqual(inbox.read("telegram", "-100", "21")["text"], "Edited")
        self.assertNotIn("Unrelated private text", json.dumps([first, second]))
        self.assertEqual(transport.calls, [
            ("https://api.telegram.org/botPLACEHOLDER_TELEGRAM/getUpdates?timeout=0&limit=100", None)
        ] * 3)

    def test_telegram_rejects_oversized_provider_page(self):
        pending = {"ok": True, "result": [
            telegram_update(i, i, -100) for i in range(1, 102)
        ]}
        inbox, _ = self.create_inbox([pending])
        with self.assertRaisesRegex(InboxError, "Invalid provider page"):
            inbox.list("telegram", "-100")

    def test_telegram_limit_and_missing_message(self):
        pending = {"ok": True, "result": [telegram_update(i, i, -999) for i in range(1, 101)]}
        inbox, transport = self.create_inbox([pending, pending])
        page = inbox.list("telegram", "-100")
        self.assertTrue(page["pending_queue_limit_reached"])
        self.assertEqual(page["messages"], [])
        self.assertIsNone(page["next_cursor"])
        with self.assertRaisesRegex(InboxError, "pending bot updates"):
            inbox.read("telegram", "-100", "99")
        self.assertEqual(len(transport.calls), 2)

    def test_provider_authentication_isolated(self):
        inbox, transport = self.create_inbox([], discord=False)
        self.assertEqual(len(inbox.conversations()), 1)
        with self.assertRaisesRegex(InboxError, "not configured"):
            inbox.list("discord", "100")
        self.assertEqual(transport.calls, [])

    def test_bad_limits_do_not_call_provider(self):
        inbox, transport = self.create_inbox([])
        for limit in (0, 101, True, "1"):
            with self.assertRaises(InboxError):
                inbox.list("discord", "100", limit)
        self.assertEqual(transport.calls, [])

    def test_cursor_cannot_cross_provider_or_conversation(self):
        inbox, transport = self.create_inbox([])
        for cursor in ("telegram:-100:12", "discord:999:12", "discord:100:not-a-message"):
            with self.assertRaises(InboxError):
                inbox.list("discord", "100", cursor=cursor)
        self.assertEqual(transport.calls, [])

    def test_invalid_configuration_does_not_disable_other_provider(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            discord = root / "discord.json"
            discord.write_text("[" * 30000 + "0" + "]" * 30000)
            discord.chmod(0o600)
            telegram = root / "telegram.json"
            telegram.write_text(json.dumps({"token": "PLACEHOLDER", "conversations": [{"id": "-100", "label": "Example"}]}))
            telegram.chmod(0o600)
            transport = MockTransport([])
            inbox = Inbox.from_directory(root, transport)
            self.assertEqual([item["status"] for item in inbox.providers()], ["invalid", "configured"])
            self.assertEqual(inbox.conversations()[0]["provider"], "telegram")
            with self.assertRaisesRegex(InboxError, "configuration is invalid"):
                inbox.list("discord", "100")
            self.assertEqual(transport.calls, [])

    def test_transport_normalizes_deep_json_and_malformed_http_response(self):
        for response in (
            b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n"
            + b"[" * 30000 + b"0" + b"]" * 30000,
            b"SYNTHETIC_PRIVATE_PROVIDER_TEXT\r\n",
        ):
            with self.subTest(response_type=response[:8]):
                class Handler(BaseRequestHandler):
                    def handle(self):
                        self.request.recv(4096)
                        self.request.sendall(response)

                with TCPServer(("127.0.0.1", 0), Handler) as server:
                    thread = Thread(target=server.serve_forever, daemon=True)
                    thread.start()
                    try:
                        with self.assertRaisesRegex(InboxError, r"^Provider request failed\.$"):
                            HttpTransport().get(f"http://127.0.0.1:{server.server_address[1]}/synthetic")
                    finally:
                        server.shutdown()
                        thread.join()

    def test_transport_does_not_follow_redirects_or_disclose_request_url(self):
        calls = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                calls.append(self.path)
                self.send_response(302)
                self.send_header("Location", "/redirect-target")
                self.end_headers()

            def log_message(self, format, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with self.assertRaisesRegex(InboxError, r"^Provider request failed \(HTTP 302\)\.$"):
                    HttpTransport().get(f"http://127.0.0.1:{server.server_port}/SYNTHETIC_NOT_A_TOKEN")
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual(calls, ["/SYNTHETIC_NOT_A_TOKEN"])

    def test_config_path_error_is_normalized(self):
        with patch.object(Path, "exists", side_effect=PermissionError("SYNTHETIC_PRIVATE_PATH")):
            with self.assertRaisesRegex(InboxError, r"^Provider configuration could not be read\.$"):
                read_config(Path("synthetic"), "discord")

    def test_config_file_absence_private_permissions_and_validation(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            self.assertIsNone(read_config(directory, "discord"))
            path = directory / "discord.json"
            path.write_text(json.dumps({"token": "PLACEHOLDER", "conversations": [{"id": "100", "label": "Example"}]}))
            path.chmod(0o600)
            config = read_config(directory, "discord")
            self.assertEqual(config.conversations[0].id, "100")
            self.assertFalse(config.conversations[0].allow_reply)
            self.assertNotIn("PLACEHOLDER", repr(config))
            self.assertIsNone(read_config(directory, "telegram"))
            path.write_text(json.dumps({"token": "PLACEHOLDER", "conversations": [
                {"id": "100", "label": "Example", "allow_reply": True},
            ]}))
            self.assertTrue(read_config(directory, "discord").conversations[0].allow_reply)
            path.write_text(json.dumps({"token": "PLACEHOLDER", "conversations": [
                {"id": "100", "label": "Example", "allow_reply": "true"},
            ]}))
            with self.assertRaisesRegex(InboxError, "Invalid conversation reply permission"):
                read_config(directory, "discord")
            if os.name == "posix":
                path.chmod(0o644)
                with self.assertRaisesRegex(InboxError, "must be private"):
                    read_config(directory, "discord")
                path.chmod(0o600)
            path.write_text(json.dumps({"token": "PLACEHOLDER", "conversations": [
                {"id": "100", "label": "Example"}, {"id": "100", "label": "Duplicate"},
            ]}))
            with self.assertRaisesRegex(InboxError, "Duplicate"):
                read_config(directory, "discord")


if __name__ == "__main__":
    unittest.main()
