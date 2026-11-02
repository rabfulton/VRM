"""Bounded local presentation API shared by MCP adapters and the Qt companion."""
from __future__ import annotations

import json
import math
import hashlib
import os
from pathlib import Path
import socket
import threading
import time

from .paths import default_socket_path

MAX_MESSAGE = 65536
MAX_RESPONSE = 1024 * 1024


def companion_socket_path(renderer_socket=None, *, create=False):
    default = default_socket_path(create=create)
    name = ('companion.sock' if renderer_socket is None or renderer_socket == default else
            'companion-' + hashlib.sha256(os.fsencode(os.path.abspath(renderer_socket))).hexdigest()[:16] + '.sock')
    path = str(Path(default).parent / name)
    if len(os.fsencode(path)) >= 108:
        raise ValueError('Companion socket path is too long; choose --companion-socket explicitly.')
    return path


def schema(properties=None, required=()):
    return dict(type='object', properties=properties or {}, required=list(required), additionalProperties=False)


IDENTIFIER = dict(type='string', minLength=1, maxLength=128)
WAIT = dict(type='boolean', description='Wait for actual completion. Use false to overlap work.')
WAIT_TIMEOUT = dict(type='number', minimum=.05, maximum=1200, default=30,
                    description='Maximum seconds to wait; timeout leaves the job running and returns its ID.')
TOOLS = [
    dict(name='avatar_suspend', description='Suspend avatar rendering and animation/physics updates immediately, hiding the overlay and cancelling speech, presentations and walking. Retains loaded assets and keeps IPC alive. Companion-wide; available in either conversation mode. Poll avatar_runtime_status until suspended.', inputSchema=schema()),
    dict(name='avatar_resume', description='Resume avatar rendering/simulation after suspension without replaying cancelled jobs. Restores prior visibility and play/pause state; an interrupted walk returns to standing idle. Companion-wide; poll avatar_runtime_status until running.', inputSchema=schema()),
    dict(name='avatar_runtime_status', description='Read actual/requested runtime enabled state, running/suspending/suspended/resuming/failed phase, connection and actual visibility. Suspension is distinct from animated hide/summon.', inputSchema=schema()),
    dict(name='avatar_walk', description='Walk a standing humanoid horizontally: supply direction (left/right) and optional relative distance (default 240), OR absolute x for the avatar viewport centre. Relative walks clamp to the current workarea; absolute x is respected even offscreen. Screen units are X11 desktop pixels or Wayland output logical coordinates. Speech and expressions may continue; an in-flight gesture is cancelled. Returns a motion ID and duration estimate; poll avatar_motion_status for completion after settling into idle. External-agent mode required.',
         inputSchema=dict(schema(dict(direction=dict(type='string', enum=['left', 'right'], maxLength=5), distance=dict(type='number', minimum=24, maximum=1600, default=240), x=dict(type='number', minimum=-131072, maximum=131072))),
                          oneOf=[dict(required=['direction'], **{'not':dict(required=['x'])}),
                                 dict(required=['x'], **{'not':dict(anyOf=[dict(required=['direction']),dict(required=['distance'])])})])),
    dict(name='avatar_motion_status', description='Read a walking motion owned by this agent session: phase, progress, distance, boundary clamping, estimated duration and remaining time. Only completed/cancelled/failed are terminal; duration estimates are not completion signals.',
         inputSchema=schema(dict(motion_id=IDENTIFIER), ['motion_id'])),
    dict(name='avatar_motion_cancel', description='Stop a walking motion owned by this agent session and return to standing idle. Poll avatar_motion_status until terminal.',
         inputSchema=schema(dict(motion_id=IDENTIFIER), ['motion_id'])),
    dict(name='avatar_hide', description='Hide the companion after its optional exit animation, cancelling current speech and presentations. Available in either conversation mode. Returns the requested visibility and phase.', inputSchema=schema()),
    dict(name='avatar_summon', description='Show the companion and replay its entrance animation. Interrupts an in-progress exit. Available in either conversation mode.', inputSchema=schema()),
    dict(name='avatar_toggle', description='Atomically toggle requested companion visibility using the same hide/summon lifecycle as Studio and the global shortcut.', inputSchema=schema()),
    dict(name='avatar_visibility', description='Read actual and requested visibility and the current hide/summon phase.', inputSchema=schema()),
    dict(name='avatar_capabilities', description='Discover whether external-agent output is enabled, speech readiness, and permitted gesture/expression IDs. No file paths or credentials are returned.', inputSchema=schema()),
    dict(name='avatar_present', description='Queue plain text for local speech with an optional permitted gesture and expression. Speech and expressions may overlap walking; a gesture still needs the body. Returns a presentation ID, not a playback-completion acknowledgement. Prepare the voice in Studio first.',
         inputSchema=schema(dict(text=dict(type='string', minLength=1, maxLength=4096), gesture=IDENTIFIER, expression=IDENTIFIER), ['text'])),
    dict(name='avatar_perform', description='Queue one pass of a permitted gesture and/or an expression, without speech. Expressions may overlap walking; a gesture still needs the body. At least one action ID is required.',
         inputSchema=schema(dict(gesture=IDENTIFIER, expression=IDENTIFIER))),
    dict(name='avatar_status', description='Read the state of a presentation created in this agent session. Completion means speech has drained and a requested gesture has finished.',
         inputSchema=schema(dict(presentation_id=IDENTIFIER), ['presentation_id'])),
    dict(name='avatar_cancel', description='Cancel a presentation belonging to this agent session, including its owned speech and queued cues.',
         inputSchema=schema(dict(presentation_id=IDENTIFIER), ['presentation_id'])),
]

