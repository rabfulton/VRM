# Relative and absolute horizontal walking

Right-click the avatar, open **Move**, then choose **Walk left** or **Walk right**.
Each request travels up to 240 screen units. **Stop walking** interrupts it and
returns to standing idle. Hide remains in this submenu too.

This first implementation supports visible, standing humanoid avatars. It uses
the bundled CC0 in-place walking cycle, turns the model toward travel, eases its
speed up/down, turns back and blends into an enabled standing idle. Without a
configured standing idle it uses the bundled idle. The user's playback speed is
restored. The fox and other non-humanoid rigs do not yet have a locomotion role.
Wait for startup or a pose transition to finish before walking.

For locomotion the loader removes the clip's baked side-facing yaw before
retargeting. The movement controller alone turns the avatar left/right by the
shortest path and returns it to its original yaw. Normal library previews keep
their authored facing; source animations and their sidecars are unchanged.

## MCP jobs and completion

Choose **External agent** in Studio to enable walking from MCP. `avatar_walk`
accepts either a relative walk:

```json
{"direction":"left","distance":240}
```

or an absolute horizontal destination:

```json
{"x":900}
```

For relative walks, distance is optional (default 240), positive and bounded to
24–1600. Absolute walks accept a finite `x` from -131072 to 131072, including
negative desktop coordinates and fractional values. Do not combine `x` with
`direction` or `distance`. Absolute walks can travel farther than 1600 and can
make small positioning moves or request the current position.

Units follow the renderer's screen geometry: X11 desktop pixels or native Wayland
output logical coordinates. Absolute X addresses the **viewport/camera centre**,
not its left edge. It is resolved after gait/turn viewport fitting. Surface
placement rounds to pixels; arrival uses a two-unit tolerance. Y is unchanged.
Relative walks stop at the current workarea's edges. Absolute walks respect the
requested X even when it is negative or beyond the screen width: the avatar can
walk entirely offscreen and remain there after returning to idle. No monitor
selection is added. On Wayland coordinates are local to the selected output;
offscreen travel stays outside that output's canvas.

`avatar_capabilities.walking` advertises `modes`, `anchor`, current `x`, `workarea`,
relative-distance limits, absolute-coordinate limits, `absolute_offscreen:true`
and `relative_clamped_to_workarea:true`. Query it before choosing
a destination and after local movement or desktop changes.

MCP waits for arrival and idle settling by default. Use `wait:false` for immediate
acceptance, or `timeout_seconds` to bound the wait (default 30 seconds). A timeout
returns a still-running job, never a completion claim; continue with `avatar_wait`
and its `id` rather than submitting the walk again. The result includes an `id`, `state`, `estimated_duration_seconds`,
`remaining_seconds`, `progress`, `requested_distance`, `distance`,
`actual_distance` and `clamped`, plus `mode`, `start_x`, `requested_x`, `target_x`
and current `x`. For relative requests, `target_x` is refined after fitting and
edge clamping. For absolute requests it equals `requested_x`, including offscreen
destinations, and `clamped` stays false. Absolute jobs report `direction` (`left`, `right`
or `none`). The initial estimate uses the pinned gait and
current avatar height. Native preparation refines it after viewport fitting and
relative screen-edge clamping. Asset loading, scheduling and rendering stalls can change
the estimate. Remaining time is an estimate too, not an authoritative deadline.

Use `avatar_wait` with `{"id":"<returned id>"}` to wait without agent polling;
advanced clients can read `avatar_motion_status` with `motion_id`. Phases are
`preparing`, `turning`, `walking`, `turning_back`, optionally `arriving`, then
`settling`. **Only `completed`, `cancelled` and `failed` are terminal.** Completion
requires both actual arrival (within two screen units) and a fresh renderer
snapshot confirming that the return-to-idle blend has ended. `progress` tracks
native travel/turning, so it can reach 1 while the final idle blend is settling.
Clients can subscribe to `avatar://session` for changed snapshots, including
terminal states and interruption reasons. Notifications do not guarantee an
unsolicited agent turn; that depends on the host.

`requested_distance` and `distance` are magnitudes; `actual_distance` is signed
(negative left, positive right). A relative request is shortened at the current
workarea's edge, with `clamped` reporting that reduction. If already offscreen,
relative travel can move toward the screen without snapping to its edge; it
cannot move farther away. A request with no available travel still settles
successfully with zero distance.

Offscreen placement does not change hide/summon visibility state. Motion status
and completion remain available while the avatar is outside the visible desktop.
To bring it back, issue another absolute walk to an onscreen X, using the current
position/workarea in capabilities. The idle handoff preserves its offscreen
position instead of repositioning it at a screen edge.

Use `avatar_motion_cancel` with the same motion ID to stop and return to idle.
Use `avatar_wait` until terminal. Jobs belong to their adapter session; another session
cannot inspect or cancel them. Disconnecting the adapter cancels its walk. Up to
128 records are retained in memory; IDs do not survive restarts. Only one walk can
own the body at a time; other requests are rejected rather than silently queued.
Speech and expressions may run during a walk. Gesture requests are rejected while walking;
starting a walk cancels a presentation that requested one.

Manual playback, avatar replacement, hiding and conversation-source changes
interrupt walking. Dragging the avatar, orbiting or zooming interrupts native
travel as well. The stopped screen location is retained. Late queued start/play
commands are invalidated before stopping, so an interrupted walk cannot restart.

## Rendering and gait

`src/walk_motion.c` owns a monotonic-time travel curve with cosine acceleration
ramps and smooth yaw turns. `src/main.c` applies it before animation sampling.
Gait time follows actual travel distance; nominal stride is currently 45% of the
projected clip height per cycle, so some foot sliding remains across avatars.
The audited gait disables flat-floor foot planting, preserving the global user
preference and restoring normal per-clip policy on idle. It does not pretend that
stationary floor IK can anchor feet while the viewport moves.

The renderer fits a local envelope covering the gait and yaw turn once, then
freezes viewport fitting while travel is active. X11 requests a fixed-size window
move and offsets presentation/input if the window manager insists on keeping a
window strip onscreen; the logical avatar still reaches its requested destination.
Native Wayland moves the avatar viewport within its existing output canvas.
There is no viewport covering the whole journey and no per-frame resize. Normal
idle fitting resumes afterwards. External desktop layout changes are not routed
or replanned during a move.

Jogging, crawling, calibrated stride metadata, world-aware contacts, vertical
travel and pointing are follow-up work. This horizontal API provides a native
motion controller and explicit job lifecycle to extend without embedding an
agent harness in the application.

## Verification

`make test` covers travel curves, endpoint stability, cancellation, ownership,
invalid tool inputs, clamping status, failed loads and idle-blend completion.
`make test-walk` uses the real renderer and private companion API, with bundled
assets and isolated settings; no voice or model API is required. It checks both
directions, relative and absolute destinations, small/already-reached targets,
fixed travel viewport sizes, relative clamping, full offscreen arrival on either
side, position persistence through idle, return walks, speed restoration and stop.
Run `python3 tests/walking_smoke.py --backend wayland` on the Hyprland machine.
