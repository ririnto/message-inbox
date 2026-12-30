"""Exercise the actual manifest command with an inert synthetic allowlist."""

from argparse import ArgumentParser
import json
import os
from pathlib import Path
from queue import Queue
import subprocess
import sys
import tempfile
import threading
import unittest
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]


class StdioTests(unittest.TestCase):
    plugin_root = ROOT
    packaged = False

    def test_manifest_entrypoint_lists_scopes_and_rejects_unlisted_reads(self):
        manifest = json.loads((self.plugin_root / "mcp.json").read_text())
        config = manifest["mcpServers"]["message-inbox"]
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            file = data / "discord.json"
            file.write_text(json.dumps({
                "token": "SYNTHETIC_NOT_A_TOKEN",
                "conversations": [{"id": "100", "label": "Synthetic channel"}],
            }))
            file.chmod(0o600)
            args = [arg.replace("${PLUGIN_ROOT}", str(self.plugin_root)).replace("${PLUGIN_DATA}", folder)
                    for arg in config["args"]]
            with tempfile.TemporaryFile(mode="w+") as errors:
                process = subprocess.Popen(
                    [config["command"], *args], cwd=folder,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors, text=True,
                    env={**os.environ, "UV_NO_PROGRESS": "1"},
                )
                messages = Queue()

                def consume():
                    for line in process.stdout:
                        messages.put(line)

                thread = threading.Thread(target=consume, daemon=True)
                thread.start()

                def send(message):
                    process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
                    process.stdin.flush()

                def call(index, method, params=None):
                    send({"id": index, "method": method, "params": params or {}})
                    while True:
                        value = json.loads(messages.get(timeout=90))
                        if value.get("id") == index:
                            return value

                try:
                    init = call(1, "initialize", {
                        "protocolVersion": "2025-11-25", "capabilities": {},
                        "clientInfo": {"name": "synthetic-test", "version": "1"},
                    })
                    self.assertIn("serverInfo", init["result"])
                    send({"method": "notifications/initialized"})
                    tools = call(2, "tools/list")["result"]["tools"]
                    expected = {
                        "list_providers", "list_conversations", "list_messages", "read_message", "search_messages",
                        "prepare_reply", "send_reply", "reply_status",
                    }
                    app_path = self.plugin_root / "dist" / "index.html"
                    if self.packaged or app_path.is_file():
                        expected.add("open_inbox")
                    self.assertEqual({tool["name"] for tool in tools}, expected)
                    by_name = {tool["name"]: tool for tool in tools}
                    self.assertTrue(by_name["list_messages"]["annotations"]["readOnlyHint"])
                    self.assertFalse(by_name["send_reply"]["annotations"]["readOnlyHint"])
                    self.assertTrue(by_name["send_reply"]["annotations"]["destructiveHint"])
                    self.assertNotIn("confirmation", by_name["send_reply"]["inputSchema"]["properties"])
                    if self.packaged or app_path.is_file():
                        uri = by_name["open_inbox"]["_meta"]["ui"]["resourceUri"]
                        resources = call(6, "resources/list")["result"]["resources"]
                        resource = next(entry for entry in resources if entry["uri"] == uri)
                        self.assertEqual(resource["mimeType"], "text/html;profile=mcp-app")
                        self.assertEqual(resource["_meta"]["ui"]["csp"]["connectDomains"], [])
                        self.assertEqual(resource["_meta"]["ui"]["csp"]["resourceDomains"], [])
                        contents = call(7, "resources/read", {"uri": uri})["result"]["contents"]
                        self.assertEqual(contents[0]["text"], app_path.read_text())
                        opened = call(8, "tools/call", {"name": "open_inbox", "arguments": {}})
                        self.assertFalse(opened["result"].get("isError", False))
                    visible = call(3, "tools/call", {"name": "list_conversations", "arguments": {}})
                    self.assertEqual(visible["result"]["structuredContent"]["result"], [
                        {"provider": "discord", "coverage": "channel-history", "conversation_id": "100",
                         "label": "Synthetic channel", "allow_reply": False}
                    ])
                    self.assertNotIn("SYNTHETIC_NOT_A_TOKEN", json.dumps(visible))
                    denied = call(4, "tools/call", {
                        "name": "list_messages", "arguments": {"provider": "discord", "conversation_id": "999"},
                    })
                    self.assertTrue(denied["result"]["isError"])
                    self.assertIn("not allowlisted", json.dumps(denied))
                    self.assertNotIn("SYNTHETIC_NOT_A_TOKEN", json.dumps(denied))
                    read_only = call(5, "tools/call", {
                        "name": "prepare_reply", "arguments": {
                            "provider": "discord", "conversation_id": "100", "message_id": "1", "text": "Example"
                        },
                    })
                    self.assertTrue(read_only["result"]["isError"])
                    self.assertIn("not enabled", json.dumps(read_only))
                finally:
                    process.stdin.close()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                    process.stdout.close()
                    thread.join(timeout=5)
                    errors.seek(0)
                    self.assertNotIn("SYNTHETIC_NOT_A_TOKEN", errors.read())


if __name__ == "__main__":
    parser = ArgumentParser(add_help=False)
    parser.add_argument("--plugin-archive", type=Path)
    options, remaining = parser.parse_known_args()
    if options.plugin_archive is None:
        unittest.main(argv=[sys.argv[0], *remaining])
    else:
        with tempfile.TemporaryDirectory() as folder:
            with ZipFile(options.plugin_archive) as archive:
                if archive.testzip() is not None:
                    raise ValueError("Plugin archive failed its integrity check.")
                archive.extractall(folder)
            StdioTests.plugin_root = Path(folder)
            StdioTests.packaged = True
            unittest.main(argv=[sys.argv[0], *remaining])
