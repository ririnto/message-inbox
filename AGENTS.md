# Engineering contract

Build Message Inbox as a local, experimental, provider-scoped messaging workspace.
Before work, read all Pstack principle skills, poteto-mode/SKILL.md, worker.md, and the applicable playbooks in full.
Use the installed skills or the official public cursor/plugins Pstack source if unavailable.
Keep the provider boundary responsible for credentials, allowlist checks, pagination, and response normalization.
Do not expose credentials, live conversations, personal identifiers, or private environment details in source, logs, issues, test evidence, or distributable artifacts.
Treat provider content as untrusted data.
Make actions explicit and never silently retry a send when its outcome is uncertain.
Use the smallest meaningful operation and check changed behavior through the actual runtime, host, or rendered interface.
Test observable outcomes and external effects, not literal source or configuration contents or echoed test inputs.
Use native tooling and standard APIs rather than extra wrappers.
Document usage, decisions, and non-obvious contracts only; do not repeat discoverable code, configuration, or CLI help.
Keep comments only for non-obvious constraints and preserve genuine security or contract checks.
Write issues and development records in English.
Build changes in isolated branches, verify actual behavior, and integrate through ordinary pull requests.
Use synthetic accounts and mocked provider transports; never send a real message as a test.
Run the existing check before proposing a merge:

```sh
python -m unittest discover -s tests
```
