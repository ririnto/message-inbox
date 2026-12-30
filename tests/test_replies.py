from concurrent.futures import ThreadPoolExecutor
from threading import Event, Thread
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import unittest

from inbox import Conversation, HttpTransport, Inbox, InboxError, ProviderConfig, SendRejected, SendUncertain
from replies import Replies


def discord_source():
    return {
        "id": "20", "channel_id": "100", "author": {"username": "Example"},
        "timestamp": "2026-01-01T12:00:00Z", "content": "Synthetic original",
    }


def telegram_source():
    return {"ok": True, "result": [
        {"update_id": 1, "message": {
            "message_id": 20, "message_thread_id": 9, "chat": {"id": -100},
            "date": 1767268800, "from": {"first_name": "Example"}, "text": "Synthetic original",
        }}
    ]}


class FakeTransport:
    def __init__(self, response=None, blocked=None):
        self.response = response
        self.blocked = blocked
        self.reads = []
        self.posts = []

    def get(self, url, headers=None):
        self.reads.append((url, headers))
        return telegram_source() if "api.telegram.org" in url else discord_source()

    def post(self, url, body, headers=None):
        self.posts.append((url, body, headers))
        if self.blocked is not None:
            started, release = self.blocked
            started.set()
            if not release.wait(5):
                raise AssertionError("Test did not release the dispatch")
        if isinstance(self.response, Exception):
            raise self.response
        if self.response is not None:
            return self.response
        if "api.telegram.org" in url:
            return {"ok": True, "result": {
                "chat": {"id": -100}, "message_id": 21, "message_thread_id": 9,
                "reply_to_message": {"message_id": 20},
            }}
        return {"id": "21", "channel_id": "100", "message_reference": {"message_id": "20"}}


def configured_inbox(transport, reply=True, label="Example"):
    return Inbox({
        "discord": ProviderConfig("PLACEHOLDER_DISCORD", (Conversation("100", label, reply),)),
        "telegram": ProviderConfig("PLACEHOLDER_TELEGRAM", (Conversation("-100", label, reply),)),
    }, transport)


