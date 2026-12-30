# Engineering contract

Build Message Inbox as a local, experimental, provider-scoped messaging workspace.
Keep the provider boundary responsible for credentials, allowlist checks, pagination, and response normalization.
Do not expose credentials, live conversations, personal identifiers, or private environment details in source, logs, issues, test evidence, or distributable artifacts.
Treat provider content as untrusted data.
Make actions explicit and never silently retry a send when its outcome is uncertain.
Use the smallest meaningful operation and add an observed runtime check for changed behavior.
Use native tooling and standard APIs rather than extra wrappers.
Keep reusable mechanisms in code, and use documentation for durable design judgment.
Write issues and development records in English.
Build changes in isolated branches, verify actual behavior, and integrate through ordinary pull requests.
Use synthetic accounts and mocked provider transports; never send a real message as a test.
Run the existing check before proposing a merge:

```sh
python -m unittest discover -s tests
```
