"""Scoped provider adapters; only normalized records leave this module."""

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from http.client import HTTPException
import json
import os
import re
import stat
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener


class InboxError(Exception):
    """A safe error suitable for displaying to the inbox user."""


class SendRejected(InboxError):
    """The provider explicitly rejected the send."""


class SendUncertain(InboxError):
    """The request may have been accepted; do not resend it automatically."""


def decimal_id(value, signed=False):
    pattern = r"-?[1-9][0-9]{0,19}" if signed else r"[1-9][0-9]{0,19}"
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise InboxError("Invalid identifier.")
    number = int(value)
    if (signed and not -(2**63) <= number < 2**63) or (not signed and number >= 2**64):
        raise InboxError("Invalid identifier.")
    return value


def integer_id(value, signed=False):
    if type(value) is not int:
        raise InboxError("Invalid provider response.")
    return decimal_id(str(value), signed=signed)


@dataclass(frozen=True)
class Conversation:
    id: str
    label: str
    allow_reply: bool = False


@dataclass(frozen=True, repr=False)
class ProviderConfig:
    token: str
    conversations: tuple[Conversation, ...]


def read_config(data_dir: Path, provider: str):
    path = data_dir / f"{provider}.json"
    try:
        if not path.exists() and not path.is_symlink():
            return None
        if path.is_symlink() or not path.is_file():
            raise InboxError("Provider configuration must be a regular file.")
        with path.open("r", encoding="utf-8") as stream:
            metadata = os.fstat(stream.fileno())
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 64 * 1024:
                raise InboxError("Provider configuration must be a small regular file.")
            if os.name == "posix" and stat.S_IMODE(metadata.st_mode) & 0o077:
                raise InboxError("Provider configuration must be private (mode 0600).")
            raw = json.load(stream)
        if not isinstance(raw, dict) or set(raw) != {"token", "conversations"}:
            raise InboxError("Invalid provider configuration.")
        token, conversations = raw["token"], raw["conversations"]
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9._:-]+", token):
            raise InboxError("Invalid provider credential.")
        if not isinstance(conversations, list) or len(conversations) > 100:
            raise InboxError("Invalid conversation allowlist.")
        entries = []
        for item in conversations:
            if not isinstance(item, dict) or set(item) not in ({"id", "label"}, {"id", "label", "allow_reply"}):
                raise InboxError("Invalid conversation allowlist.")
            label = item["label"]
            if not isinstance(label, str) or not 1 <= len(label) <= 100:
                raise InboxError("Invalid conversation label.")
            allow_reply = item.get("allow_reply", False)
            if type(allow_reply) is not bool:
                raise InboxError("Invalid conversation reply permission.")
            entries.append(Conversation(decimal_id(item["id"], provider == "telegram"), label, allow_reply))
        if len({entry.id for entry in entries}) != len(entries):
            raise InboxError("Duplicate conversation identifiers.")
        return ProviderConfig(token, tuple(entries))
    except (OSError, UnicodeError, ValueError, TypeError, RecursionError):
        raise InboxError("Provider configuration could not be read.") from None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class HttpTransport:
    """Only fixed provider origins are supplied by adapters; never follow redirects."""

    def __init__(self):
        self.opener = build_opener(NoRedirect())

    def get(self, url, headers=None):
        try:
            request = Request(url, headers=headers or {}, method="GET")
            with self.opener.open(request, timeout=15) as response:
                payload = response.read(4 * 1024 * 1024 + 1)
                if len(payload) > 4 * 1024 * 1024:
                    raise InboxError("Provider response exceeds the size limit.")
                return json.loads(payload)
        except HTTPError as exc:
            exc.close()
            raise InboxError(f"Provider request failed (HTTP {exc.code}).") from None
        except (URLError, TimeoutError, OSError, HTTPException, UnicodeError, ValueError, RecursionError):
            raise InboxError("Provider request failed.") from None


    def post(self, url, body, headers=None):
        try:
            request = Request(
                url,
                data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json", **(headers or {})},
                method="POST",
            )
            with self.opener.open(request, timeout=15) as response:
                payload = response.read(4 * 1024 * 1024 + 1)
                if len(payload) > 4 * 1024 * 1024:
                    raise SendUncertain("Provider response exceeds the size limit.")
                return json.loads(payload)
        except HTTPError as exc:
            exc.close()
            if exc.code in {400, 401, 403, 404, 429}:
                raise SendRejected(f"Provider rejected the reply (HTTP {exc.code}).") from None
            raise SendUncertain("The reply outcome is uncertain.") from None
        except (URLError, TimeoutError, OSError, HTTPException, UnicodeError, ValueError, RecursionError):
            raise SendUncertain("The reply outcome is uncertain.") from None


def object_value(value):
    if not isinstance(value, dict):
        raise InboxError("Invalid provider response.")
    return value