# Keep the old names callable, while showing a small vocabulary to ordinary hosts.
for tool in TOOLS:
    if tool['name'] in ('avatar_present', 'avatar_perform', 'avatar_walk'):
        tool['inputSchema']['properties'].update(wait=WAIT, timeout_seconds=WAIT_TIMEOUT)
TOOLS += [
    dict(name='avatar_say', description='Say text aloud through the avatar. Usually all you need: {"text":"Hello!"}. Waits for audio and an optional gesture to finish by default; returns completed, cancelled, failed, or a still-running ID after timeout. Optional expression/gesture IDs come from avatar_actions. Speech and expressions can overlap walking; a body gesture cannot. Do not retry cancelled speech.',
         inputSchema=schema(dict(text=dict(type='string', minLength=1, maxLength=4096), expression=IDENTIFIER, gesture=IDENTIFIER, wait=WAIT, timeout_seconds=WAIT_TIMEOUT), ['text'])),
    dict(name='avatar_ready', description='Check whether the avatar can speak or walk. Returns compact readiness, position, visibility and sleep state, with exact recovery steps. No need to call this before every avatar_say.', inputSchema=schema()),
    dict(name='avatar_actions', description='List permitted expression and gesture IDs for optional avatar_say actions. Cache until revision changes. Plain speech needs no action ID. Silent gestures use advanced avatar_perform.', inputSchema=schema()),
    dict(name='avatar_prompt', description='Read the user-configured avatar personality and system prompt. Call once when adopting the avatar persona, then refresh if its revision changes. Default format is for MCP; builtin returns the exact built-in chat prompt. Contains no provider settings or stored credentials.',
         inputSchema=schema(dict(format=dict(type='string', enum=['external','builtin'], maxLength=8, default='external')))),
    dict(name='avatar_set_visibility', description='Show or hide the avatar: {"visible":true} shows, false hides. Waits for visibility acknowledgement by default. Hiding cancels speech and walking. Wake a sleeping avatar first with avatar_set_runtime.',
         inputSchema=schema(dict(visible=dict(type='boolean'), wait=WAIT, timeout_seconds=WAIT_TIMEOUT), ['visible'])),
    dict(name='avatar_set_runtime', description='Sleep or wake the avatar: {"enabled":false} sleeps and stops rendering; true wakes. Waits for acknowledgement by default. Sleep cancels speech and walking; wake preserves prior visibility. Use avatar_set_visibility to show after waking if needed.',
         inputSchema=schema(dict(enabled=dict(type='boolean'), wait=WAIT, timeout_seconds=WAIT_TIMEOUT), ['enabled'])),
    dict(name='avatar_stop', description='Stop speech and walking requested by this agent session. Does not cancel another agent’s work. Returns current states; cancelled work should not be resubmitted automatically.', inputSchema=schema()),
    dict(name='avatar_wait', description='Wait for a speech or walking ID returned by an earlier call. Returns only on actual completion, cancellation, failure or bounded timeout. Use after wait=false or a timed-out wait, instead of polling status tools.',
         inputSchema=schema(dict(id=IDENTIFIER, timeout_seconds=WAIT_TIMEOUT), ['id'])),
]
SIMPLE_TOOLS = ('avatar_say', 'avatar_walk', 'avatar_set_visibility', 'avatar_set_runtime',
                'avatar_ready', 'avatar_prompt', 'avatar_actions', 'avatar_stop', 'avatar_wait')