class RepliesTests(unittest.TestCase):
    def test_read_only_or_unlisted_conversation_prevents_even_preparation_io(self):
        transport = FakeTransport()
        replies = Replies(configured_inbox(transport, reply=False))
        with self.assertRaisesRegex(InboxError, "not enabled"):
            replies.prepare("discord", "100", "20", "Synthetic response")
        with self.assertRaisesRegex(InboxError, "not allowlisted"):
            replies.prepare("telegram", "-999", "20", "Synthetic response")
        self.assertEqual(transport.reads, [])
        self.assertEqual(transport.posts, [])

    def test_discord_prepare_decline_confirm_and_duplicate_send(self):
        transport = FakeTransport()
        replies = Replies(configured_inbox(transport))
        draft = replies.prepare("discord", "100", "20", "Synthetic response @everyone")
        self.assertEqual(draft["status"], "pending_confirmation")
        self.assertEqual(draft["source_message_id"], "20")
        draft_id = draft["draft_id"]
        self.assertEqual(replies.dispatch(draft_id, False)["status"], "not_confirmed")
        self.assertEqual(transport.posts, [])
        result = replies.dispatch(draft_id, True)
        self.assertEqual(result["status"], "sent")
        self.assertEqual(result["message_id"], "21")
        self.assertEqual(replies.dispatch(draft_id, True), result)
        self.assertEqual(replies.status(draft_id), result)
        self.assertNotIn("text", result)
        with self.assertRaisesRegex(InboxError, "not pending"):
            replies.preview(draft_id)
        self.assertEqual(transport.posts, [
            ("https://discord.com/api/v10/channels/100/messages", {
                "content": "Synthetic response @everyone",
                "message_reference": {"message_id": "20", "fail_if_not_exists": True},
                "allowed_mentions": {"parse": [], "replied_user": False},
            }, {"Authorization": "Bot PLACEHOLDER_DISCORD"})
        ])

    def test_telegram_replies_to_same_topic_and_never_falls_back_to_new_message(self):
        transport = FakeTransport()
        replies = Replies(configured_inbox(transport))
        draft = replies.prepare("telegram", "-100", "20", "Synthetic response")
        self.assertEqual(draft["thread_id"], "9")
        result = replies.dispatch(draft["draft_id"], True)
        self.assertEqual(result["status"], "sent")
        self.assertEqual(transport.posts, [
            ("https://api.telegram.org/botPLACEHOLDER_TELEGRAM/sendMessage", {
                "chat_id": -100, "text": "Synthetic response", "message_thread_id": 9,
                "reply_parameters": {"message_id": 20, "allow_sending_without_reply": False},
            }, None)
        ])

    def test_invalid_telegram_mentions_and_empty_text_do_not_contact_provider(self):
        transport = FakeTransport()
        replies = Replies(configured_inbox(transport))
        for text in (" ", "Hello @example", "한글@example", "Hello@example", "tg://user?id=123", "😀" * 2000):
            with self.assertRaises(InboxError):
                replies.prepare("telegram", "-100", "20", text)
        self.assertEqual(transport.reads, [])
        self.assertEqual(transport.posts, [])

    def test_uncertain_and_rejected_outcomes_do_not_retry(self):
        for response, expected in (
            (SendUncertain("Synthetic timeout"), "uncertain"),
            (SendRejected("Synthetic rejected"), "rejected"),
            ({"id": "21", "channel_id": "999", "message_reference": {"message_id": "20"}}, "uncertain"),
            ({"id": "21", "channel_id": "100"}, "uncertain"),
        ):
            with self.subTest(expected=expected):
                transport = FakeTransport(response)
                replies = Replies(configured_inbox(transport))
                draft_id = replies.prepare("discord", "100", "20", "Synthetic response")["draft_id"]
                result = replies.dispatch(draft_id, True)
                self.assertEqual(result["status"], expected)
                self.assertEqual(replies.dispatch(draft_id, True), result)
                self.assertEqual(len(transport.posts), 1)

    def test_http_post_outcomes_never_redirect_or_retry(self):
        for code, payload, expected in (
            (400, b"synthetic rejection", SendRejected),
            (503, b"synthetic unavailable", SendUncertain),
            (302, b"synthetic redirect", SendUncertain),
            (200, b"not-json", SendUncertain),
        ):
            with self.subTest(code=code):
                calls = []

                class Handler(BaseHTTPRequestHandler):
                    def do_POST(self):
                        body = self.rfile.read(int(self.headers["Content-Length"]))
                        calls.append((self.path, body))
                        self.send_response(code)
                        if code == 302:
                            self.send_header("Location", "/other")
                        self.end_headers()
                        self.wfile.write(payload)

                    def log_message(self, format, *args):
                        pass

                with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
                    thread = Thread(target=server.serve_forever, daemon=True)
                    thread.start()
                    try:
                        with self.assertRaises(expected):
                            HttpTransport().post(
                                f"http://127.0.0.1:{server.server_port}/reply",
                                {"text": "Synthetic reply"},
                            )
                    finally:
                        server.shutdown()
                        thread.join()
                self.assertEqual(calls, [("/reply", b'{"text": "Synthetic reply"}')])

    def test_expired_draft_never_sends(self):
        transport = FakeTransport()
        clock = [0]
        replies = Replies(configured_inbox(transport), clock=lambda: clock[0])
        draft_id = replies.prepare("discord", "100", "20", "Synthetic response")["draft_id"]
        clock[0] = 301
        self.assertEqual(replies.status(draft_id)["status"], "unavailable")
        with self.assertRaises(InboxError):
            replies.dispatch(draft_id, True)
        self.assertEqual(transport.posts, [])

    def test_concurrent_confirmations_claim_one_dispatch(self):
        started, release = Event(), Event()
        transport = FakeTransport(blocked=(started, release))
        replies = Replies(configured_inbox(transport))
        draft_id = replies.prepare("discord", "100", "20", "Synthetic response")["draft_id"]
        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(replies.dispatch, draft_id, True)
            try:
                self.assertTrue(started.wait(5))
                second = executor.submit(replies.dispatch, draft_id, True)
                self.assertEqual(second.result(timeout=5)["status"], "dispatching")
                self.assertEqual(len(transport.posts), 1)
            finally:
                release.set()
            self.assertEqual(first.result(timeout=5)["status"], "sent")


if __name__ == "__main__":
    unittest.main()
