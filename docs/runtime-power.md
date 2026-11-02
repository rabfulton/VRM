# Suspend and resume the avatar runtime

An agent can stop the avatar's rendering and simulation while it is not needed,
then resume it through the same MCP connection:

The everyday tool is `avatar_set_runtime`: `{"enabled":false}` sleeps and
`{"enabled":true}` wakes, waiting for native acknowledgement by default. Use
`wait:false` for immediate acceptance. `avatar_ready` and subscribed
`avatar://ready` snapshots report runtime state. The following compatible
primitives are advertised with `--advanced-tools`:

| Tool | Arguments | Behaviour |
| --- | --- | --- |
| `avatar_suspend` | `{}` | Hide immediately, cancel speech/presentations/walking and suspend native animation, physics, hit capture and rendering |
| `avatar_resume` | `{}` | Re-enable updates and restore the preceding visibility and play/pause state |
| `avatar_runtime_status` | `{}` | Read actual/requested enabled state, phase, connection and actual visibility |

These controls work in either conversation mode, including before a model is
loaded. They affect the whole companion and remain in effect after the requesting
adapter disconnects. Another connected agent or local user can resume it. The
renderer process, loaded assets, sockets and Studio remain available; this does
not unload GPU resources or quit the application.

Requests return immediately. Poll `avatar_runtime_status` until `phase` is
`suspended` or `running`. `enabled` reflects the confirmed native state;
`requested_enabled` describes the latest request. Intermediate phases are
`suspending` and `resuming`; failures report `failed`. `avatar_capabilities.runtime`
contains the same status. Suspension is session state, not a saved startup option.

Normal resume continues the current pose/playback time, preserving a manual pause
and avoiding simulation catch-up for the elapsed wall time. Cancelled jobs do not
restart. An interrupted walk returns to standing idle after resume; an interrupted
entrance may restart its presentation safely. A companion that was hidden stays
hidden. An offscreen companion retains its offscreen position.

Resume before requesting speech, gestures, walking or hide/summon changes. Studio
configuration remains available while suspended. In Studio's **Log** tab,
**Suspend avatar / Resume avatar** provides local control without an agent. The
footer reports **Suspended** and zero FPS. The configured avatar shortcut and
local Summon action can also wake and show it.

Animated `avatar_hide`/`avatar_summon` remain separate visibility controls: hiding
can play an exit, and summoning can replay an entrance. Suspension stops the
runtime immediately and ordinarily resumes its retained pose.

## Native/controller API and verification

`{"action":"set_suspended","suspended":true}` (or `false`) controls the native
runtime. `get_state.suspended` reports the state; `get_state.visible` is false
while suspended even when requested visibility is retained for resume. The
controller exposes `setRuntimeEnabled(bool)`, `runtimeEnabled` and `runtimePhase`;
`qt_runtime_power.py` owns the shared MCP/Studio lifecycle and interruption guards.

The suspended loop services platform events and IPC with a short sleep, skipping
event-clock updates, animation sampling, physics, capture, drawing and swaps.
On resume it resets wall-time pacing and secondary-motion history. The monotonic
`frame_timing.presented_frames` and `simulation_updates` counters remain unchanged
while suspended; status polling does not advance them.

`make test` covers cancellation, hidden/paused restoration, rapid toggles, source
gating and Studio recovery. `make test-walk` also checks the real native counters,
frozen animation time, responsive IPC after adapter reconnection and resumed
presentation/simulation. It requires no model API or prepared voice. Run the same
check with `python3 tests/walking_smoke.py --backend wayland` on Hyprland.
