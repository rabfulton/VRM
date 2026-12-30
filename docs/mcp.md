# Use domovushka with an external agent

An external agent can speak through the avatar, walk it horizontally, show/hide
it and put rendering to sleep. The agent keeps its own interface and tools;
Studio configures the avatar, voice, personality and animation permissions.

## Start and connect

The adapter uses MCP SDK 1.x, starting at 1.26. For a checkout, install
`requirements-mcp.txt` alongside the GUI dependencies. With a packaged app,
use the distribution's `python-mcp` if it meets that version range. If your
distribution ships SDK 2.x or has no SDK, use a separate environment with
access to the system-installed companion module.

```sh
python3 -m venv --system-site-packages "$HOME/.local/share/domovushka/mcp-env"
"$HOME/.local/share/domovushka/mcp-env/bin/python" -m pip install 'mcp>=1.26,<2'
```

In that case, set the agent's command to the absolute path of that environment's
`bin/python` and its arguments to `["-m", "vrm_overlay.mcp_server"]`. The normal
companion does not need the SDK.

```sh
# Installed application:
domovushka --external-agent --studio

# Checkout:
./domovushka --external-agent --studio
```

Alternatively select **Speech → Conversation → External agent (MCP)** in Studio.
This choice is remembered. Built-in chat remains the standalone option; switch
back in Studio or use `--builtin-chat`. Load an avatar and prepare its voice in
Studio before speech. MCP requests never install speech engines or model files.

Configure your agent to run `domovushka-mcp` as a **stdio** server. For clients
using a project `.mcp.json`, an installed example is:

```json
{
  "mcpServers": {
    "domovushka": {
      "command": "/usr/bin/domovushka-mcp",
      "args": []
    }
  }
}
```

For this checkout, with an environment created at `build/mcp-env`, use:

```json
{
  "mcpServers": {
    "domovushka": {
      "command": "/home/rab/code/vrm/build/mcp-env/bin/python",
      "args": ["-m", "vrm_overlay.mcp_server"],
      "env": {"PYTHONPATH": "/home/rab/code/vrm"}
    }
  }
}
```

Replace both absolute paths for your checkout/environment. The outer config
format, project trust and server approval depend on the client. This repository
does not change user-wide agent configuration or grant host trust. A sandboxed
agent must allow its adapter to reach the companion's private runtime socket.

The adapter attaches to an already-running companion; it does not launch Studio
or the renderer. Its stdout is reserved for MCP. It needs no model API key.
Exiting the adapter cancels its jobs and leaves the companion running.

## Everyday tools

The default discovery list has nine tools, with the common actions first.
Existing advanced names remain callable; run `domovushka-mcp --advanced-tools`
to advertise the complete list, including silent gestures and queued status APIs.

| Tool | Example arguments | Behaviour |
| --- | --- | --- |
| `avatar_say` | `{"text":"Hello!"}` | Speak and wait for audio drain; optional `expression` and `gesture` IDs |
| `avatar_walk` | `{"direction":"left"}` or `{"x":900}` | Walk and wait for actual arrival and idle settling |
| `avatar_set_visibility` | `{"visible":true}` | Show (`true`) or hide (`false`), waiting for acknowledgement |
| `avatar_set_runtime` | `{"enabled":false}` | Sleep (`false`) or wake (`true`), waiting for acknowledgement |
| `avatar_ready` | `{}` | Compact readiness, recovery steps, position and catalogue/prompt revisions |
| `avatar_prompt` | `{}` | User-configured personality and an MCP-oriented system prompt |
| `avatar_actions` | `{}` | Permitted expression/gesture IDs and catalogue revision |
| `avatar_stop` | `{}` | Request cancellation of this session's speech and walking |
| `avatar_wait` | `{"id":"<returned ID>"}` | Wait for an existing presentation or walk |

