"""Qt event-loop controller. All socket/process work is asynchronous."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import json
import hashlib
import math
from pathlib import Path
import time
from typing import Callable

from PySide6.QtCore import QObject, Property, QProcess, QSettings, QTimer, QUrl, Signal, Slot
from PySide6.QtNetwork import QLocalSocket
from .qt_speech import SpeechController
from .qt_chat import ChatController
from .animation_library import describe_animations
from .animation_config import FLAGS, load_properties, load_motion_properties, load_access_properties, save_properties
from .avatar_catalog import starter_avatars
from .qt_avatar_library import AvatarLibrary
from .qt_overlay_menu import OverlayMenuInput
from .qt_gem_menu import GemMenu
from .pose_routes import current_pose, transition_route
from .paths import default_socket_path, development_file, renderer_executable
from .presentation import PresentationQueue
from .visibility import AvatarVisibility
from .qt_shortcut import VisibilityShortcut
from .qt_walking import WalkingController
from .qt_runtime_power import RuntimePower


def local_path(value: str) -> Path:
    url = QUrl(value)
    if url.isLocalFile():
        return Path(url.toLocalFile()).resolve()
    return Path(value).expanduser().resolve()


def initial_state() -> dict:
    return dict(model_loaded=False, model_path="", animation_path="", playing=False,
                animation_index=-1, time=0.0, duration=0.0, speed=1.0, loop=False,
                backend="legacy", ozz_available=False, frame_rate=0.0, visible=True, suspended=False,
                always_on_top=False, auto_resize=True, scale=1.0, shader="anime",
                lip_sync=True, correction=0, expressions=[], clips=[],
                spring=dict(stiffness=1.0, drag=1.0, gravity=1.0, cloth_mode=False,
                            cloth_stiffness=0.35, cloth_drag=1.2, cloth_gravity=1.0, cloth_taper=0.6),
                blend=dict(duration=0.45, seam=0.45, groups=[1.0]*9, active=False, progress=0),
                physics=dict(garment_collisions=True, garment_chains=0, arm_colliders=0, generated_arm_colliders=0, contacts=0, unresolved_contacts=0, max_penetration=0, garment_arm_penetration=0, steps=0, dropped_time=0),
                foot_lock=dict(enabled=True, supported=0, pelvis_offset=0,
                               left=dict(supported=False, planted=False, weight=0, error=0),
                               right=dict(supported=False, planted=False, weight=0, error=0)),
                blink=dict(enabled=False, rate=14.0, duration=150.0),
                camera=dict(azimuth=3.14, polar=1.57, dist=3.0))


@dataclass
class Job:
    label: str
    commands: deque
    done: Callable | None = None
    poll: bool = False
    failed: Callable | None = None
    guard: Callable | None = None
    animation_path: str = ''
    preview: bool = False


class Controller(QObject):
    changed = Signal()
    stateChanged = Signal()
    libraryChanged = Signal()
    logChanged = Signal()
    operationFinished = Signal(str)
    studioRequested = Signal()
    overlayMenuRequested = Signal("QVariantMap")
    quitRequested = Signal()

    def __init__(self, socket_path=None, *, attach=False,
                 model=None, animation_dir=None, settings=None, show_studio=False, window_backend="auto", avatar_dir=None, renderer_settings=None, external_agent=None, parent=None):
        super().__init__(parent)
        self._settings = settings if settings is not None else QSettings()
        self._external_agent = (self._settings.value('chat/source', 'builtin') == 'external' if external_agent is None else external_agent)
        if external_agent is not None:
            self._settings.setValue('chat/source', 'external' if external_agent else 'builtin')
        self._socket_path = socket_path if socket_path is not None else default_socket_path()
        self._renderer_settings = renderer_settings
        self._attach = attach
        self._state = initial_state()
        self._connected = False
        self._status = "Disconnected"
        self._error = ""
        self._logs = deque(maxlen=200)
        self._starter_avatars = starter_avatars(writable=True)
        # The gallery order is independent of the first-run avatar.
        starter = next((entry for entry in self._starter_avatars if Path(entry['path']).name == 'vespa.vrm'),
                       self._starter_avatars[0] if self._starter_avatars else None)
        default_model = development_file('test.vrm')
        if starter and (default_model is None or not default_model.is_file()):
            default_model = Path(starter['path'])
        default_folder = development_file('animation')
        if default_folder is None:
            default_folder = Path(starter['animations']) if starter else Path.home()
        if default_model is None:
            default_model = Path.home() / 'avatar.vrm'
        self._model = str(local_path(model or self._settings.value("model", str(default_model))))
        self._folder = str(local_path(animation_dir or self._settings.value("animations", str(default_folder))))
        self._audio = str(self._settings.value("audio", str(development_file('test.wav') or '')))
        self._files = []
        self._animation_versions = {}
        self._preview_path = ''
        self._selected = -1
        self._jobs = deque()
        self._job = None
        self._pending = None
        self._next_id = 1
        self._buffer = bytearray()
        self._starting = False
        self._owns_process = False
        self._initialised = False
        self._initial_animation_override=animation_dir is not None
        self._requested_avatar = False
        self._chat_request_seq = None
        self._menu_request_seq = None
        self._native_menu_request_seq = None
        self._studio_request_seq = None
        self._visibility_request_seq = None
        self._overlay_menu_input = None
        # Remember whether Studio was open on exit; first launch opens Studio.
        if show_studio:
            self._studio_visible = True
        elif attach:
            self._studio_visible = False
        elif self._settings.contains('studio/visible'):
            self._studio_visible = bool(self._settings.value('studio/visible', False, type=bool))
        else:
            self._studio_visible = not self._settings.contains('model')
        self._quitting = False
        self._closing = False
        self._deadline = 0
        self._tuning = {}
        self._motion = None
        self._motion_generation = 0
        self._state_revision = 0
        self._idle_cursor = 0
        self._socket = QLocalSocket(self)
        self._socket.setReadBufferSize(1024 * 1024)
        self._socket.connected.connect(self._transport_connected)
        self._socket.disconnected.connect(self._disconnected)
        self._socket.readyRead.connect(self._read)
        self._socket.errorOccurred.connect(self._socket_error)
        self._window_backend = window_backend
        self._process = QProcess(self)
        self._process.setProcessChannelMode(QProcess.MergedChannels)
        self._process.readyReadStandardOutput.connect(self._read_process_log)
        self._process.finished.connect(self._process_finished)
        self._process.errorOccurred.connect(self._process_error)
        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.timeout.connect(self._timed_out)
        self._retry = QTimer(self)
        self._retry.setInterval(200)
        self._retry.timeout.connect(self._attempt_connect)
        self._poll = QTimer(self)
        self._poll.setInterval(250)
        self._poll.timeout.connect(self.refresh)
        self._motion_end = QTimer(self)
        self._motion_end.setSingleShot(True)
        self._motion_end.timeout.connect(self.refresh)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(100)
        self._debounce.timeout.connect(self._flush_tuning)
        self._speech = SpeechController(self._settings, self._queue, lambda: self._connected, self)
        self._chat = ChatController(self, self._settings, self)
        self.presentations = PresentationQueue(self)
        self.visibility = AvatarVisibility(self)
        self._visibility_shortcut = VisibilityShortcut(self)
        self.walking = WalkingController(self)
        self.power = RuntimePower(self)
        self._gem_menu = GemMenu(self)
        self._avatars = AvatarLibrary(self, root=avatar_dir)
        self._avatars.removed.connect(self._avatar_removed)
        self.scanAnimations()

    connected = Property(bool, lambda self: self._connected, notify=changed)
    externalAgent = Property(bool, lambda self: self._external_agent, notify=changed)
    avatarShown = Property(bool, lambda self: self.visibility.wanted, notify=changed)
    visibilityPhase = Property(str, lambda self: self.visibility.phase, notify=changed)
    visibilityShortcut = Property(QObject, lambda self: self._visibility_shortcut, constant=True)
    gemMenu = Property(QObject, lambda self: self._gem_menu, constant=True)
    runtimeEnabled = Property(bool, lambda self: not self.power.blocked, notify=changed)
    runtimePhase = Property(str, lambda self: self.power.phase, notify=changed)

    @Slot(bool)
    def setRuntimeEnabled(self, enabled):
        try:self.power.change(enabled)
        except ValueError as error:self._fail(str(error))

    @Slot()
    def toggleAvatar(self):
        try:
            if self.power.blocked:
                self.power.change(True, show=True)
                return
            self.visibility.change(not self.visibility.wanted)
        except ValueError as error:
            self._fail(str(error))

    @Slot()
    def hideAvatar(self):
        try:
            self.visibility.change(False)
        except ValueError as error:
            self._fail(str(error))

    @Slot()
    def summonAvatar(self):
        try:
            if self.power.blocked:
                self.power.change(True, show=True)
                return
            self.visibility.change(True)
        except ValueError as error:
            self._fail(str(error))

    @Slot(bool)
    def setExternalAgent(self, enabled):
        if self._external_agent == enabled:
            return
        self.presentations.cancel_all(reason='conversation_mode_changed')
        self._chat.stop()
        self.walking.cancel_current(restore=True, reason='conversation_mode_changed')
        self._external_agent = enabled
        self._settings.setValue('chat/source', 'external' if enabled else 'builtin')
        self.changed.emit()

    @Slot()
    def stopExternalPresentations(self):
        self.presentations.cancel_all(reason='studio_stop')
        self.walking.cancel_current(restore=True, reason='studio_stop')
    busy = Property(bool, lambda self: bool(self._jobs) or (self._job is not None and not self._job.poll), notify=changed)
    status = Property(str, lambda self: self._status, notify=changed)
    lastError = Property(str, lambda self: self._error, notify=changed)
    socketPath = Property(str, lambda self: self._socket_path, notify=changed)
    modelPath = Property(str, lambda self: self._model, notify=changed)
    audioPath = Property(str, lambda self: self._audio, notify=changed)
    animationFolder = Property(str, lambda self: self._folder, notify=libraryChanged)
    animationFiles = Property("QVariantList", lambda self: self._files, notify=libraryChanged)
    llmAnimationCount = Property(int, lambda self: sum(f['enabled'] and f["llm_enabled"] and not f.get('config_error') for f in self._files), notify=libraryChanged)
    enabledAnimationCount = Property(int, lambda self: sum(f['enabled'] for f in self._files), notify=libraryChanged)
    previewAnimationPath = Property(str, lambda self: self._preview_path, notify=changed)
    selectedAnimation = Property(int, lambda self: self._selected, notify=libraryChanged)
    state = Property("QVariantMap", lambda self: self._state, notify=stateChanged)
    logText = Property(str, lambda self: "\n".join(self._logs), notify=logChanged)
    ownsServer = Property(bool, lambda self: self._owns_process, notify=changed)
    speech = Property(QObject, lambda self: self._speech, constant=True)
    chat = Property(QObject, lambda self: self._chat, constant=True)
    starterAvatars = Property('QVariantList',lambda self:self._starter_avatars,constant=True)
    avatars = Property(QObject, lambda self: self._avatars, constant=True)
    studioVisible = Property(bool, lambda self: self._studio_visible, notify=changed)

    @Slot(QObject)
    def registerOverlayMenu(self, window):
        if self._overlay_menu_input:self._overlay_menu_input.close()
        self._overlay_menu_input = OverlayMenuInput(window)

    def _set_studio_visible(self, visible, *, remember=True):
        self._studio_visible = bool(visible)
        if remember and not self._attach:
            self._settings.setValue('studio/visible', self._studio_visible)
            self._settings.sync()
        self.changed.emit()
        if self._studio_visible:
            self.studioRequested.emit()

    @Slot()
    def showStudio(self):
        self._set_studio_visible(True)

    @Slot()
    def hideStudio(self):
        self._set_studio_visible(False)

    @Slot()
    def quitApplication(self):
        if self._quitting:
            return
        self._quitting = True
        if not self._attach:
            self._settings.setValue('studio/visible', self._studio_visible)
            self._settings.sync()
        self._invalidate_motion()
        self._chat.stop()
        self._speech.stop()
        if self._connected:
            # Explicit Quit also stops an attached renderer; simply closing a
            # controller window never does.
            self._queue([{"action": "shutdown"}], "Quit companion",
                        done=lambda _reply: self.quitRequested.emit(),
                        failed=self._quit_failed, priority=True)
        else:
            self.quitRequested.emit()

    def _quit_failed(self, message):
        self._quitting = False
        self._fail(message)

    def _log(self, message):
        self._logs.append(message)
        self.logChanged.emit()

    def _fail(self, message):
        self._error = message
        self._log(message)
        self._set_studio_visible(True, remember=False)

    @Slot()
    def clearError(self):
        self._error = ""
        self.changed.emit()

    @Slot()
    def connectRuntime(self):
        self.disconnectRuntime()
        self._closing = False
        self._starting = True
        self._initialised = False
        self._deadline = time.monotonic() + 15
        self._status = "Connecting…"
        self._error = ""
        self.changed.emit()
        self._retry.start()
        self._attempt_connect()

    def _attempt_connect(self):
        if time.monotonic() > self._deadline:
            self._retry.stop()
            self._starting = False
            self._fail("Runtime did not become ready. See the log, or start vrm-overlay manually.")
            self._status = "Disconnected"
            self.changed.emit()
            return
        if self._socket.state() == QLocalSocket.UnconnectedState:
            self._socket.connectToServer(self._socket_path)

    def _socket_error(self, _error):
        if self._quitting and self._socket.error()==QLocalSocket.PeerClosedError:
            return  # The renderer may close immediately after acknowledging Quit.
        if self._starting and self._socket.error() in (
            QLocalSocket.ServerNotFoundError, QLocalSocket.ConnectionRefusedError
        ):
            if self._attach:
                self._starting = False
                self._retry.stop()
                self._fail(f"No runtime at {self._socket_path}. Start it first or launch without --attach.")
                self._status = "Disconnected"
                self.changed.emit()
            elif self._process.state() == QProcess.NotRunning and not self._owns_process:
                binary = Path(renderer_executable())
                if not binary.is_file():
                    self._retry.stop()
                    self._starting = False
                    self._fail("Renderer not found. Install vrm-overlay or build the checkout with make.")
                    return
                self._owns_process = True
                arguments = ["--socket", self._socket_path, "--window-backend", self._window_backend]
                if self._renderer_settings:
                    arguments.extend(["--settings", str(self._renderer_settings)])
                self._process.start(str(binary), arguments)
                self._status = "Starting renderer…"
                self.changed.emit()
            return
        if not self._closing:
            self._fail(self._socket.errorString())

    def _transport_connected(self):
        self._native_menu_request_seq = None
        self._gem_menu._last_sent = ''
        self._chat_request_seq = None
        self._menu_request_seq = None
        self._studio_request_seq = None
        self._retry.stop()
        self._starting = False
        self._buffer.clear()
        self._status = "Checking runtime…"
        self.changed.emit()
        self._queue([{"action": "get_state"}], "Connect", self._became_ready, poll=True)

    def _became_ready(self, response):
        if not self._update_state(response):
            self.disconnectRuntime()
            return
        self._connected = True
        self._stop_disabled_animations({f['path'] for f in self._files if not f['enabled']})
        self._status = "Connected"
        self._poll.start()
        self.changed.emit()
        if self._requested_avatar:
            self._requested_avatar = False
            self._initialised = True
            self._start_avatar(self._model)
        elif self._owns_process and not self._initialised:
            self._initialised = True
            if not self._state["model_loaded"] and Path(self._model).is_file():
                self._start_avatar(self._model,keep_animation_folder=self._initial_animation_override)
        if not self._state["model_loaded"] and not Path(self._model).is_file():
            self.showStudio()

    @Slot()
    def disconnectRuntime(self):
        self.power.disconnected()
        if self.walking.busy and self._socket.state() == QLocalSocket.ConnectedState:
            identifier = self.walking.active['id']
            self._socket.write((json.dumps(dict(action='cancel_walk', motion_id=identifier))+'\n').encode())
            self._socket.flush()
        self._preview_path = ''
        self._invalidate_motion()
        self._chat.stop()
        if self._speech.busy and self._socket.state() == QLocalSocket.ConnectedState:
            self._socket.write(b'{"action":"audio_cancel"}\n')
            self._socket.flush()
        self._speech.stop(send_cancel=False)
        self._retry.stop()
        self._poll.stop()
        self._timeout.stop()
        self._debounce.stop()
        self._tuning.clear()
        self._jobs.clear()
        self._job = self._pending = None
        self._starting = False
        self._connected = False
        if self.walking.active:
            self.walking.finish(self.walking.active, 'cancelled')
        self._socket.abort()
        self._status = "Disconnected"
        self.changed.emit()

    def _disconnected(self):
        was_connected = self._connected
        self.disconnectRuntime()
        if self._quitting and not self._closing:
            self.quitRequested.emit()
        elif was_connected and not self._closing:
            self._fail("Runtime disconnected. Reconnect to continue.")

    def _process_finished(self, code, _status):
        self._owns_process = False
        if self._quitting or (not self._closing and code == 0):
            self.quitRequested.emit()
        elif not self._closing:
            self.disconnectRuntime()
            self._fail(f"Renderer exited (status {code}). See the log.")
        self.changed.emit()

    def _process_error(self, _error):
        if not self._closing:
            self._owns_process = False
            self.disconnectRuntime()
            self._fail(self._process.errorString())

    def _read_process_log(self):
        output = bytes(self._process.readAllStandardOutput()).decode(errors="replace")
        for line in output.splitlines():
            self._log(line)

    def _queue(self, commands, label, done=None, poll=False, failed=None, guard=None, priority=False, preview=False):
        if len(self._jobs) >= 32:
            message = "Too many queued actions; wait for the current operation."
            failed(message) if failed else self._fail(message)
            return
        commands = deque(commands)
        path = next((c['path'] for c in commands if c['action'] == 'load_animation'), '')
        if path and not preview:
            version = self._animation_versions.get(path, 0)
            caller_guard = guard
            guard = lambda: (self._animation_is_enabled(path) and self._animation_versions.get(path, 0) == version
                             and (caller_guard is None or caller_guard()))
        job = Job(label, commands, done, poll, failed, guard, path, preview)
        if priority:
            self._jobs.appendleft(job)
        else:
            self._jobs.append(job)
        self._advance()

    def _advance(self):
        if self._pending is not None:
            return
        if self._job is None:
            if not self._jobs:
                self.changed.emit()
                return
            self._job = self._jobs.popleft()
        if self._job.guard is not None and not self._job.guard():
            self._job = None
            self._advance()
            return
        if not self._job.commands:
            job = self._job
            self._job = None
            if not job.poll:
                self._status = "Connected"
                self._error = ""
                self.operationFinished.emit(job.label)
                self.refresh()
            self._advance()
            return
        payload = dict(self._job.commands.popleft())
        request_id = self._next_id
        self._next_id += 1
        payload["id"] = request_id
        self._pending = request_id
        if not self._job.poll:
            self._status = self._job.label + "…"
        data = (json.dumps(payload, allow_nan=False) + "\n").encode()
        if self._socket.write(data) != len(data):
            self._timed_out()
            return
        # The socket exists before native GL/shader initialization completes.
        # First-launch driver setup can outlast an ordinary control request.
        startup = payload['action'] == 'get_state' and not self._connected
        self._timeout.start(30000 if startup or payload["action"] in ("load", "load_animation") else 3000)
        self.changed.emit()

    def _read(self):
        self._buffer.extend(bytes(self._socket.readAll()))
        if len(self._buffer) > 1024 * 1024:
            self._fail("Runtime response exceeded the size limit.")
            self.disconnectRuntime()
            return
        while b"\n" in self._buffer:
            line, _, rest = self._buffer.partition(b"\n")
            self._buffer = bytearray(rest)
            try:
                response = json.loads(line)
                if not isinstance(response, dict):
                    raise ValueError("Response is not an object")
            except (ValueError, UnicodeError):
                self._fail("Invalid response from runtime.")
                self.disconnectRuntime()
                return
            if response.get("id") != self._pending:
                continue
            self._timeout.stop()
            self._pending = None
            if response.get("status") != "ok":
                label = self._job.label
                failed = self._job.failed
                self._job = None  # Abort the rest of this transaction.
                message = f"{label}: {(response.get('error') or {}).get('message', 'Command failed')}"
                failed(message) if failed else self._fail(message)
                self._status = "Connected" if self._connected else "Disconnected"
                self._advance()
                continue
            if not self._job.commands and self._job.done:
                self._job.done(response)
            self._advance()

    def _timed_out(self):
        label = self._job.label if self._job else "Request"
        self.disconnectRuntime()
        self._fail(f"{label} timed out. The command may have run. Another controller may own this socket.")

    def _update_state(self, response):
        state = response.get("data", {})
        if not isinstance(state, dict) or state.get("api_version") != 1:
            self._fail("This runtime does not support the Qt controller. Rebuild with make.")
            return False
        previous_interaction = self._state.get('user_interaction_seq')
        self._state = state
        if previous_interaction is not None and state.get('user_interaction_seq', previous_interaction) != previous_interaction:
            reason = state.get('user_interaction_reason') or 'local_control'
            self.presentations.cancel_all(reason=reason)
            self.walking.cancel_current(restore=True, reason=reason)
        self._state_revision += 1
        self._schedule_motion_end()
        selected = next((i for i, f in enumerate(self._files) if f["path"] == state["animation_path"]), -1)
        if selected != self._selected:
            self._selected = selected
            self.libraryChanged.emit()
        self.stateChanged.emit()
        QTimer.singleShot(0, self._maybe_idle)
        sequence=state.get('menu_action_seq')
        if isinstance(sequence,int):
            previous,self._native_menu_request_seq=self._native_menu_request_seq,sequence
            if (previous is not None and sequence!=previous and
                    state.get('menu_action_context')==self._gem_menu.spec.get('context')):
                self._gem_menu.activate(state.get('menu_action_id',''))
        sequence = state.get('visibility_request_seq')
        if isinstance(sequence, int):
            previous, self._visibility_request_seq = self._visibility_request_seq, sequence
            if previous is not None and sequence != previous:
                self.toggleAvatar()
        sequence = state.get("chat_request_seq")
        if isinstance(sequence, int):
            previous, self._chat_request_seq = self._chat_request_seq, sequence
            if previous is not None and sequence != previous:
                self._chat.openNearCursor()
        sequence = state.get("studio_request_seq")
        if isinstance(sequence, int):
            previous, self._studio_request_seq = self._studio_request_seq, sequence
            if previous is not None and sequence != previous:
                self.showStudio()
        sequence = state.get("overlay_menu_seq")
        if isinstance(sequence, int):
            previous, self._menu_request_seq = self._menu_request_seq, sequence
            if previous is not None and sequence != previous:
                # X11 reports native pixels; QML windows use Qt's logical screen
                # coordinates (different on scaled/mixed-DPI desktops).
                from PySide6.QtGui import QCursor, QGuiApplication
                point = QCursor.pos()
                screen = QGuiApplication.screenAt(point) or QGuiApplication.primaryScreen()
                anchor = dict(x=point.x(), y=point.y())
                if screen:
                    rect = screen.availableGeometry()
                    anchor.update(left=rect.left(),top=rect.top(),right=rect.right()+1,bottom=rect.bottom()+1)
                self.overlayMenuRequested.emit(anchor)
        return True

    @Slot()
    def refresh(self):
        if self._connected and not self._jobs and self._job is None:
            self._queue([{"action": "get_state"}], "Refresh", self._update_state, poll=True)

    @Slot(str, "QVariantMap")
    def command(self, action, values):
        if not self._connected:
            self._fail("Connect to the renderer first.")
            return
        if (action in ('play', 'blend_to', 'set_animation', 'set_time', 'set_playback') and
                not self._animation_is_enabled(self._state['animation_path']) and self._preview_path != self._state['animation_path']):
            self._fail('Click the animation name to preview it, or enable it for automatic use.')
            return
        if action in ('load', 'unload', 'load_animation'):
            self._preview_path = ''
        if action == 'set_expression':
            self.presentations.cancel_all()
        if action in ("play", "pause", "set_time", "set_playback", "set_animation", "blend_to", "load_animation", "load", "unload"):
            self.presentations.cancel_all()
            self._invalidate_motion()
            self._chat.stop()
        if self._tuning:
            self._flush_tuning()
        self._queue([dict(values, action=action)], action.replace("_", " ").capitalize())

    @Slot(str, str, float)
    def tune(self, action, key, value):
        if (action in ('set_time', 'set_playback') and not self._animation_is_enabled(self._state['animation_path'])
                and self._preview_path != self._state['animation_path']):
            return
        if self._connected:
            self._tuning.setdefault(action, {})[key] = value
            self._debounce.start()

    def _flush_tuning(self):
        self._debounce.stop()
        changes, self._tuning = self._tuning, {}
        for action, values in changes.items():
            self.command(action, values)

    @Slot(str)
    def loadModel(self, path):
        model = local_path(path)
        if not model.is_file():
            self._fail(f"Model file does not exist: {model}")
            return
        self.presentations.cancel_all()
        self._model = str(model)
        self._chat.stop()
        self._settings.setValue("model", self._model)
        self.changed.emit()
        self._start_avatar(self._model)

    @Slot(str, str)
    def useAvatar(self, path, rig):
        """Activate a library entry, including while the renderer is disconnected."""
        model = local_path(path)
        if not model.is_file():
            self._fail(f"Model file does not exist: {model}")
            return
        self.presentations.cancel_all()
        # Don't apply the bundled fox's node animations to a newly imported human.
        generic_folders = {e['animations'] for e in self._starter_avatars if e['rig'] == 'generic'}
        managed_generic = Path(self._avatars.folder) / 'generic-animations'
        if rig == 'humanoid' and (self._folder in generic_folders or Path(self._folder).is_relative_to(managed_generic)):
            human = next((e for e in self._starter_avatars if e['rig'] == 'humanoid'), None)
            if human:
                self._folder = human['animations']
                self.scanAnimations()
        elif rig == 'generic' and not any(e['path'] == str(model) for e in self._starter_avatars):
            # Generic rigs need their own node animations; begin with an empty library.
            folder = Path(self._avatars.folder) / 'generic-animations' / hashlib.sha256(str(model).encode()).hexdigest()
            folder.mkdir(parents=True, exist_ok=True)
            self._folder = str(folder)
            self.scanAnimations()
        self._model = str(model)
        self._settings.setValue('model', self._model)
        self._settings.setValue('animations', self._folder)
        self.changed.emit()
        if self._connected:
            self._start_avatar(self._model)
        else:
            self._requested_avatar = True
            self.connectRuntime()

    def _avatar_removed(self, _identity, path):
        """The renderer owns loaded mesh data; replace an erased active source.

        Imports are independent copies. Deletion never modifies a source download
        or animation library, and a disconnected controller must stay disconnected.
        """
        live = self._state.get('model_path') if self._state.get('model_loaded') else ''
        if path not in (self._model, live):
            return
        if live and live != path and Path(live).is_file():
            # Keep an attached renderer's different live avatar, while repairing
            # a saved selection that referred to the removed library copy.
            self._model = live
            self._requested_avatar = False
            self._settings.setValue('model', live)
            self._settings.sync()
            self.changed.emit()
            return
        visible = self.visibility.wanted
        self.presentations.cancel_all()
        self._chat.stop()
        self._speech.stop()
        self._invalidate_motion()
        self._preview_path = ''
        fallback = next((e for e in self._starter_avatars if e['rig']=='humanoid' and Path(e['path']).is_file()), None)
        fallback = fallback or next((e for e in self._starter_avatars if Path(e['path']).is_file()), None)
        self._model = fallback['path'] if fallback else ''
        self._requested_avatar = bool(fallback and not self._connected)
        if fallback:
            self._settings.setValue('model', self._model)
        else:
            self._settings.remove('model')
        self._settings.sync()
        if self._connected:
            if fallback:
                self._start_avatar(self._model, visible=visible)
            else:
                self.visibility.generation += 1
                self.visibility.timer.stop()
                self.visibility.phase = 'visible' if visible else 'hidden'
                self._queue([dict(action='unload')], 'Remove current avatar')
        self.changed.emit()

    @Slot()
    def scanAnimations(self):
        folder = Path(self._folder)
        motion_keys=('entry_pose','exit_pose','floor_contact','loopable','config_error')
        old_motion={f['path']:tuple(f.get(k) for k in motion_keys) for f in self._files}
        old_enabled = {f['path']: f['enabled'] for f in self._files}
        previous = {(f["llm_id"], f["path"], f["loopable"], f["startup"], f["is_idle"]) for f in self._files if f['enabled'] and f["llm_enabled"]}
        key = self._animation_choices_key()
        saved = self._settings.value(key)
        try:
            choices = json.loads(str(saved)) if saved is not None else None
            if saved is not None and not isinstance(choices, dict):
                choices = {}
        except (ValueError, TypeError):
            choices = {}
        saved_enabled = self._settings.value(self._animation_enabled_key())
        try:
            # Existing sidebar checks become master states once, preserving what
            # the user currently sees. New libraries/files start enabled, with
            # LLM access still independently opt-in.
            enabled_choices = json.loads(str(saved_enabled)) if saved_enabled is not None else dict(choices or {})
            if not isinstance(enabled_choices, dict): enabled_choices = {}
        except (ValueError, TypeError):
            enabled_choices = {}
        try:
            files = [dict(name=p.stem, file=p.name, path=str(p.resolve()), **(load_properties(p) | load_motion_properties(p) | load_access_properties(p)))
                           for p in sorted(folder.iterdir(), key=lambda p: p.name.casefold())
                           if p.is_file() and p.suffix.lower() in (".vrma", ".glb")] if folder.is_dir() else []
            self._files = describe_animations(files, choices, enabled_choices)
        except OSError as error:
            self._files = []
            self._fail(f"Cannot read animation folder: {error}")
        if folder.is_dir():
            # Remember the first scan too: subsequently added files stay opt-in.
            choices = dict(choices or {})
            choices.update({f["file"]: f["llm_enabled"] for f in self._files})
            self._settings.setValue(key, json.dumps(choices))
            enabled_choices.update({f['file']: f['enabled'] for f in self._files})
            self._settings.setValue(self._animation_enabled_key(), json.dumps(enabled_choices))
            self._settings.sync()
        current = {(f["llm_id"], f["path"], f["loopable"], f["startup"], f["is_idle"]) for f in self._files if f['enabled'] and f["llm_enabled"]}
        for path, enabled in old_enabled.items():
            if self._animation_is_enabled(path) != enabled or not any(f['path'] == path for f in self._files):
                self._animation_versions[path] = self._animation_versions.get(path, 0) + 1
        new_motion={f['path']:tuple(f.get(k) for k in motion_keys) for f in self._files}
        motion_changed=any(new_motion.get(path)!=value for path,value in old_motion.items())
        if current != previous or motion_changed:
            self._chat.stop()
            self._invalidate_motion()
        self._stop_disabled_animations({f['path'] for f in self._files if not f['enabled']})
        self._selected = next((i for i, f in enumerate(self._files) if f["path"] == self._state["animation_path"]), -1)
        self.libraryChanged.emit()

    def _animation_choices_key(self):
        digest = hashlib.sha256(self._folder.encode()).hexdigest()
        return "chat/animation_libraries/" + digest

    def _animation_enabled_key(self):
        return 'animations/enabled_libraries/' + hashlib.sha256(self._folder.encode()).hexdigest()

    def _animation_is_enabled(self, path):
        return next((f['enabled'] for f in self._files if f['path'] == path), True)

    def _stop_disabled_animations(self, paths):
        active = ((self._state['animation_path'] in paths and self._state['animation_path'] != self._preview_path) or
                  bool(self._job and not self._job.preview and self._job.animation_path in paths))
        was_idle = bool(self._motion and self._motion['mode'] == 'idle')
        followup = self._motion.get('followup') if self._motion else None
        if active or (followup and any(path in paths for path, _commands in followup[0])):
            self._invalidate_motion()
        if active:
            for action in ('set_time', 'set_playback'):
                self._tuning.pop(action, None)
            if not self._tuning:
                self._debounce.stop()
        if active and self._connected and (self._state['playing'] or self._job and self._job.animation_path in paths):
            token = self._motion_generation
            def paused(_reply):
                if was_idle and token == self._motion_generation and self._connected and not self._closing:
                    idle = self._choose_idle()
                    if idle:
                        self._queue_pose_motion(self._idle_commands(idle), 'Use enabled idle', idle['path'], 'idle')
            self._queue([dict(action='pause')], 'Disable animation', done=paused, priority=True)

    @Slot(int, bool)
    def setAnimationEnabled(self, index, enabled):
        if not 0 <= index < len(self._files) or self._files[index]['enabled'] == enabled:
            return
        entry = self._files[index]
        self._files[index] = dict(entry, enabled=enabled)
        self._animation_versions[entry['path']] = self._animation_versions.get(entry['path'], 0) + 1
        self._chat.stop()
        try:
            choices = json.loads(str(self._settings.value(self._animation_enabled_key(), '{}')))
            if not isinstance(choices, dict): choices = {}
        except (TypeError, ValueError):
            choices = {}
        choices.update({f['file']: f['enabled'] for f in self._files})
        self._settings.setValue(self._animation_enabled_key(), json.dumps(choices))
        self._settings.setValue('animations', self._folder)
        self._settings.sync()
        self._stop_disabled_animations({entry['path']} if not enabled else set())
        self.libraryChanged.emit()

    @Slot(int, bool)
    def setAnimationLlmEnabled(self, index, enabled):
        if not 0 <= index < len(self._files):
            return
        if self._files[index]["llm_enabled"] == enabled:
            return
        entry = self._files[index]
        self.saveAnimationProperties(entry['path'], {key: entry[key] for key in FLAGS} | dict(llm_enabled=enabled))

    @Slot(str)
    def setAnimationFolder(self, path):
        folder = local_path(path)
        if not folder.is_dir():
            self._fail(f"Animation folder does not exist: {folder}")
            return
        self.presentations.cancel_all()
        self._folder = str(folder)
        self._preview_path = ''
        self._invalidate_motion()
        self._chat.stop()
        self._settings.setValue("animations", self._folder)
        self.scanAnimations()

    def _animation_commands(self, path, loop=None, duration=None):
        entry = next((f for f in self._files if f["path"] == path), None)
        loopable = entry["loopable"] if entry else True
        return [{"action": "load_animation", "path": path},
                {"action": "blend_to", "index": 0, "duration": self._state["blend"]["duration"] if duration is None else duration,
                 "loop": loopable if loop is None else loop and loopable},
                {"action": "play", "speed": self._state["speed"]}]

    @Slot(int)
    def playAnimation(self, index):
        """An explicit one-pass preview, independent of automatic permissions."""
        if not self._connected or not self._state["model_loaded"] or not 0 <= index < len(self._files):
            return
        self.presentations.cancel_all()
        self._invalidate_motion()
        self._chat.stop()
        self._flush_tuning()
        path = self._files[index]['path']
        self._preview_path = path
        token = self._motion_generation
        self.changed.emit()
        self._queue(self._animation_commands(path, loop=False), 'Preview ' + self._files[index]['name'],
                    preview=True, guard=lambda: token == self._motion_generation and self._connected and self._preview_path == path)

    @Slot(int)
    def stepAnimation(self, delta):
        if not self._files or not delta:
            return
        index = (self._selected + delta) % len(self._files) if self._selected >= 0 else 0
        self.playAnimation(index)

    @Slot(str, "QVariantMap", result=bool)
    def saveAnimationProperties(self, path, values):
        entry = next((f for f in self._files if f["path"] == path), None)
        if entry is None:
            self._fail("Choose an animation from the current library.")
            return False
        try:
            save_properties(path, values)
        except (OSError, ValueError, UnicodeError) as error:
            self._fail("Could not save animation properties: " + str(error))
            return False
        self._chat.stop()
        self._invalidate_motion()
        self.scanAnimations()
        if self._connected and self._state["animation_path"] == path:
            self._queue([{"action": "reload_animation_metadata"}], "Apply animation properties")
        self._error = ""
        self.changed.emit()
        return True

    def _invalidate_motion(self):
        self.walking.cancel_current()
        self._motion_end.stop()
        self._motion_generation += 1
        self._motion = None

    def _schedule_motion_end(self):
        self._motion_end.stop()
        owner, state = self._motion, self._state
        if (not owner or not self._connected or not state.get('playing') or state.get('loop') or
                owner['path'] != state.get('animation_path') or owner['model'] != state.get('model_path')):
            return
        speed = state.get('speed', 1)
        remaining = state.get('duration', 0) - state.get('time', 0)
        if speed > 0 and remaining > .0001 and math.isfinite(remaining / speed):
            # A completion snapshot should not wait for the 250 ms UI poll.
            delay = max(1, min(2147483647, math.ceil(remaining / speed * 1000)))
            self._motion_end.start(delay)

    def _idle_entries(self):
        return [f for f in self._files if f['enabled'] and f["is_idle"] and not f.get('is_exit') and not f.get("config_error")]

    def _choose_idle(self,pose=None):
        entries = self._idle_entries()
        pose=pose or current_pose(self._state,self._files)
        if pose is None:return None
        matching=[e for e in entries if e.get('entry_pose','standing')==pose and e.get('exit_pose','standing')==pose]
        entries=matching or [e for e in entries if transition_route(self._files,pose,e.get('entry_pose','standing')) is not None]
        if not entries:
            return None
        entry = entries[self._idle_cursor % len(entries)]
        self._idle_cursor += 1
        if len(entries) > 1 and entry["path"] == self._state["animation_path"]:
            entry = entries[self._idle_cursor % len(entries)]
            self._idle_cursor += 1
        return entry

    def _idle_commands(self, entry):
        # With a pool, every idle gets one pass, even when it is loopable.
        # A lone looping idle can stay resident, avoiding needless reloads.
        peers=[e for e in self._idle_entries() if e.get('entry_pose','standing')==entry.get('entry_pose','standing')]
        return self._animation_commands(entry["path"], loop=len(peers) == 1 and entry["loopable"])

    @Slot()
    def resumeIdle(self):
        if not self._connected or not self._state["model_loaded"] or not self.visibility.wanted:
            return
        self._chat.stop()
        self._flush_tuning()
        idle = self._choose_idle()
        if idle:
            self._queue_pose_motion(self._idle_commands(idle), "Resume idle", idle["path"], "idle")
        else:
            self._fail("Enable an idle animation in the library and mark it as idle using its ⋯ properties.")

    def _queue_pose_motion(self,commands,label,path,mode,*,done=None,failed=None,guard=None):
        entry=next((e for e in self._files if e['path']==path),{})
        if not entry or not entry['enabled']:
            (failed or self._fail)('This animation is disabled or missing from the current library.')
            return
        if entry.get('config_error'):
            (failed or self._fail)('Fix the animation properties before using it automatically.')
            return
        pose=current_pose(self._state,self._files)
        start,end=entry.get('entry_pose','standing'),entry.get('exit_pose','standing')
        if start!=end and pose==end:
            if done and (guard is None or guard()):done(dict(status='ok',data=dict(already_in_pose=end)))
            return
        route=transition_route(self._files,pose,start) if pose is not None else None
        if route is None:
            (failed or self._fail)('No safe pose transition is available; finish the current transition or select a clip manually.')
            return
        steps=[(e['path'],self._animation_commands(e['path'],loop=False)) for e in route]+[(path,commands)]
        self._dispatch_pose_steps(steps,label,mode,done,failed,guard)

    def _dispatch_pose_steps(self,steps,label,mode,done,failed,guard):
        path,commands=steps[0]
        def started(reply):
            if len(steps)>1:
                self._motion['followup']=(steps[1:],label,mode,done,failed,guard)
            elif done:done(reply)
        self._queue_owned_motion(commands,label,path,'transition' if len(steps)>1 else mode,
                                 done=started,failed=failed,guard=guard)

    def _queue_owned_motion(self, commands, label, path, mode, *, model=None, done=None, failed=None, guard=None):
        self._preview_path = ''
        self.changed.emit()
        self._invalidate_motion()
        token = self._motion_generation
        expected_model = model or self._state["model_path"]
        current = lambda: token == self._motion_generation and self._connected and (guard is None or guard())
        def completed(reply):
            if current():
                self._motion = dict(path=path, model=expected_model, mode=mode, after_revision=self._state_revision)
                if done:
                    done(reply)
        def rejected(message):
            if current():
                self._motion = None
                (failed or self._fail)(message)
        self._queue(commands, label, done=completed, failed=rejected, guard=current)

    def _start_avatar(self, path, *, keep_animation_folder=False, visible=True):
        self.visibility.generation += 1
        self.visibility.wanted = visible
        self.visibility.phase = 'visible' if visible else 'hidden'
        self.visibility.timer.stop()
        self.changed.emit()
        self._preview_path = ''
        self._chat.stop()
        self._invalidate_motion()
        self._idle_cursor = 0
        profile=next((e for e in self._starter_avatars if e['path']==path),None)
        if profile and not keep_animation_folder and self._folder!=profile['animations']:
            self._folder=profile['animations']
            self.scanAnimations()
        self._settings.setValue("model", path)
        self._settings.setValue("animations", self._folder)
        if not self._attach:
            self._settings.setValue("studio/visible", self._studio_visible)
        startup = next((f for f in self._files if f['enabled'] and f["startup"] and not f.get('is_exit') and not f.get("config_error")), None)
        entry = startup or self._choose_idle('standing')
        commands = [{"action": "load", "path": path, "defer_show": entry is not None}]
        if profile and profile.get('camera'):
            camera=dict(profile['camera']);scale=self._state.get('scale',1)
            camera['dist']*=scale;camera['target']=[v*scale for v in camera['target']]
            commands.append(dict(action='set_camera',**camera))
        if self._state["ozz_available"]:
            commands.append({"action": "set_anim_backend", "backend": "ozz"})
        if entry:
            motion=self._animation_commands(entry["path"], loop=False, duration=0) if startup else self._idle_commands(entry)
            motion[1]['duration']=0
            commands.extend(motion)
        commands.append({"action": "auto_blink_enable", "enabled": True})
        commands.append(dict(action='set_visible', visible=visible))
        if entry:
            self._queue_owned_motion(commands, "Load avatar", entry["path"], "startup" if startup else "idle", model=path)
        else:
            token = self._motion_generation
            self._queue(commands, "Load avatar", guard=lambda: token == self._motion_generation and self._connected)

    def queueCharacterAnimation(self, commands, label, *, done=None, failed=None, guard=None):
        path = commands[0]["path"]
        self._queue_pose_motion(commands, label, path, "action", done=done, failed=failed, guard=guard)

    def _maybe_idle(self):
        if self.power.blocked:
            return
        if self.walking.busy:
            return
        owner = self._motion
        if owner is None or not self._connected or self.busy or self._closing or self._quitting:
            return
        if self._state_revision <= owner["after_revision"]:
            return  # Wait for a state snapshot taken after the play transaction.
        state = self._state
        if not state["model_loaded"] or state["model_path"] != owner["model"] or state["animation_path"] != owner["path"]:
            self._invalidate_motion()
            return
        if not state["playing"]:
            return
        if owner['mode'] == 'idle' and state['loop']:
            entry = next((f for f in self._files if f['path'] == owner['path']), None)
            peers = [f for f in self._idle_entries() if entry and f.get('entry_pose', 'standing') == entry.get('entry_pose', 'standing')]
            if len(peers) > 1:
                # Enabling another idle must let a formerly lone resident loop
                # finish its current pass so the expanded pool can take turns.
                self._queue([dict(action='set_playback', loop=False)], 'Update idle pool',
                            guard=lambda: self._motion is owner and self._connected)
                return
        finished = not state["loop"] and state["duration"] > 0 and state["time"] >= state["duration"] - 0.0001
        if owner.get('followup'):
            if finished:self._dispatch_pose_steps(*owner['followup'])
            return
        if owner['mode'] == 'exit' or not self.visibility.wanted:
            return
        if owner["mode"] == "action":
            if self._chat.busy or self._speech.busy or (not finished and not state["loop"]):
                return
        elif self._chat.busy or self._speech.busy or not finished:
            return
        idle = self._choose_idle()
        if idle:
            self._queue_pose_motion(self._idle_commands(idle), "Return to idle", idle["path"], "idle")
        else:
            self._invalidate_motion()

    @Slot(str)
    def playAudio(self, path):
        self.presentations.cancel_all()
        audio = local_path(path)
        if not audio.is_file():
            self._fail(f"Audio file does not exist: {audio}")
            return
        self._audio = str(audio)
        self._speech.stop()
        self._settings.setValue("audio", self._audio)
        self.changed.emit()
        self._queue([{"action": "play_audio_file", "path": self._audio}], "Play audio")

    @Slot()
    def shutdown(self):
        self._closing = True
        self.walking.timer.stop()
        if self._overlay_menu_input:self._overlay_menu_input.close()
        self.visibility.timer.stop()
        self._visibility_shortcut.shutdown()
        self._gem_menu.shutdown()
        self.presentations.cancel_all()
        self.presentations.timer.stop()
        self._avatars.shutdown()
        self._invalidate_motion()
        self._chat.shutdown()
        if self._speech.busy and self._socket.state() == QLocalSocket.ConnectedState:
            self._socket.write(b'{"action":"audio_cancel"}\n')
            self._socket.flush()
        self._speech.shutdown()
        self._poll.stop()
        self._retry.stop()
        if self._owns_process and self._process.state() != QProcess.NotRunning:
            if self._socket.state() == QLocalSocket.ConnectedState:
                self._socket.write(b'{"action":"shutdown"}\n')
                self._socket.flush()
            if not self._process.waitForFinished(1500):
                self._process.terminate()
                if not self._process.waitForFinished(1000):
                    self._process.kill()
                    self._process.waitForFinished(1000)
        self.disconnectRuntime()
