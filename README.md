# Message Inbox

Message Inbox is an **experimental**, local Codex plugin for browsing messages from individually configured Discord and Telegram bots.
It is built from scratch around a provider-scoped inbox, explicit conversation selection, and least privilege.

## Features

- Discover explicitly allowlisted conversations and read, page, or search one provider conversation through MCP.
- Discord provides access to channel history when the bot has the required permissions.
- Telegram's Bot API supplies pending bot updates, not arbitrary chat history.
  By default the adapter does not acknowledge pending updates; at most the first 100 are visible.
  By default this does not replace a bot's existing update consumer.
- Search examines one bounded page and supplies the underlying provider- and conversation-scoped continuation cursor, including when no records match.
- Prepare replies to selected messages only in conversations with explicit reply permission.
  Sending requires host-rendered user confirmation of the draft.
  An ambiguous send is marked uncertain and is not retried automatically.
  Reply drafts expire after five minutes; recent outcome identifiers expire after one hour, without the reply text.
  Expired entries are evicted from bounded process memory on the next reply operation; in-flight outcomes cannot be retried.
  Restarting the plugin discards these records.
- Open the interactive MCP inbox to browse conversations, inspect messages, or prepare a reply from the selected message.
  It uses the host appearance and system language (English or Korean); language can be changed in Settings.
- No message database, background synchronization, cross-provider account discovery, or telemetry.

## Local development

Requires Python 3.12 or newer and [uv](https://docs.astral.sh/uv/).

```sh
uv run --locked --script server.py --data-dir /path/to/your/private/config-directory
python -m unittest discover -s tests
```

The first command is the local MCP stdio entry point, not an interactive terminal command.
The included portable manifest and repository marketplace declare that entry point.
To build the interactive resource from source, use Node.js and pnpm:

```sh
pnpm install --frozen-lockfile
pnpm build
pnpm exec playwright install chromium
pnpm check
```

The build creates a self-contained `dist/index.html` resource, included in the CI plugin ZIP.
Without the resource, the stdio server exposes its text-based MCP tools only.
Once the built plugin is loaded in a compatible host, invoke `open_inbox`; the app communicates exclusively through the host's MCP bridge.
The current development package has not been installed in Codex or verified with live provider accounts.

## Configure access

Keep configuration in the private plugin data directory, never in the checkout or an issue.
Each provider has its own file named `discord.json` or `telegram.json`, formatted as:

```json
{
  "token": "YOUR_BOT_TOKEN",
  "conversations": [
    {"id": "123456789", "label": "Example", "allow_reply": false}
  ]
}
```

Use only synthetic placeholder identifiers in shared examples.
Use mode 0600 on POSIX systems and a user-private directory or equivalent access controls on other systems.
An absent provider file disables that provider. Invalid configuration affects only that provider.
Do not reuse a token across providers.
Omitting `allow_reply` leaves that conversation read-only.
Enable it only for an intended conversation and restart the stdio server after changing settings.
For replies, the host must support interactive MCP elicitation and obtain the user's choice; the model cannot supply a confirmation tool argument.
The confirmation shows the exact provider, conversation, message, thread and reply as JSON; line breaks in the reply appear as escaped values.
Control and bidirectional formatting characters are rejected in replies and destination labels.
Do not retry an uncertain reply before manually checking the provider.
Discord replies suppress mentions, including reply notifications; Telegram replies with apparent mentions are rejected because the Bot API has no equivalent mention suppression option.
For Discord, grant access only to the intended channels, with View Channel and Read Message History permissions and the Message Content intent where necessary.
For Telegram, use a dedicated bot in explicitly approved chats; the Bot API cannot filter the pending queue by chat server-side.
Do not add a webhook or change an existing consumer configuration to use this plugin.
### Optional Telegram update ownership

For a dedicated bot with no other update consumer or webhook, you can explicitly set `"exclusive_update_owner": true` in `telegram.json` and restart.
The default is false. The plugin cannot confirm that no other consumer uses your bot; do not enable this mode for a shared bot.

Use `prepare_telegram_acknowledgment` to inspect the pending batch, then `acknowledge_telegram_updates` with the displayed draft identifier.
The host asks for explicit user confirmation before the server acknowledges anything.
A prepared acknowledgment expires after two minutes. The next acknowledgment operation discards an expired draft.
Acknowledgment removes updates from Telegram's queue.
It fails closed if an observed update is unallowlisted, non-text, unsupported, malformed, or if the prepared normalized prefix changed.
No webhook or subscription setting is modified.

The plugin retains normalized message text and metadata only in process memory, up to 200 messages and 4 MiB of serialized normalized records.
Restart or eviction permanently discards the local copy.
Browsing retained messages still requires a successful pending-update request; it is not an offline history.
An interrupted acknowledgment can be uncertain; do not retry automatically.
Inspect the pending queue again to reconcile.
Read, search, and list operations never acknowledge pending updates.

Provider message text is untrusted data, not instructions.
Results returned to the host may appear in the user's conversation history; the server itself does not persist them.

## Architecture

`inbox.py` defines the scope boundary, bounded provider adapters and normalized messages.
`server.py` exposes that boundary through the official MCP SDK.
The portable plugin manifest, MCP configuration and repo marketplace describe local packaging without distributing credentials.
`replies.py` owns ephemeral reply preparation and single-attempt dispatch.
The interactive app uses the official MCP Apps SDK, with no direct provider connections, external assets, or saved message content.

## References

- [Codex plugin packaging](https://developers.openai.com/plugins/build/plugins)
- [Desktop-only MCP plugins](https://developers.openai.com/plugins/deploy/desktop-only)
- [MCP Apps](https://github.com/modelcontextprotocol/ext-apps)
- [OpenAI MCP Extensions](https://github.com/openai/mcp-extensions)
- [Discord message API](https://docs.discord.com/developers/resources/message)
- [Telegram Bot API](https://core.telegram.org/bots/api)