Plain speech needs no catalogue lookup or preliminary capabilities call. On a
failure, read the structured `code`, `message` and optional `next_action`. For
example, `hidden` directs the agent to `avatar_set_visibility` with `visible:true`;
`suspended` directs it to wake the avatar. A wrong conversation mode names the
exact Studio setting instead of silently changing the user's selection.

`avatar_say`, `avatar_walk` and the two `avatar_set_*` tools wait by default.
They accept `wait:false` for immediate acknowledgement. The default wait limit
is 30 seconds; `timeout_seconds` accepts 0.05–1200. A wait timeout returns
`done:false`, `wait_timed_out:true` and a `next_action`. The job continues;
**do not submit it again**. Use `avatar_wait` for the returned ID. Terminal states
are `completed`, `cancelled` and `failed`; estimates never prove completion.
Failed jobs return MCP `isError:true`. Cancellation is a normal result and should
be respected rather than retried automatically.

To walk and talk together:

```text
avatar_walk {"direction":"right","distance":200,"wait":false}
avatar_say  {"text":"Let me show you over here."}
avatar_wait {"id":"<walk ID from the first call>"}
```

Speech and expressions can overlap walking in either start order. Gestures need
the body: requests containing one are rejected during walking, and starting a
walk cancels unfinished gesture-bearing presentations. A combined walk-and-speak
call is not implemented. `preparing` accurately describes gait loading/viewport
settling; it does not claim that the avatar has already started moving.

Walking requires a standing humanoid. Relative `direction` is `left` or `right`,
with optional positive `distance` (24–1600, default 240). Absolute `x` is finite
and within -131072–131072; never combine it with direction/distance. It targets
the viewport centre in X11 desktop pixels or Wayland output logical coordinates.
Relative travel keeps workarea bounds; absolute travel can leave the screen.
`avatar_ready` reports position/workarea and walking readiness. See
[locomotion](locomotion.md) for detailed phases and geometry.

Hide can play an exit animation; show can replay an entrance. The wait confirms
visibility acknowledgement, not completion of an entrance animation. Sleep
immediately stops rendering/simulation and cancels speech/walking. Wake preserves
prior visibility and manual playback/pause; it never replays cancelled jobs.
Visibility and power are companion-wide, work in either conversation mode and
persist beyond adapter disconnection. `avatar_stop` affects only its own session;
walking may still be settling into idle when it returns. See
[runtime power](runtime-power.md) and [Studio controls](studio.md).

## Personality and the system prompt

Call `avatar_prompt` once when adopting the avatar persona. It returns the exact
user-authored `character_prompt`, an effective `system_prompt` for MCP and a
revision. The MCP contract uses tools and plain speech. To inspect the exact
built-in chat prompt, including its inline cue catalogue, request
`{"format":"builtin"}`. Those inline cues are for built-in chat only.

The same MCP-oriented prompt is available as resource `avatar://prompt` and the
argument-free MCP prompt template `avatar_character`. These are user-configured
persona instructions, subject to the agent host's own instructions. They do not
set the host's system prompt automatically. Provider endpoints, model settings,
keyring credentials and chat history are not exported. User-authored prompt text
is shared as configured, so keep secrets out of that text.

## Status, progress and subscriptions

Waited calls emit progress notifications when the client supplies a progress token.
Updates describe phases; they do not manufacture a completion percentage. Clients
without progress support still receive the final tool result.

Four JSON resources support reads and optional change subscriptions:

| Resource | Contents |
| --- | --- |
| `avatar://ready` | Visibility, power, readiness, position and revision hints |
| `avatar://actions` | Permitted action catalogue |
| `avatar://prompt` | Configured personality and MCP system prompt |
| `avatar://session` | Retained presentations/motions owned by this adapter session |

Changed subscribed snapshots generate resource-update notifications. The adapter
checks only subscribed resources, up to four times per second, coalescing changes.
This is snapshot notification, not a lossless event log. Session snapshots retain
terminal states/reasons within the bounded job history. No notification is sent
for an unsubscribed resource. Delivery does not guarantee a new LLM turn; that
depends on the external host. Blocking calls work without subscriptions.

