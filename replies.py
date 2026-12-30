"""Ephemeral, confirmation-bound reply preparation and single-attempt dispatch."""

from dataclasses import dataclass
from threading import Lock
from time import monotonic
from uuid import uuid4
import re
import unicodedata

from inbox import InboxError, SendRejected, decimal_id


@dataclass(frozen=True, repr=False)
class Draft:
    id: str
    provider: str
    conversation_id: str
    conversation_label: str
    source_message_id: str
    text: str
    thread_id: str | None
    expires_at: float

    def preview(self):
        return {
            "draft_id": self.id,
            "provider": self.provider,
            "conversation_id": self.conversation_id,
            "conversation_label": self.conversation_label,
            "source_message_id": self.source_message_id,
            "text": self.text,
            "thread_id": self.thread_id,
            "status": "pending_confirmation",
        }


def check_confirmation_text(value, *, multiline=False):
    if any(
        unicodedata.category(char) in {"Cc", "Cf", "Cs", "Zl", "Zp"}
        and not (multiline and char == "\n")
        for char in value
    ):
        raise InboxError("Reply destination or text contains unsupported control characters.")


class Replies:
    def __init__(self, inbox, clock=monotonic):
        self.inbox = inbox
        self.clock = clock
        self.pending = {}
        self.outcomes = {}
        self.lock = Lock()

    def purge(self):
        now = self.clock()
        for key, draft in list(self.pending.items()):
            if draft.expires_at <= now:
                del self.pending[key]
        for key, (expires_at, result) in list(self.outcomes.items()):
            if expires_at <= now and result["status"] != "dispatching":
                del self.outcomes[key]

    def prepare(self, provider, conversation, message_id, text):
        adapter, entry = self.inbox.reply_scope(provider, conversation)
        decimal_id(message_id)
        if not isinstance(text, str) or not text.strip() or len(text) > 2000:
            raise InboxError("Reply text must contain 1 to 2000 characters.")
        check_confirmation_text(entry.label)
        check_confirmation_text(text, multiline=True)
        try:
            if len(text.encode("utf-16-le")) > 4000:
                raise InboxError("Reply text exceeds the supported length.")
        except UnicodeEncodeError:
            raise InboxError("Reply text contains invalid characters.") from None
        if provider == "telegram" and re.search(r"@[A-Za-z0-9_]+|tg://user\?", text, re.IGNORECASE):
            raise InboxError("Telegram mentions are not supported in replies.")
        source = adapter.read(conversation, message_id)
        draft = Draft(
            str(uuid4()), provider, conversation, entry.label, message_id,
            text, source.get("thread_id"), self.clock() + 300,
        )
        with self.lock:
            self.purge()
            if len(self.pending) >= 64 or len(self.outcomes) >= 128:
                raise InboxError("Too many active reply drafts or recent outcomes.")
            self.pending[draft.id] = draft
        return draft.preview()

    def preview(self, draft_id):
        with self.lock:
            self.purge()
            draft = self.pending.get(draft_id)
            if draft is None:
                raise InboxError("Reply draft is not pending. Check its status.")
            return draft.preview()

    def status(self, draft_id):
        with self.lock:
            self.purge()
            if draft_id in self.pending:
                return {"draft_id": draft_id, "status": "pending_confirmation"}
            if draft_id in self.outcomes:
                return self.outcomes[draft_id][1].copy()
            return {"draft_id": draft_id, "status": "unavailable"}

    def dispatch(self, draft_id, confirmed):
        if confirmed is not True:
            return {"draft_id": draft_id, "status": "not_confirmed"}
        with self.lock:
            self.purge()
            if draft_id in self.outcomes:
                return self.outcomes[draft_id][1].copy()
            draft = self.pending.get(draft_id)
            if draft is None:
                raise InboxError("Reply draft is not pending. Check its status.")
            if len(self.outcomes) >= 128:
                raise InboxError("Too many recent reply outcomes.")
            adapter, _ = self.inbox.reply_scope(draft.provider, draft.conversation_id)
            del self.pending[draft_id]
            result = {
                "draft_id": draft_id,
                "provider": draft.provider,
                "conversation_id": draft.conversation_id,
                "source_message_id": draft.source_message_id,
                "status": "dispatching",
            }
            self.outcomes[draft_id] = (self.clock() + 3600, result)
        try:
            message_id = adapter.reply(
                draft.conversation_id, draft.source_message_id, draft.text, draft.thread_id
            )
        except SendRejected:
            completed = {**result, "status": "rejected"}
        except Exception:
            # A lost, malformed or unavailable response cannot prove the send failed.
            completed = {**result, "status": "uncertain"}
        else:
            completed = {**result, "status": "sent", "message_id": message_id}
        with self.lock:
            self.outcomes[draft_id] = (self.clock() + 3600, completed)
        return completed.copy()