INTERNAL_TOOLS = [dict(name='_avatar_session', inputSchema=schema())]
TOOLS.sort(key=lambda tool: SIMPLE_TOOLS.index(tool['name']) if tool['name'] in SIMPLE_TOOLS else len(SIMPLE_TOOLS))
for tool in TOOLS:
    if 'wait' in tool['inputSchema']['properties']:
        tool['inputSchema']['properties']['wait'] = dict(WAIT, default=tool['name'] in ('avatar_say','avatar_walk','avatar_set_visibility','avatar_set_runtime'))
next(t for t in TOOLS if t['name']=='avatar_walk')['description'] = (
    'Walk left/right or to screen X. Examples: {"direction":"left"}, {"direction":"right","distance":200}, '
    '{"x":900}. Supply x OR direction/distance, never both. Waits for arrival and idle settling by default; '
    'wait=false returns immediately so you can say something during travel. Relative travel keeps screen bounds; '
    'absolute X can go offscreen. Units: X11 desktop pixels or Wayland output logical coordinates. '
    'Requires a visible, awake standing humanoid. Estimates are advisory, never completion.')


def validate_call(name, arguments):
    definition = next((tool for tool in TOOLS + INTERNAL_TOOLS if tool['name'] == name), None)
    if definition is None:
        raise AvatarError('unknown_tool', 'Unknown avatar tool. Use avatar_say for speech, avatar_walk for movement, or avatar_ready for help.')
    if not isinstance(arguments, dict):
        raise ValueError('Tool arguments must be an object.')
    spec = definition['inputSchema']
    unexpected = set(arguments) - set(spec['properties'])
    missing = set(spec['required']) - set(arguments)
    if unexpected or missing:
        details = []
        if missing:details.append('Missing: ' + ', '.join(sorted(missing)))
        if unexpected:details.append('Unknown fields: ' + ', '.join(sorted(unexpected)))
        raise AvatarError('invalid_arguments', '. '.join(details) + '. Allowed fields: ' + ', '.join(spec['properties']) + '.')
    for key, value in arguments.items():
        limits = spec['properties'][key]
        if limits['type'] == 'boolean':
            valid = type(value) is bool
        elif limits['type'] == 'string':
            valid = (isinstance(value, str) and '\0' not in value and limits.get('minLength', 0) <= len(value) <= limits['maxLength']
                     and ('enum' not in limits or value in limits['enum']))
        else:
            valid = type(value) in (int, float) and limits['minimum'] <= value <= limits['maximum'] and math.isfinite(value)
        if not valid:
            expected = ('true or false' if limits['type']=='boolean' else
                        ', '.join(limits['enum']) if 'enum' in limits else
                        f"a number from {limits['minimum']} to {limits['maximum']}" if limits['type']=='number' else
                        f"a string of {limits.get('minLength',0)}–{limits['maxLength']} characters")
            raise AvatarError('invalid_arguments', f'Invalid {key}: use {expected}.')
    if name in ('avatar_present', 'avatar_say') and not arguments['text'].strip():
        raise ValueError('Speech text cannot be blank.')
    if name == 'avatar_perform' and not (arguments.get('gesture') or arguments.get('expression')):
        raise ValueError('Provide a gesture or expression ID.')
    if name == 'avatar_walk' and not (('direction' in arguments and 'x' not in arguments) or
                                     ('x' in arguments and 'direction' not in arguments and 'distance' not in arguments)):
        raise ValueError('Provide direction and optional distance, or absolute x; do not mix them.')


