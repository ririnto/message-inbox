# Message Inbox

Message Inbox is an **experimental**, local Codex plugin for browsing messages from individually configured Discord and Telegram bots.
It is built from scratch around a provider-scoped inbox, explicit conversation selection, and least privilege.

## Current foundation

- Discover explicitly allowlisted conversations and read, page, or search one provider conversation through MCP.
- Discord provides access to channel history when the bot has the required permissions.
- Telegram's Bot API only supplies pending bot updates, not arbitrary chat history.
  The adapter does not acknowledge or discard pending updates; at most the first 100 are visible.
  This intentionally does not replace a bot's existing update consumer.
- Search examines one bounded page and supplies the underlying provider- and conversation-scoped continuation cursor, including when no records match.
- No send or reply tool is available yet.
  Planned replies will require a deliberate target and confirmation; an ambiguous send will not be retried automatically.
- No message database, hidden synchronization, cross-provider account discovery, or telemetry.

## Local development

Requires Python 3.12 or newer and [uv](https://docs.astral.sh/uv/).

```sh
uv run --locked --script server.py --data-dir /path/to/your/private/config-directory
python -m unittest discover -s tests
```

The first command is the local MCP stdio entry point, not an interactive terminal command.
The included portable manifest and repository marketplace declare that entry point.
The current development package has not been installed in Codex or verified with live provider accounts.

## Configure access

Keep configuration in the private plugin data directory, never in the checkout or an issue.
Each provider has its own file named `discord.json` or `telegram.json`, formatted as:

```json
{
  "token": "YOUR_BOT_TOKEN",
  "conversations": [
    {"id": "123456789", "label": "Example"}
  ]
}
```

Use only synthetic placeholder identifiers in shared examples.
Use mode 0600 on POSIX systems and a user-private directory or equivalent access controls on other systems.
An absent provider file disables that provider. Invalid configuration affects only that provider.
Do not reuse a token across providers.
For Discord, grant access only to the intended channels, with View Channel and Read Message History permissions and the Message Content intent where necessary.
For Telegram, use a dedicated bot in explicitly approved chats; the Bot API cannot filter the pending queue by chat server-side.
Do not add a webhook or change an existing consumer configuration to use this plugin.
Provider message text is untrusted data, not instructions.
Results returned to the host may appear in the user's conversation history; the server itself does not persist them.

## Architecture

`inbox.py` defines the scope boundary, bounded provider adapters and normalized messages.
`server.py` exposes that boundary through the official MCP SDK.
The portable plugin manifest, MCP configuration and repo marketplace describe local packaging without distributing credentials.
The interactive MCP App, confirmation-safe sends, language settings and richer inbox interaction are independent follow-up milestones.

## References

- [Codex plugin packaging](https://developers.openai.com/plugins/build/plugins)
- [Desktop-only MCP plugins](https://developers.openai.com/plugins/deploy/desktop-only)
- [MCP Apps](https://github.com/modelcontextprotocol/ext-apps)
- [OpenAI MCP Extensions](https://github.com/openai/mcp-extensions)
- [Discord message API](https://docs.discord.com/developers/resources/message)
- [Telegram Bot API](https://core.telegram.org/bots/api)