def list_value(value):
    if not isinstance(value, list):
        raise InboxError("Invalid provider response.")
    return value


def text_value(value):
    return value if isinstance(value, str) else ""


def normalized(provider, conversation, message_id, sender, text, timestamp):
    return {
        "provider": provider,
        "conversation_id": conversation,
        "message_id": message_id,
        "sender": sender,
        "text": text,
        "timestamp": timestamp,
    }


class Discord:
    name = "discord"
    coverage = "channel-history"

    def __init__(self, config, transport):
        self.config = config
        self.transport = transport

    def request(self, path):
        return self.transport.get(
            f"https://discord.com/api/v10/{path}",
            {"Authorization": f"Bot {self.config.token}"},
        )

    def parse(self, raw, conversation):
        source = object_value(raw)
        if source.get("channel_id") != conversation:
            raise InboxError("Provider response does not match the conversation.")
        author = object_value(source.get("author"))
        return normalized(
            self.name,
            conversation,
            decimal_id(source.get("id")),
            text_value(author.get("global_name")) or text_value(author.get("username")),
            text_value(source.get("content")),
            text_value(source.get("timestamp")),
        )

    def page(self, conversation, limit, before):
        query = {"limit": limit}
        if before is not None:
            query["before"] = decimal_id(before)
        source = list_value(self.request(f"channels/{conversation}/messages?{urlencode(query)}"))
        records = [self.parse(item, conversation) for item in source]
        if len(records) > limit or any(
            int(left["message_id"]) <= int(right["message_id"])
            for left, right in zip(records, records[1:])
        ):
            raise InboxError("Invalid provider page.")
        if before is not None and any(int(record["message_id"]) >= int(before) for record in records):
            raise InboxError("Invalid provider page.")
        cursor = records[-1]["message_id"] if len(records) == limit else None
        return records, cursor, False

    def read(self, conversation, message_id):
        record = self.parse(self.request(f"channels/{conversation}/messages/{decimal_id(message_id)}"), conversation)
        if record["message_id"] != message_id:
            raise InboxError("Provider response does not match the message.")
        return record


    def reply(self, conversation, message_id, text, thread_id=None):
        response = object_value(self.transport.post(
            f"https://discord.com/api/v10/channels/{conversation}/messages",
            {
                "content": text,
                "message_reference": {"message_id": message_id, "fail_if_not_exists": True},
                "allowed_mentions": {"parse": [], "replied_user": False},
            },
            {"Authorization": f"Bot {self.config.token}"},
        ))
        reference = object_value(response.get("message_reference"))
        if response.get("channel_id") != conversation or reference.get("message_id") != message_id:
            raise SendUncertain("The reply outcome is uncertain.")
        return decimal_id(response.get("id"))


class Telegram:
    name = "telegram"
    coverage = "pending-bot-updates"

    def __init__(self, config, transport):
        self.config = config
        self.transport = transport

    def pending(self, conversation):
        # Do not supply an offset or allowed_updates: they change Telegram's queue.
        result = object_value(self.transport.get(
            f"https://api.telegram.org/bot{self.config.token}/getUpdates?timeout=0&limit=100"
        ))
        if result.get("ok") is not True:
            raise InboxError("Telegram could not return pending updates.")
        updates = list_value(result.get("result"))
        if len(updates) > 100:
            raise InboxError("Invalid provider page.")
        records = {}
        for update in updates:
            update = object_value(update)
            source = next((update[k] for k in ("message", "channel_post", "edited_message", "edited_channel_post")
                           if k in update), None)
            if source is None:
                continue
            source = object_value(source)
            chat = object_value(source.get("chat"))
            if integer_id(chat.get("id"), signed=True) != conversation:
                continue
            message_id = integer_id(source.get("message_id"))
            author = object_value(source.get("from") or source.get("sender_chat") or {})
            date = source.get("date")
            if type(date) is not int:
                raise InboxError("Invalid provider response.")
            try:
                timestamp = datetime.fromtimestamp(date, timezone.utc).isoformat()
            except (ValueError, OverflowError, OSError):
                raise InboxError("Invalid provider response.") from None
            record = normalized(
                self.name, conversation, message_id,
                text_value(author.get("username")) or text_value(author.get("first_name")) or text_value(author.get("title")),
                text_value(source.get("text")) or text_value(source.get("caption")),
                timestamp,
            )
            if source.get("message_thread_id") is not None:
                record["thread_id"] = integer_id(source["message_thread_id"])
            records[message_id] = record
        return sorted(records.values(), key=lambda row: int(row["message_id"]), reverse=True), len(updates) == 100

    def page(self, conversation, limit, before):
        records, truncated = self.pending(conversation)
        if before is not None:
            cursor = int(decimal_id(before))
            records = [record for record in records if int(record["message_id"]) < cursor]
        selected = records[:limit]
        cursor = selected[-1]["message_id"] if len(records) > limit else None
        return selected, cursor, truncated

    def read(self, conversation, message_id):
        decimal_id(message_id)
        records, _ = self.pending(conversation)
        for record in records:
            if record["message_id"] == message_id:
                return record
        raise InboxError("Message is not present in the pending bot updates.")


    def reply(self, conversation, message_id, text, thread_id=None):
        body = {
            "chat_id": int(conversation),
            "text": text,
            "reply_parameters": {"message_id": int(message_id), "allow_sending_without_reply": False},
        }
        if thread_id is not None:
            body["message_thread_id"] = int(thread_id)
        response = object_value(self.transport.post(
            f"https://api.telegram.org/bot{self.config.token}/sendMessage", body
        ))
        if response.get("ok") is False and response.get("error_code") in {400, 401, 403, 404, 429}:
            raise SendRejected("Telegram rejected the reply.")
        if response.get("ok") is not True:
            raise SendUncertain("The reply outcome is uncertain.")
        result = object_value(response.get("result"))
        chat = object_value(result.get("chat"))
        reference = object_value(result.get("reply_to_message"))
        if integer_id(chat.get("id"), signed=True) != conversation or integer_id(reference.get("message_id")) != message_id:
            raise SendUncertain("The reply outcome is uncertain.")
        if thread_id is not None and integer_id(result.get("message_thread_id")) != thread_id:
            raise SendUncertain("The reply outcome is uncertain.")
        return integer_id(result.get("message_id"))


