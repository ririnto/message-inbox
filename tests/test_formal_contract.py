from concurrent.futures import ThreadPoolExecutor
from threading import Event
import unittest

from inbox import Conversation, Inbox, InboxError, ProviderConfig, SendUncertain
from replies import Replies
from test_replies import FakeTransport, configured_inbox


class CursorTransport:
    def __init__(self):
        self.calls = []

    def get(self, url, headers=None):
        self.calls.append(url)
        return {"ok": True, "result": []} if "telegram.org" in url else []


class FormalContractTests(unittest.TestCase):
    def test_cursor_scope_rejects_every_other_configured_scope_before_io(self):
        scopes = {
            "discord": ("1", "10", "18446744073709551615"),
            "telegram": ("1", "10", "-1", "-9223372036854775808"),
        }
        transport = CursorTransport()
        inbox = Inbox({
            provider: ProviderConfig(
                "SYNTHETIC", tuple(Conversation(item, "Example") for item in ids)
            )
            for provider, ids in scopes.items()
        }, transport)
        all_scopes = [(provider, item) for provider, ids in scopes.items() for item in ids]
        for provider, conversation in all_scopes:
            for target_provider, target_conversation in all_scopes:
                for suffix in ("1", "18446744073709551615"):
                    cursor = f"{provider}:{conversation}:{suffix}"
                    with self.subTest(cursor=cursor, target=(target_provider, target_conversation)):
                        transport.calls.clear()
                        if (provider, conversation) == (target_provider, target_conversation):
                            self.assertEqual(inbox.list(target_provider, target_conversation, cursor=cursor)["messages"], [])
                            self.assertEqual(len(transport.calls), 1)
                        else:
                            with self.assertRaises(InboxError):
                                inbox.list(target_provider, target_conversation, cursor=cursor)
                            self.assertEqual(transport.calls, [])

    def test_inflight_claim_survives_purge_and_uncertain_result_cannot_resend(self):
        started, release = Event(), Event()
        clock = [0]

        class Transport(FakeTransport):
            def post(self, url, body, headers=None):
                self.posts.append((url, body, headers))
                if len(self.posts) == 1:
                    started.set()
                    if not release.wait(5):
                        raise AssertionError("Dispatch not released")
                raise SendUncertain("Synthetic lost response")

        transport = Transport()
        replies = Replies(configured_inbox(transport), clock=lambda: clock[0])
        draft_id = replies.prepare("discord", "100", "20", "Synthetic reply")["draft_id"]
        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(replies.dispatch, draft_id, True)
            try:
                self.assertTrue(started.wait(5))
                duplicate = executor.submit(replies.dispatch, draft_id, True)
                duplicate_result = duplicate.result(5)
                self.assertEqual(len(transport.posts), 1)
                self.assertEqual(duplicate_result["status"], "dispatching")
                clock[0] = 3601
                self.assertEqual(replies.status(draft_id)["status"], "dispatching")
                duplicate = executor.submit(replies.dispatch, draft_id, True)
                self.assertEqual(duplicate.result(5)["status"], "dispatching")
                self.assertEqual(len(transport.posts), 1)
            finally:
                release.set()
            self.assertEqual(first.result(5)["status"], "uncertain")
        self.assertEqual(replies.dispatch(draft_id, True)["status"], "uncertain")
        clock[0] = 7202
        self.assertEqual(replies.status(draft_id)["status"], "unavailable")
        with self.assertRaises(InboxError):
            replies.dispatch(draft_id, True)
        self.assertEqual(len(transport.posts), 1)


if __name__ == "__main__":
    unittest.main()
