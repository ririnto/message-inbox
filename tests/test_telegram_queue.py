from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit, parse_qs
import json
import unittest

from inbox import Conversation, HttpTransport, Inbox, InboxError, ProviderConfig, read_config


def update(update_id, message_id, chat=-100, text="Synthetic text"):
    return {
        "update_id": update_id,
        "message": {
            "message_id": message_id,
            "chat": {"id": chat}, "date": 1767268800,
            "from": {"first_name": "Example"}, "text": text,
        },
    }


class QueueTransport:
    def __init__(self, updates, interrupted=False):
        self.updates = list(updates)
        self.offsets = []
        self.interrupted = interrupted

    def get(self, url, headers=None):
        query = parse_qs(urlsplit(url).query)
        assert query.get("limit") == ["100"] and query.get("timeout") == ["0"]
        assert "allowed_updates" not in query and "offset" not in query
        self.offsets.append(None)
        return {"ok": True, "result": self.updates[:100]}

    def post(self, url, body, headers=None):
        assert urlsplit(url).path.endswith("/getUpdates") and not urlsplit(url).query
        assert set(body) == {"limit", "timeout", "offset"}
        assert body["limit"] == 100 and body["timeout"] == 0 and type(body["offset"]) is int
        offset = body["offset"]
        self.offsets.append(offset)
        self.updates = [entry for entry in self.updates if entry["update_id"] >= offset]
        if self.interrupted:
            raise InboxError("Synthetic interrupted response.")
        return {"ok": True, "result": self.updates[:100]}


def owned_inbox(transport, enabled=True):
    config = ProviderConfig("SYNTHETIC_NOT_A_TOKEN", (Conversation("-100", "Example"),), enabled)
    return Inbox({"telegram": config}, transport)