class Inbox:
    def __init__(self, configs, transport, failures=None):
        self.failures = failures or {}
        self.adapters = {}
        for provider in (Discord, Telegram):
            config = configs.get(provider.name)
            if config is not None:
                self.adapters[provider.name] = provider(config, transport)

    @classmethod
    def from_directory(cls, data_dir, transport):
        configs, failures = {}, {}
        for provider in ("discord", "telegram"):
            try:
                configs[provider] = read_config(data_dir, provider)
            except InboxError as exc:
                failures[provider] = str(exc)
        return cls(configs, transport, failures)

    def providers(self):
        results = []
        for provider in ("discord", "telegram"):
            if provider in self.adapters:
                results.append({
                    "provider": provider,
                    "status": "configured",
                    "conversations": len(self.adapters[provider].config.conversations),
                })
            elif provider in self.failures:
                results.append({"provider": provider, "status": "invalid", "reason": self.failures[provider]})
            else:
                results.append({"provider": provider, "status": "unconfigured"})
        return results

    def conversations(self):
        return [
            {"provider": name, "coverage": adapter.coverage, "conversation_id": entry.id, "label": entry.label, "allow_reply": entry.allow_reply}
            for name, adapter in self.adapters.items()
            for entry in adapter.config.conversations
        ]

    def scope(self, provider, conversation):
        adapter = self.adapters.get(provider)
        if adapter is None:
            if provider in self.failures:
                raise InboxError("Provider configuration is invalid. Review provider status.")
            raise InboxError("Provider is not configured.")
        decimal_id(conversation, provider == "telegram")
        if conversation not in {entry.id for entry in adapter.config.conversations}:
            raise InboxError("Conversation is not allowlisted.")
        return adapter

    def reply_scope(self, provider, conversation):
        adapter = self.scope(provider, conversation)
        entry = next(row for row in adapter.config.conversations if row.id == conversation)
        if not entry.allow_reply:
            raise InboxError("Replies are not enabled for this conversation.")
        return adapter, entry

    def list(self, provider, conversation, limit=20, cursor=None, query=None):
        adapter = self.scope(provider, conversation)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise InboxError("Limit must be between 1 and 100.")
        if query is not None and (not isinstance(query, str) or not 1 <= len(query) <= 200):
            raise InboxError("Search query must contain 1 to 200 characters.")
        before = None
        if cursor is not None:
            prefix = f"{provider}:{conversation}:"
            if not isinstance(cursor, str) or not cursor.startswith(prefix):
                raise InboxError("Cursor belongs to a different provider or conversation.")
            before = decimal_id(cursor[len(prefix):])
        records, next_before, truncated = adapter.page(conversation, limit, before)
        scanned = len(records)
        if query is not None:
            records = [entry for entry in records if query.casefold() in entry["text"].casefold()]
        return {
            "provider": provider,
            "conversation_id": conversation,
            "coverage": adapter.coverage,
            "messages": records,
            "scanned": scanned,
            "next_cursor": f"{provider}:{conversation}:{next_before}" if next_before is not None else None,
            "pending_queue_limit_reached": truncated,
        }

    def read(self, provider, conversation, message_id):
        return self.scope(provider, conversation).read(conversation, message_id)