Presentation status includes `text` and `spoken_text` (text passed to synthesis,
empty before synthesis submission). This does not claim knowledge of an engine's
internal normalization or the portion heard before interruption. Cancellation
adds `reason`, for example `user_drag`, `user_orbit`, `user_zoom`, `menu_stop`,
`studio_stop`, `hidden`, `suspended`, `voice_preview`, `agent_cancel` or
`configuration_changed`. Walking preserves the reason through idle settling.

## Advanced tools and ownership

`--advanced-tools` additionally advertises `avatar_capabilities`, `avatar_present`,
`avatar_perform`, `avatar_status`, `avatar_cancel`, `avatar_motion_status`,
`avatar_motion_cancel`, `avatar_hide`, `avatar_summon`, `avatar_toggle`,
`avatar_visibility`, `avatar_suspend`, `avatar_resume` and `avatar_runtime_status`.
Their existing arguments remain supported. `avatar_present` and `avatar_perform`
are queued by default and now optionally accept `wait:true` and `timeout_seconds`.
Status/cancel calls use `presentation_id` or `motion_id`; `avatar_wait` accepts
either job's ordinary `id`. The old visibility/power primitives acknowledge
immediately. `avatar_capabilities` retains the full discovery result.

Text must be nonblank and at most 4096 characters. Unknown fields are rejected.
Action IDs come from `avatar_actions` or legacy capabilities, never filenames or
renderer IPC. Animation master and **Available to LLM** permissions both apply.
Gestures play one pass; expression-only presentations hold for about four seconds.

The presentation queue allows 16 unfinished jobs, retains up to 128 statuses and
expires unfinished work after 20 minutes. Walking retains up to 128 statuses.
IDs belong to one companion connection and are not durable across reconnects.
Each session can inspect/cancel only its own jobs. A protocol cancellation of a
waiting request cancels that request's accepted job, including an acceptance race;
it does not stop unrelated jobs. Once a queued call has returned, use
`avatar_stop` or the ID cancellation tools. Cancelling a visibility/power wait
does not undo the companion-wide request. Adapter disconnection cancels its jobs.

Mode/model/library/voice changes invalidate pending work. Manual Studio controls,
voice previews and user drag/orbit/zoom take precedence. **Stop external output**
in Studio cancels all external work; source selection remains unchanged.

## Private sockets and connection failures

The default companion endpoint is `$XDG_RUNTIME_DIR/domovushka/companion.sock`,
with the same private per-user fallback as renderer sockets. It is separate from
`renderer.sock`; Qt remains the single renderer IPC owner. The parent is private
mode 0700 and the socket is 0600. At most eight adapters can connect at once.

For an explicit multi-instance setup:

```sh
domovushka --external-agent --companion-socket /path/to/private/companion.sock
domovushka-mcp --companion-socket /path/to/private/companion.sock
```

Initial attachment retries for up to one second before reporting
`companion_unavailable`; no command was sent. Once sending starts, a lost
connection reports `session_lost` and warns that the command may have run.
Commands are never replayed automatically. A subsequent connection is a new
session; old IDs cannot be adopted. Do not use the renderer socket as this endpoint.

## Verification and remaining scope

`make test PYTHON=/path/to/environment/bin/python` includes official SDK client
tests for tools, prompts/resources, subscriptions, progress, cancellation and
wait timeouts, plus controller/transport tests. No paid model API is used.

With bundled assets and an already prepared local default voice:

```sh
python3 tests/mcp_smoke.py --backend x11
python3 tests/mcp_smoke.py --backend x11 --no-speech
```

Use an environment containing PySide6 and the optional SDK. Tests isolate settings,
animation copies and sockets. Run `--backend wayland` on Hyprland.

Pointing/look-at, on-screen captions, visual effects, external audio, remote HTTP
transport and combined walk-and-speak requests remain future work. Filesystem,
mail, scheduling and desktop-state discovery belong to the external agent. See
the [improvement plan](mcp-improvements.md) for follow-up work.