class TelegramQueueTests(unittest.TestCase):
    def test_config_requires_explicit_telegram_only_boolean_owner(self):
        with TemporaryDirectory() as folder:
            for name, mode, accepted in (("telegram", True, True), ("telegram", "yes", False), ("discord", True, False)):
                path = Path(folder) / f"{name}.json"
                raw = {"token": "SYNTHETIC_NOT_A_TOKEN", "conversations": [],
                       "exclusive_update_owner": mode}
                path.write_text(json.dumps(raw))
                path.chmod(0o600)
                if accepted:
                    self.assertTrue(read_config(Path(folder), name).exclusive_update_owner)
                else:
                    with self.assertRaises(InboxError):
                        read_config(Path(folder), name)

    def test_default_never_acknowledges_and_no_owner_access(self):
        transport = QueueTransport([update(1, 20)])
        inbox = owned_inbox(transport, False)
        self.assertEqual(inbox.list("telegram", "-100")["messages"][0]["message_id"], "20")
        with self.assertRaisesRegex(InboxError, "ownership"):
            inbox.telegram_owner()
        self.assertEqual(transport.offsets, [None])

    def test_confirmed_prefix_is_retained_deduplicated_and_not_replayed(self):
        transport = QueueTransport([update(3, 20, text="Original"), update(4, 20, text="Edited")])
        inbox = owned_inbox(transport)
        owner = inbox.telegram_owner()
        draft = owner.prepare_ack()
        self.assertEqual(draft["count"], 2)
        self.assertEqual(owner.acknowledge(draft["draft_id"], False)["status"], "not_confirmed")
        self.assertEqual(transport.offsets, [None])
        transport.updates.append(update(5, 21))
        result = owner.acknowledge(draft["draft_id"], True)
        self.assertEqual(result["status"], "acknowledged")
        self.assertEqual(transport.offsets, [None, None, 5])
        self.assertEqual(inbox.read("telegram", "-100", "20")["text"], "Edited")
        self.assertEqual([row["message_id"] for row in inbox.list("telegram", "-100")["messages"]], ["21", "20"])
        with self.assertRaises(InboxError):
            owner.acknowledge(draft["draft_id"], True)
        self.assertEqual(transport.offsets.count(5), 1)

    def test_unallowlisted_unsupported_or_malformed_batch_never_acknowledged(self):
        for malformed in (
            update(2, 21, chat=-999), {"update_id": 2, "callback_query": {}},
            {"update_id": 2, "message": {"chat": {"id": -100}, "photo": []}},
            update(1, 21),
        ):
            with self.subTest(malformed=malformed):
                transport = QueueTransport([update(1, 20), malformed])
                with self.assertRaises(InboxError):
                    owned_inbox(transport).telegram_owner().prepare_ack()
                self.assertEqual(transport.offsets, [None])

    def test_changed_prefix_or_expired_draft_never_acknowledged(self):
        transport = QueueTransport([update(1, 20)])
        owner = owned_inbox(transport).telegram_owner()
        draft = owner.prepare_ack()
        transport.updates[0] = update(1, 20, text="Changed")
        with self.assertRaisesRegex(InboxError, "changed"):
            owner.acknowledge(draft["draft_id"], True)
        clock = [0]
        owner.clock = lambda: clock[0]
        draft = owner.prepare_ack()
        clock[0] = 121
        with self.assertRaisesRegex(InboxError, "not pending"):
            owner.acknowledge(draft["draft_id"], True)
        self.assertTrue(all(offset is None for offset in transport.offsets))

    def test_interrupted_ack_is_uncertain_and_new_inspection_does_not_replay(self):
        transport = QueueTransport([update(1, 20)], True)
        inbox = owned_inbox(transport)
        owner = inbox.telegram_owner()
        draft = owner.prepare_ack()
        self.assertEqual(owner.acknowledge(draft["draft_id"], True)["status"], "uncertain")
        with self.assertRaises(InboxError):
            owner.acknowledge(draft["draft_id"], True)
        self.assertEqual(owner.prepare_ack()["status"], "empty")
        self.assertEqual(inbox.read("telegram", "-100", "20")["text"], "Synthetic text")
        self.assertEqual(transport.offsets.count(2), 1)
        # A fresh process does not retain previously acknowledged message contents.
        restarted = owned_inbox(transport)
        with self.assertRaises(InboxError):
            restarted.read("telegram", "-100", "20")

    def test_acknowledgment_uses_real_post_json_and_reads_use_offset_free_get(self):
        calls = []
        pending = [update(11, 20)]

        class Handler(BaseHTTPRequestHandler):
            def respond(self):
                body = json.dumps({"ok": True, "result": pending}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                calls.append(("GET", self.path, None))
                self.respond()

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append(("POST", self.path, body))
                pending[:] = [entry for entry in pending if entry["update_id"] >= body["offset"]]
                self.respond()

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()

            class LocalTransport(HttpTransport):
                def local(self, url):
                    target = urlsplit(url)
                    path = target.path.rsplit("/", 1)[-1]
                    return f"http://127.0.0.1:{server.server_port}/{path}" + (f"?{target.query}" if target.query else "")

                def get(self, url, headers=None):
                    return super().get(self.local(url), headers)

                def post(self, url, body, headers=None):
                    return super().post(self.local(url), body, headers)

            try:
                owner = owned_inbox(LocalTransport()).telegram_owner()
                draft = owner.prepare_ack()
                assert owner.acknowledge(draft["draft_id"], True)["status"] == "acknowledged"
            finally:
                server.shutdown()
                thread.join()

        self.assertEqual(calls, [
            ("GET", "/getUpdates?timeout=0&limit=100", None),
            ("GET", "/getUpdates?timeout=0&limit=100", None),
            ("POST", "/getUpdates", {"timeout": 0, "limit": 100, "offset": 12}),
        ])

    def test_session_retention_is_bounded_and_recent_messages_remain(self):
        transport = QueueTransport([])
        inbox = owned_inbox(transport)
        owner = inbox.telegram_owner()
        for start in (1, 101, 201):
            transport.updates = [update(index, index) for index in range(start, start + 100)]
            draft = owner.prepare_ack()
            result = owner.acknowledge(draft["draft_id"], True)
            self.assertLessEqual(result["retained_messages"], 200)
        self.assertEqual(inbox.read("telegram", "-100", "300")["message_id"], "300")
        with self.assertRaises(InboxError):
            inbox.read("telegram", "-100", "100")


if __name__ == "__main__":
    unittest.main()
