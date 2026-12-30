---
name: formal-verification
description: Check single-attempt reply dispatch and provider/conversation cursor isolation when changing reply lifecycle, identifier rules, or pagination.
---

# Formal checks

Run from the repository root:

```sh
pnpm --dir .claude/skills/formal-verification install --frozen-lockfile
pnpm --dir .claude/skills/formal-verification check
```

Use Linux with working Bubblewrap or macOS with sandbox-exec for isolated Lean verification.
A tool or sandbox failure is not a passed proof.
For TLA+ results and shortest counterexamples, use Pstack's `/statechart`; its supported toolchain may differ from this project's checker.

## Coverage

Last source correspondence: `0ce10f4a561fba723794213ed19245c81b57377b`.

| Property | Formal model | Actual code | Runtime evidence |
| --- | --- | --- | --- |
| One draft produces at most one provider send attempt, including simultaneous confirmations, lost responses, and purge. | `assets/reply-dispatch/ReplyDispatch.tla`, `SingleAttempt` | `replies.py`: `Replies.dispatch`, `Replies.purge` | `tests/test_replies.py` confirmation, uncertain, concurrent, and HTTP transport checks; `tests/test_formal_contract.py` in-flight expiry and retry check |
| An encoded cursor cannot be accepted under a different provider or conversation. | `assets/cursor-scope/CursorScope.lean`, `CursorScope.scopedCursor` | `inbox.py`: `decimal_id`, `Inbox.scope`, `Inbox.list` | `tests/test_formal_contract.py` cross-product of configured scopes and boundary identifiers; `tests/test_inbox.py` rejected cursors and actual pagination |

In TLA+, one already prepared draft has three distinct confirmation invocation slots; repeated requests are separate slots.
`Claim` is the lock-protected removal from pending and insertion of the dispatching outcome; `Post` represents the caller's one provider request after releasing the lock; `Complete` publishes sent, rejected, or uncertain; `Purge` can discard pending or terminal outcomes when their deadlines pass, but cannot discard dispatching.
Confirmation and observation may interleave with any step.
Wall-clock passage is abstracted as nondeterministic expiry; IDs are never reissued inside this process.
The model does not prove provider delivery, separate draft deduplication, cross-process behavior, multiple sends inside a single adapter call, or actual Python lock semantics.

Lean proves delimiter framing for arbitrary finite character lists with separator-free provider and conversation fields.
The Python parser enforces these assumptions with known provider names and decimal conversation IDs; equality with `encode expectedProvider expectedConversation rest` means the string passed the production prefix test.
The theorem does not prove the Python implementation, decimal range validation, authentication, or provider response handling; the runtime test checks the actual public list method and outbound request count.

## Maintenance

Diff the covered source from the correspondence commit.
Read moved functions and new callers that manipulate these states or identifiers, not just files named above.
If any relevant contract changes, update the model and tests from the new source before running the check.
Keep the previous correspondence commit when blocked.
Advance it only after the revised model, proof, and actual runtime behavior pass and the deliberate failures below still fail.

In disposable copies, widen TLA+ `Claim` to also accept `dispatching`: TLC must find two callers posting one draft.
Remove the provider component from Lean's `encode`: the scope theorem must no longer elaborate.
In separate disposable Python copies, move the pending removal and dispatching publication after provider I/O, or drop the scope prefix test and parse only the final colon-separated value; the corresponding actual runtime tests must fail.
Never run these negative variants on a configured account.
Restore the good sources and rerun.
If a formal counterexample replays against real code, report the bug rather than weakening the property.
