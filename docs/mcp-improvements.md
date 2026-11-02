# MCP usability improvements

Reviewed on 2026-11-01 after hands-on external-agent feedback. The implemented
contract and copyable configuration examples are in [MCP setup and tools](mcp.md).

## Current foundation

The adapter advertises nine everyday tools, with compatible advanced names
available through `--advanced-tools`. `avatar_say`, walking and visibility/power
setters wait by default. Queued calls remain available, with a shared `avatar_wait`
helper and bounded timeout results. A timeout leaves work running and returns its
ID; it never restarts the action. Speech completion requires audio drain; walking
completion requires actual arrival and a finished idle blend.

Waits do not block Qt or hold the companion-client lock for a job's lifetime.
Protocol cancellation cancels the waited job, including cancellation before its
acceptance reaches the adapter. Other jobs retain their ownership. Visibility and
power requests remain companion-wide and persist after cancellation/disconnection.

Readiness and revisioned action catalogues are separate. `avatar_prompt`, a resource
and a prompt template expose the configured persona/MCP system prompt; the exact
built-in chat prompt is available explicitly. Provider settings, credentials and
chat history are not exported. Submitted text appears in session-owned status;
`spoken_text` means text passed to synthesis, not an engine's undocumented
normalization or a guarantee of what was heard before interruption.

Speech and expressions can overlap locomotion in both start orders. Walking owns
the body and rejects conflicting gestures. `preparing` remains accurate during
gait loading and viewport settling. Native drag/orbit/zoom, Studio/menu Stop,
hiding, suspension and voice preemption surface cancellation reasons, preserved
through walking's return-to-idle phase.

Progress updates are optional and tied to active requests. Subscribed JSON
resources provide coalesced snapshots of readiness, actions, prompt and
session-owned jobs. The adapter checks subscribed snapshots at a bounded rate;
this is not a lossless event log. Notifications do not guarantee an LLM turn in
every host. Blocking calls and explicit status remain usable without subscriptions.
See the [MCP progress specification](https://modelcontextprotocol.io/specification/2025-11-25/basic/utilities/progress)
and [resource subscriptions](https://modelcontextprotocol.io/specification/2025-11-25/server/resources#subscriptions).

Initial attachment retries are bounded and happen before sending a request.
`companion_unavailable` means no command was sent. A lost connection after sending
reports uncertain delivery; speech and movement are never automatically replayed.
Reattachment creates a new owner and does not adopt old job IDs. Explicit
External-agent mode remains user-controlled, with an error naming the Studio
setting exactly.

## Follow-up work

1. Exercise weaker models and more MCP hosts using the nine-tool default. Check
   whether they follow timeout recovery, respect user cancellation and select
   the intended visibility/power control. Verify Grok-specific registration
   against the actual client version; generic checkout `.mcp.json` examples
   already exist. Host trust cannot be granted by repository documentation.
2. Consider a combined walk-and-speak request after testing the independent
   channels more broadly. Define partial failure, ownership, cancellation and
   completion first: one channel finishing must not imply that both finished.
3. Assess whether coalesced resource snapshots are sufficient. If hosts need
   lossless history, add bounded sequenced events and a resynchronization path,
   preserving owner isolation, slow-reader limits and interruption reasons.
4. Reduce gait preparation latency with optional preloading if measurements
   justify it. A simpler overall queued/running state could accompany the
   detailed phase; do not report turning before native motion starts.
5. Add screen-coordinate pointing and look-at using the same motion/presentation
   ownership. Target discovery remains the external agent's responsibility.
6. Add optional on-screen captions separately from text echoed in status.

## Verification

Headless regressions exercise real SDK stdio calls, prompt/resource discovery,
subscriptions, progress, cancellation races, wait timeouts and owner isolation.
Transport tests prove initial connection retry and no replay after uncertain
request delivery. Controller tests cover speech/expression overlap and distinct
interruption reasons. The real-renderer MCP smoke exercises prepared local speech,
audio drain, walking in both submission orders, visibility and power; desktop
smoke checks native interaction sequences. No paid model API is needed.
