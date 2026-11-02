"""Companion-wide render/simulation suspension, independent of hide animations."""
from PySide6.QtCore import QObject


class RuntimePower(QObject):
    def __init__(self, runtime):
        super().__init__(runtime)
        self.runtime = runtime
        self.wanted = True
        self.phase = 'running'
        self.generation = 0
        self.saved_owner = None
        self.saved_idle = None
        self.restart_visibility = False
        self.show_on_resume = False
        runtime.stateChanged.connect(self.sync)

    @property
    def blocked(self):
        return not self.wanted or self.phase != 'running' or self.runtime.state.get('suspended', False)

    def status(self):
        r = self.runtime
        return dict(connected=r.connected, enabled=not r.state.get('suspended', False),
                    requested_enabled=self.wanted, phase=self.phase,
                    visible=bool(r.state.get('visible', True)), generation=self.generation)

    def sync(self):
        if self.phase in ('running', 'suspended'):
            self.wanted = not self.runtime.state.get('suspended', False)
            self.phase = 'running' if self.wanted else 'suspended'

    def change(self, enabled, *, show=False):
        r = self.runtime
        if not r.connected:
            raise ValueError('Connect to the companion first.')
        if type(enabled) is not bool:
            raise ValueError('Enabled must be boolean.')
        if enabled and show:
            self.show_on_resume = True
        if self.wanted == enabled and self.phase in ('running' if enabled else 'suspended',
                                                      'resuming' if enabled else 'suspending'):
            return self.status()
        if not enabled and self.phase == 'running':
            owner = r._motion
            self.saved_owner = dict(owner) if owner and owner['mode'] in ('idle', 'startup') else None
            walk = r.walking.active
            self.saved_idle = (walk['model'], walk['idle'], walk['saved_speed']) if walk else None
            self.restart_visibility = r.visibility.phase not in ('visible', 'hidden')
        self.generation += 1
        token = self.generation
        self.wanted = enabled
        self.phase = 'resuming' if enabled else 'suspending'
        if not enabled:
            r.presentations.cancel_all(reason='suspended')
            r.walking.cancel_current(reason='suspended')
            r.chat.stop()
            r.speech.stop()
            r._invalidate_motion()
            r.visibility.generation += 1
            r.visibility.timer.stop()
            r.visibility.phase = 'visible' if r.visibility.wanted else 'hidden'
        guard = lambda: token == self.generation and r.connected and not r._closing
        commands = [dict(action='set_suspended', suspended=not enabled)]
        if not enabled:
            # A cancelled entrance must remain hidden until its restarted
            # load/play transaction is ready, including the first resume frame.
            commands.append(dict(action='set_visible', visible=r.visibility.wanted and not self.restart_visibility))
        commands.append(dict(action='get_state'))

        def completed(reply):
            if not guard():return
            r._update_state(reply)
            self.phase = 'running' if enabled else 'suspended'
            if enabled:
                idle, self.saved_idle = self.saved_idle, None
                owner, self.saved_owner = self.saved_owner, None
                if self.show_on_resume or self.restart_visibility:
                    show_requested = self.show_on_resume
                    self.show_on_resume = self.restart_visibility = False
                    if r.visibility.wanted or show_requested:
                        r.visibility.phase = 'failed'  # Restart an interrupted entrance safely.
                        r.visibility.change(True)
                elif idle and idle[0] == r.state['model_path'] and r._animation_is_enabled(idle[1]):
                    motion = r._animation_commands(idle[1], loop=True)
                    motion[-1]['speed'] = idle[2]
                    r._queue_owned_motion(motion, 'Resume standing idle', idle[1], 'idle')
                elif owner and owner['model'] == r.state['model_path'] and owner['path'] == r.state['animation_path']:
                    r._motion = dict(owner, after_revision=r._state_revision)
                    r._schedule_motion_end()
            r.changed.emit()

        def failed(message):
            if guard():
                self.phase = 'failed'
                r._fail(message)

        r._queue(commands, 'Resume avatar' if enabled else 'Suspend avatar',
                 done=completed, failed=failed, guard=guard, priority=True)
        r.changed.emit()
        return self.status()

    def disconnected(self):
        self.generation += 1
        self.saved_owner = self.saved_idle = None
        self.show_on_resume = self.restart_visibility = False
        self.phase = 'running'
        self.wanted = True