class AvatarError(ValueError):
    def __init__(self, code, message, next_action=None):
        super().__init__(message)
        self.code, self.next_action = code, next_action

    def result(self):
        return dict(code=self.code, message=str(self), next_action=self.next_action)


class CompanionRejection(AvatarError):
    pass


class CompanionUnavailable(ConnectionError):
    code = 'companion_unavailable'


class CompanionDisconnected(ConnectionError):
    code = 'session_lost'


class CompanionClient:
    """One persistent connection identifies one agent; no side-effect retries."""
    def __init__(self, path=None, *, connect_timeout=1):
        self.path = path or companion_socket_path()
        self.socket = None
        self.lock = threading.RLock()
        self.buffer = bytearray()
        self.next_id = 1
        self.connect_timeout = connect_timeout

    def connect(self):
        deadline = time.monotonic() + self.connect_timeout
        while True:
            candidate = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            candidate.settimeout(max(.05, min(3, deadline-time.monotonic())))
            try:
                candidate.connect(self.path)
            except OSError as error:
                candidate.close()
                if time.monotonic() >= deadline:
                    raise CompanionUnavailable('Cannot reach the companion. Start domovushka --external-agent, then try again. No command was sent.') from error
                time.sleep(min(.1, max(0, deadline-time.monotonic())))
            else:
                self.socket = candidate
                return

    def call(self, name, arguments):
        validate_call(name, arguments)
        with self.lock:
            try:
                if self.socket is None:
                    self.connect()
                request_id = self.next_id
                self.next_id += 1
                payload = json.dumps(dict(id=request_id, tool=name, arguments=arguments), allow_nan=False).encode() + b'\n'
                if len(payload) > MAX_MESSAGE:
                    raise ValueError('Presentation request is too large.')
                self.socket.sendall(payload)
                deadline = time.monotonic() + 3
                while b'\n' not in self.buffer:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError('Companion response timed out.')
                    self.socket.settimeout(remaining)
                    chunk = self.socket.recv(65536)
                    if not chunk:
                        raise ConnectionError('Companion disconnected.')
                    self.buffer.extend(chunk)
                    if len(self.buffer) > MAX_RESPONSE:
                        raise ValueError('Companion response exceeded its limit.')
                line, _, rest = self.buffer.partition(b'\n')
                self.buffer = bytearray(rest)
                response = json.loads(line)
                if not isinstance(response, dict) or response.get('id') != request_id:
                    raise ValueError('Invalid companion response.')
                if 'error' in response:
                    raise CompanionRejection(response.get('error_code', 'request_rejected'), response['error'], response.get('next_action'))
                return response['result']
            except CompanionUnavailable:
                raise
            except OSError as error:
                self.close()
                raise CompanionDisconnected('The companion connection was lost. The command may have run; it was not retried. Session job IDs are no longer valid. Check avatar_ready before new work.') from error
            except CompanionRejection:
                # Application rejections leave the session intact, retaining its job IDs.
                raise
            except (ValueError, KeyError, TypeError):
                self.close()
                raise ValueError('Invalid companion response; the session was closed.') from None

    def close(self):
        with self.lock:
            if self.socket is not None:
                self.socket.close()
                self.socket = None
            self.buffer.clear()
