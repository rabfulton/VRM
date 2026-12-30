"""Optional Qt Quick tests. Socket/transport fixtures do not need a real display."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import base64
import struct
import subprocess
import sys
import threading
import wave

HAS_QT = importlib.util.find_spec("PySide6") is not None
if HAS_QT:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ["QT_QPA_PLATFORMTHEME"] = "basic"
    os.environ.setdefault("QT_QUICK_BACKEND", "software")
    from PySide6.QtCore import QObject, QPoint, QPointF, QSettings, QTimer, Qt, QUrl
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtNetwork import QLocalServer
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuick import QQuickItem
    from PySide6.QtQuickControls2 import QQuickStyle
    from PySide6.QtTest import QTest
    from vrm_overlay.qt_controller import Controller, initial_state
    ROOT = Path(__file__).resolve().parent.parent


@unittest.skipUnless(HAS_QT, "Install requirements-gui.txt for Qt Quick checks")
class QtControllerTests(unittest.TestCase):
    def test_runtime_suspend_resume_preserves_manual_playback_and_rejects_new_output(self):
        self.bridge._queue([dict(action='play',speed=1.3)],'Play')
        self.wait_for(lambda:not self.bridge.busy)
        self.bridge.power.change(False)
        self.wait_for(lambda:self.bridge.power.phase=='suspended' and not self.bridge.busy)
        self.assertTrue(self.state['suspended'])
        self.assertTrue(self.state['playing'])
        self.assertFalse(self.bridge.runtimeEnabled)
        self.assertFalse(self.bridge.power.status()['visible'])
        with self.assertRaisesRegex(ValueError,'Wake'):
            self.bridge.presentations.submit('agent',expression='joy')
        with self.assertRaisesRegex(ValueError,'Wake'):
            self.bridge.visibility.change(False)
        self.bridge.power.change(True)
        self.wait_for(lambda:self.bridge.runtimeEnabled and not self.bridge.busy)
        self.assertFalse(self.state['suspended'])
        self.assertTrue(self.state['playing'])
        self.assertEqual(self.state['speed'],1.3)

    def test_runtime_resume_keeps_a_manually_paused_avatar_paused(self):
        self.state['playing']=False
        self.bridge.power.change(False)
        self.wait_for(lambda:self.bridge.power.phase=='suspended' and not self.bridge.busy)
        self.bridge.power.change(True)
        self.wait_for(lambda:self.bridge.runtimeEnabled and not self.bridge.busy)
        self.assertFalse(self.state['playing'])
        self.assertFalse(any(c['action']=='play' for c in self.commands))

    def test_runtime_suspend_interrupts_queued_walk_and_resume_returns_to_idle(self):
        walking=self.ready_to_walk()
        job=walking.start('agent','left')
        self.bridge.power.change(False)
        self.wait_for(lambda:self.bridge.power.phase=='suspended' and not self.bridge.busy)
        self.assertEqual(walking.status('agent',job['id'])['state'],'cancelled')
        self.assertFalse(any(c['action']=='start_walk' for c in self.commands))
        self.bridge.power.change(True)
        self.wait_for(lambda:self.bridge.runtimeEnabled and not self.bridge.busy)
        self.assertEqual(self.state['animation_path'],walking.fallback_idle)
        self.assertTrue(self.state['playing'])

    def test_runtime_resume_preserves_hidden_visibility_and_local_summon_wakes(self):
        self.bridge.hideAvatar()
        self.wait_for(lambda:self.bridge.visibilityPhase=='hidden' and not self.bridge.busy)
        self.bridge.power.change(False)
        self.wait_for(lambda:self.bridge.power.phase=='suspended' and not self.bridge.busy)
        self.bridge.power.change(True)
        self.wait_for(lambda:self.bridge.runtimeEnabled and not self.bridge.busy)
        self.assertFalse(self.state['visible'])
        self.bridge.power.change(False)
        self.wait_for(lambda:self.bridge.power.phase=='suspended' and not self.bridge.busy)
        self.bridge.toggleAvatar()
        self.wait_for(lambda:self.bridge.runtimeEnabled and self.bridge.visibilityPhase=='visible' and not self.bridge.busy)
        self.assertTrue(self.state['visible'])

    def test_runtime_rapid_suspend_resume_discards_late_suspend_callbacks(self):
        self.bridge.power.change(False)
        self.bridge.power.change(True)
        self.wait_for(lambda:self.bridge.runtimeEnabled and not self.bridge.busy)
        self.assertFalse(self.state['suspended'])
        self.assertEqual(self.bridge.power.status()['phase'],'running')

    def test_runtime_suspend_during_entrance_restarts_hidden_until_ready(self):
        entrance,_=self.motion_library()
        self.bridge.hideAvatar()
        self.wait_for(lambda:self.bridge.visibilityPhase=='hidden' and not self.bridge.busy)
        self.bridge.summonAvatar()
        self.bridge.power.change(False)
        self.wait_for(lambda:self.bridge.power.phase=='suspended' and not self.bridge.busy)
        self.assertFalse(self.wanted_visible)
        snapshots=[]
        self.bridge.stateChanged.connect(lambda:snapshots.append(dict(self.bridge.state)))
        self.bridge.power.change(True)
        self.wait_for(lambda:self.bridge.runtimeEnabled and self.bridge.visibilityPhase=='visible' and not self.bridge.busy)
        resumed=next(s for s in snapshots if not s['suspended'])
        self.assertFalse(resumed['visible'],'An interrupted entrance exposed its old pose on resume')
        self.assertTrue(self.state['visible'])
        self.assertEqual(self.state['animation_path'],str(entrance))

    def test_runtime_suspend_during_exit_remains_hidden_after_resume(self):
        self.exit_library()
        self.bridge.hideAvatar()
        self.bridge.power.change(False)
        self.wait_for(lambda:self.bridge.power.phase=='suspended' and not self.bridge.busy)
        self.bridge.power.change(True)
        self.wait_for(lambda:self.bridge.runtimeEnabled and not self.bridge.busy)
        self.assertFalse(self.state['visible'])
        self.assertEqual(self.bridge.visibilityPhase,'hidden')

    def test_studio_log_power_control_can_resume_without_an_agent(self):
        self.load_qml()
        self.window.findChild(QQuickItem,'workspaceTabs').setProperty('currentIndex',5)
        QTest.qWait(20)
        self.click('runtimePowerButton')
        self.wait_for(lambda:self.bridge.power.phase=='suspended' and not self.bridge.busy)
        status=self.window.findChild(QQuickItem,'runtimeStatusLabel')
        self.wait_for(lambda:status.property('text')=='Suspended')
        self.assertEqual(self.window.findChild(QQuickItem,'runtimePowerButton').property('text'),'Resume avatar')
        self.click('runtimePowerButton')
        self.wait_for(lambda:self.bridge.runtimeEnabled and not self.bridge.busy)
        self.assertEqual(self.window.findChild(QQuickItem,'runtimePowerButton').property('text'),'Suspend avatar')
    def ready_to_walk(self):
        self.state.update(humanoid=True, avatar_height_pixels=300,
                          window=dict(x=300,y=200,width=200,height=500),
                          workarea=dict(x=0,y=0,width=1920,height=1080))
        self.bridge._update_state(dict(data=self.state.copy()))
        self.wait_for(lambda: not self.bridge.busy)
        self.bridge.setExternalAgent(True)
        return self.bridge.walking

    def test_user_drag_cancels_external_speech_and_walk_with_reason_through_settling(self):
        walking=self.ready_to_walk()
        self.state['user_interaction_seq']=0
        self.bridge._update_state(dict(data=self.state.copy()))
        result=walking.start('agent','right',100)
        self.wait_for(lambda:'walk' in self.state and not self.bridge.busy)
        presentation=self.bridge.presentations.submit('agent',expression='happy')
        self.state.update(user_interaction_seq=1,user_interaction_reason='user_drag')
        self.bridge._update_state(dict(data=self.state.copy()))
        self.wait_for(lambda:not walking.busy and not self.bridge.busy)
        self.assertEqual(walking.status('agent',result['id'])['reason'],'user_drag')
        self.assertEqual(walking.status('agent',result['id'])['state'],'cancelled')
        self.assertEqual(self.bridge.presentations.status('agent',presentation['id'])['reason'],'user_drag')

    def test_studio_stop_and_hide_report_distinct_cancellation_reasons(self):
        walking=self.ready_to_walk()
        result=walking.start('agent','right')
        self.bridge.stopExternalPresentations()
        self.wait_for(lambda:not walking.busy and not self.bridge.busy)
        self.assertEqual(walking.status('agent',result['id'])['reason'],'studio_stop')
        result=walking.start('agent','right')
        self.bridge.hideAvatar()
        self.wait_for(lambda:not walking.busy and not self.bridge.busy)
        self.assertEqual(walking.status('agent',result['id'])['reason'],'hidden')

    def test_walk_returns_job_id_and_waits_for_idle_blend_before_completion(self):
        walking = self.ready_to_walk()
        result = walking.start('agent', 'left', 200)
        self.assertEqual(result['state'], 'preparing')
        self.assertGreater(result['estimated_duration_seconds'], 0)
        self.wait_for(lambda: any(c['action'] == 'start_walk' for c in self.commands) and not self.bridge.busy)
        self.assertEqual(self.state['walk']['requested_distance'], -200)
        gait_load = next(c for c in self.commands if c['action']=='load_animation' and c['path']==walking.gait)
        self.assertIs(gait_load.get('neutral_facing'), True)
        self.assertEqual(self.bridge._motion['mode'], 'locomotion')
        with self.assertRaisesRegex(ValueError, 'session'):
            walking.status('stranger', result['id'])
        expression=self.bridge.presentations.submit('agent', expression='happy')
        self.wait_for(lambda:self.bridge.presentations.status('agent',expression['id'])['state']=='presenting')
        self.assertTrue(walking.busy)
        self.assertEqual(self.state['animation_path'],walking.gait)
        self.state['walk'].update(phase='completed', progress=1, remaining_seconds=0,
                                  actual_distance=-200, distance=-200)
        self.state['blend']['active'] = True
        self.bridge.refresh()
        self.wait_for(lambda: self.state['animation_path'] == walking.fallback_idle and not self.bridge.busy)
        self.assertEqual(walking.status('agent', result['id'])['state'], 'settling')
        self.state['blend']['active'] = False
        self.bridge.refresh()
        self.wait_for(lambda: walking.status('agent', result['id'])['state'] == 'completed')
        self.assertEqual(walking.status('agent', result['id'])['actual_distance'], -200)
        self.assertFalse(walking.busy)
        idle_load = [c for c in self.commands if c['action']=='load_animation'][-1]
        self.assertNotIn('neutral_facing', idle_load)

    def test_walk_cancel_before_start_discards_queued_start_and_restores_idle(self):
        walking = self.ready_to_walk()
        result = walking.start('agent', 'right')
        walking.cancel('agent', result['id'])
        self.wait_for(lambda: not walking.busy and not self.bridge.busy)
        self.assertEqual(walking.status('agent', result['id'])['state'], 'cancelled')
        self.assertFalse(any(c['action'] == 'start_walk' for c in self.commands))
        self.assertEqual(self.state['animation_path'], walking.fallback_idle)

    def test_walk_hide_cancels_without_late_idle_or_start(self):
        walking = self.ready_to_walk()
        result = walking.start('agent', 'left')
        self.bridge.hideAvatar()
        self.wait_for(lambda: self.bridge.visibilityPhase == 'hidden' and not self.bridge.busy and not walking.busy)
        self.assertEqual(walking.status('agent', result['id'])['state'], 'cancelled')
        self.assertFalse(any(c['action'] == 'start_walk' for c in self.commands))
        self.assertFalse(self.state['visible'])
        self.assertFalse(self.state['playing'])

    def test_walk_native_cancellation_restores_saved_speed_and_records_clamping(self):
        walking = self.ready_to_walk()
        self.state['speed'] = self.bridge._state['speed'] = 1.6
        result = walking.start('agent', 'right', 800)
        self.wait_for(lambda: 'walk' in self.state and not self.bridge.busy)
        self.state['walk'].update(phase='walking', distance=60, actual_distance=25, clamped=True,
                                  progress=.5, remaining_seconds=.7)
        self.bridge.refresh()
        self.wait_for(lambda: walking.status('agent', result['id'])['clamped'])
        status = walking.status('agent', result['id'])
        self.assertEqual(status['distance'], 60)
        self.assertEqual(status['actual_distance'], 25)
        self.state['walk']['phase'] = 'cancelled'
        self.bridge.refresh()
        self.wait_for(lambda: not walking.busy and not self.bridge.busy)
        self.assertEqual(walking.status('agent', result['id'])['state'], 'cancelled')
        self.assertEqual([c for c in self.commands if c['action'] == 'play'][-1]['speed'], 1.6)

    def test_walk_load_failure_is_terminal_and_does_not_start_travel(self):
        walking = self.ready_to_walk()
        self.fail_action = 'load_animation'
        result = walking.start('agent', 'right')
        self.wait_for(lambda: not walking.busy and not self.bridge.busy)
        self.assertEqual(walking.status('agent', result['id'])['state'], 'failed')
        self.assertFalse(any(c['action'] == 'start_walk' for c in self.commands))

    def test_walk_rejects_nonhumanoids_overlaps_and_nonstanding_pose(self):
        walking = self.ready_to_walk()
        self.bridge._state['humanoid'] = False
        with self.assertRaisesRegex(ValueError, 'humanoid'):
            walking.start('agent', 'left')
        self.bridge._state['humanoid'] = True
        for distance in (float('nan'), float('inf'), True, -10, 0, 1601):
            with self.assertRaises(ValueError):walking.start('agent', 'left', distance)
        walking.start('agent', 'left')
        with self.assertRaisesRegex(ValueError, 'current'):
            walking.start('agent', 'right')

    def test_walk_menu_operates_in_builtin_mode_and_manual_pause_wins(self):
        walking = self.ready_to_walk()
        self.bridge.setExternalAgent(False)
        self.bridge.gemMenu.activate('walk_right')
        self.assertTrue(walking.busy)
        identifier = walking.active['id']
        self.bridge.command('pause', {})
        self.wait_for(lambda:not walking.busy and not self.bridge.busy)
        self.assertEqual(walking.status('menu', identifier)['state'], 'cancelled')
        self.assertFalse(any(c['action'] == 'start_walk' for c in self.commands))
        self.assertFalse(self.state['playing'])

    def test_walk_completed_clock_waits_for_actual_window_arrival(self):
        walking = self.ready_to_walk()
        result = walking.start('agent', 'right', 100)
        self.wait_for(lambda:'walk' in self.state and not self.bridge.busy)
        self.state['walk'].update(phase='completed', progress=1, remaining_seconds=0,
                                  distance=100, actual_distance=80)
        self.bridge.refresh()
        self.wait_for(lambda:walking.status('agent', result['id'])['state']=='arriving')
        self.assertEqual(self.state['animation_path'], walking.gait)
        self.state['walk']['actual_distance'] = 100
        self.bridge.refresh()
        self.wait_for(lambda:not walking.busy)
        self.assertEqual(walking.status('agent', result['id'])['state'], 'completed')

    def test_walk_disconnect_immediately_releases_job_ownership(self):
        walking = self.ready_to_walk()
        result = walking.start('agent', 'left')
        self.wait_for(lambda:'walk' in self.state and not self.bridge.busy)
        self.bridge.disconnectRuntime()
        self.assertFalse(walking.busy)
        self.assertEqual(walking.status('agent', result['id'])['state'], 'cancelled')

    def test_absolute_walk_preserves_offscreen_destination_in_status(self):
        walking=self.ready_to_walk()
        result=walking.start('agent',x=2000)
        self.assertEqual(result['mode'],'absolute')
        self.assertEqual(result['start_x'],400)
        self.assertEqual(result['requested_x'],2000)
        self.wait_for(lambda:'walk' in self.state and not self.bridge.busy)
        command=next(c for c in self.commands if c['action']=='start_walk')
        self.assertEqual(command['x'],2000)
        self.assertNotIn('distance',command)
        self.state['walk'].update(phase='completed', progress=1, remaining_seconds=0,
                                  distance=1600,actual_distance=1600,clamped=False,
                                  start_x=400,requested_x=2000,target_x=2000,x=2000)
        self.state['window']['x']=1900
        self.bridge.refresh()
        self.wait_for(lambda:not walking.busy)
        status=walking.status('agent',result['id'])
        self.assertEqual(status['state'],'completed')
        self.assertEqual(status['x'],2000)
        self.assertEqual(status['target_x'],2000)
        self.assertFalse(status['clamped'])

    def test_absolute_walk_already_at_destination_and_small_moves_complete(self):
        walking=self.ready_to_walk()
        for x in (400,400.5):
            result=walking.start('agent',x=x)
            self.wait_for(lambda:self.state.get('walk',{}).get('id')==result['id'] and not self.bridge.busy)
            delta=x-400
            self.state['walk'].update(phase='completed',progress=1,remaining_seconds=0,
                                      requested_distance=delta,distance=delta,actual_distance=delta)
            self.bridge.refresh()
            self.wait_for(lambda:not walking.busy and not self.bridge.busy)
            self.assertEqual(walking.status('agent',result['id'])['state'],'completed')

    def test_absolute_walk_rejects_conflicting_or_invalid_arguments(self):
        walking=self.ready_to_walk()
        for kwargs in (dict(x=900,direction='right'),dict(x=900,distance=240),dict(x=True),dict(x=float('inf'))):
            with self.assertRaises(ValueError):walking.start('agent',**kwargs)
        capabilities=self.bridge.presentations.capabilities()['walking']
        self.assertEqual(capabilities['x'],400)
        self.assertEqual(capabilities['anchor'],'viewport_center')
        self.assertEqual(capabilities['modes'],['relative','absolute'])
        self.assertTrue(capabilities['absolute_offscreen'])
        self.assertTrue(capabilities['relative_clamped_to_workarea'])

    def test_walk_revoking_return_idle_stops_without_loading_disabled_clip(self):
        walking = self.ready_to_walk()
        self.bridge._files[0].update(is_idle=True, enabled=True, entry_pose='standing', exit_pose='standing')
        result = walking.start('agent', 'right')
        self.wait_for(lambda:'walk' in self.state and not self.bridge.busy)
        self.bridge.setAnimationEnabled(0, False)
        self.wait_for(lambda:not walking.busy)
        self.assertEqual(walking.status('agent', result['id'])['state'], 'cancelled')
        self.assertFalse(any(c['action']=='load_animation' and c['path']==str(self.files[0]) for c in self.commands))

    def test_hide_without_exit_then_summon_and_resume_idle(self):
        entrance, idle = self.motion_library()
        self.bridge.hideAvatar()
        self.wait_for(lambda: self.bridge.visibilityPhase == 'hidden' and not self.bridge.busy)
        self.assertFalse(self.state['visible'])
        self.assertFalse(self.bridge.state['visible'])
        self.assertFalse(self.state['playing'])
        self.assertFalse(self.bridge.avatarShown)
        self.bridge.summonAvatar()
        self.wait_for(lambda: self.bridge.visibilityPhase == 'visible' and not self.bridge.busy)
        self.assertTrue(self.state['visible'])
        self.assertEqual(self.state['animation_path'], str(entrance))
        blend = [c for c in self.commands if c['action'] == 'blend_to'][-1]
        self.assertEqual(blend['duration'], 0)
        self.finish_current_motion()
        self.wait_for(lambda: self.state['animation_path'] == str(idle) and not self.bridge.busy)

    def exit_library(self):
        from vrm_overlay.animation_config import save_properties
        entrance, idle = self.motion_library()
        exit_clip = Path(self.directory.name) / 'Exit.vrma'
        exit_clip.touch()
        save_properties(exit_clip, dict(loopable=True, startup=False, is_idle=True, is_exit=True))
        self.bridge.scanAnimations()
        return entrance, idle, exit_clip

    def test_exit_runs_once_before_hiding_and_is_excluded_from_idle_pool(self):
        _, _, exit_clip = self.exit_library()
        self.bridge.hideAvatar()
        self.wait_for(lambda: self.state['animation_path'] == str(exit_clip) and not self.bridge.busy)
        self.assertFalse(self.state['loop'])
        self.assertTrue(self.state['visible'])
        self.assertEqual(self.bridge.visibilityPhase, 'exiting')
        self.assertNotIn(str(exit_clip), [e['path'] for e in self.bridge._idle_entries()])
        self.finish_current_motion()
        self.wait_for(lambda: self.bridge.visibilityPhase == 'hidden' and not self.bridge.busy)
        self.assertFalse(self.state['visible'])
        QTest.qWait(300)
        self.assertEqual(self.state['animation_path'], str(exit_clip))

    def test_summon_interrupts_exit_and_discards_late_hide(self):
        entrance, _, exit_clip = self.exit_library()
        self.bridge.hideAvatar()
        self.wait_for(lambda: self.state['animation_path'] == str(exit_clip) and not self.bridge.busy)
        token = self.bridge.visibility.generation
        self.bridge.summonAvatar()
        self.bridge.visibility.finish_hide(token)
        self.wait_for(lambda: self.state['animation_path'] == str(entrance) and not self.bridge.busy)
        self.assertTrue(self.state['visible'])
        self.assertTrue(self.bridge.avatarShown)
        self.assertFalse(any(c['action'] == 'set_visible' and not c['visible'] for c in self.commands))

    def test_failed_exit_hides_and_summon_can_recover(self):
        self.exit_library()
        self.fail_action = 'load_animation'
        self.bridge.hideAvatar()
        self.wait_for(lambda: self.bridge.visibilityPhase == 'hidden' and not self.bridge.busy)
        self.assertFalse(self.state['visible'])
        self.fail_action = None
        self.bridge.summonAvatar()
        self.wait_for(lambda: self.bridge.visibilityPhase == 'visible' and not self.bridge.busy)
        self.assertTrue(self.state['visible'])

    def test_disabling_exit_mid_playback_finishes_hiding(self):
        _, _, exit_clip = self.exit_library()
        self.bridge.hideAvatar()
        self.wait_for(lambda: self.state['animation_path'] == str(exit_clip) and not self.bridge.busy)
        index = next(i for i, e in enumerate(self.bridge._files) if e['path'] == str(exit_clip))
        self.bridge.setAnimationEnabled(index, False)
        self.wait_for(lambda: self.bridge.visibilityPhase == 'hidden' and not self.bridge.busy)
        self.assertFalse(self.state['visible'])

    def test_hiding_cancels_presentations_and_blocks_new_output_until_summoned(self):
        self.bridge.setExternalAgent(True)
        self.bridge.hideAvatar()
        self.wait_for(lambda: self.bridge.visibilityPhase == 'hidden' and not self.bridge.busy)
        with self.assertRaisesRegex(ValueError, 'Show'):
            self.bridge.presentations.submit('owner', expression='joy')
        caps = self.bridge.presentations.capabilities()
        self.assertFalse(caps['visibility']['requested_visible'])
        self.assertEqual(caps['visibility']['phase'], 'hidden')

    @classmethod
    def setUpClass(cls):
        QQuickStyle.setStyle("Fusion")
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def wait_for(self, predicate, timeout=3):
        deadline = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() > deadline:
                self.fail(f"Qt operation timed out; controller error: {self.bridge.lastError}")
            QTest.qWait(5)

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="vrm-qt-")
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        self.files = [root / name for name in ("A.vrma", "B.glb", "C.vrma")]
        for path in self.files:
            path.touch()
        self.state = initial_state()
        self.state.update(api_version=1, model_loaded=True, model_path="avatar.vrm", expressions=["Joy", "Blink"],
                          blink=dict(enabled=True, rate=14, duration=150), speed=1, loop=True)
        self.state["foot_lock"]["supported"] = 2
        for side in ("left", "right"):
            self.state["foot_lock"][side]["supported"] = True
        self.commands = []
        self.fail_action = None
        self.peer = None
        self.buf = bytearray()
        self.audio_open = False
        self.audio_chunks = []
        self.block_audio = False
        self.server = QLocalServer()
        path = str(root / "runtime.sock")
        self.assertTrue(self.server.listen(path))
        self.addCleanup(self.server.close)
        self.server.newConnection.connect(self.accept_peer)
        self.bridge = Controller(path, attach=True, animation_dir=str(root),
                                 settings=QSettings(str(root / "settings.ini"), QSettings.IniFormat),
                                 avatar_dir=root / 'avatars')
        self.addCleanup(self.bridge.shutdown)
        self.bridge.connectRuntime()
        self.wait_for(lambda: self.bridge.connected)

    def accept_peer(self):
        self.peer = self.server.nextPendingConnection()
        self.peer.readyRead.connect(self.read_commands)

    def read_commands(self):
        self.buf.extend(bytes(self.peer.readAll()))
        while b"\n" in self.buf:
            line, _, rest = self.buf.partition(b"\n")
            self.buf = bytearray(rest)
            command = json.loads(line)
            self.commands.append(command)
            action = command["action"]
            if action == self.fail_action:
                response = dict(id=command["id"], status="error", error=dict(message="deliberate failure"))
            else:
                if action == "load_animation":
                    self.state.update(animation_path=command["path"], animation_index=0, duration=2.0,
                                      clips=[dict(index=0, name="Clip", duration=2)])
                elif action == "load":
                    self.state.update(model_loaded=True, model_path=command["path"], animation_path="", duration=0, time=0, playing=False)
                elif action == 'unload':
                    self.state.update(model_loaded=False,model_path='',animation_path='',duration=0,time=0,playing=False)
                elif action == "blend_to":
                    self.state.update(loop=command.get("loop",False), time=0)
                elif action == "play":
                    self.state["playing"] = True
                    self.state['speed'] = command.get('speed', 1)
                elif action == "pause":
                    self.state["playing"] = False
                elif action == 'start_walk':
                    w=self.state.get('window',dict(x=300,width=200))
                    delta=command.get('distance',command.get('x',400)-(w['x']+w['width']/2))
                    self.state['walk'] = dict(id=command['motion_id'], phase='preparing', progress=0,
                        requested_distance=delta, distance=delta, actual_distance=0,
                        clamped=False, duration_seconds=2, remaining_seconds=2)
                elif action == 'cancel_walk' and self.state.get('walk', {}).get('id') == command['motion_id']:
                    self.state['walk']['phase'] = 'cancelled'
                elif action == 'set_visible':
                    self.wanted_visible=command['visible']
                    self.state['visible'] = command['visible'] and not self.state.get('suspended',False)
                elif action == 'set_suspended':
                    if not self.state.get('suspended',False):
                        self.wanted_visible=self.state['visible']
                    self.state['suspended']=command['suspended']
                    self.state['visible']=False if command['suspended'] else self.wanted_visible
                elif action == 'set_playback':
                    self.state.update({k: command[k] for k in ('speed', 'loop') if k in command})
                elif action == 'set_render' and 'always_on_top' in command:
                    self.state['always_on_top'] = command['always_on_top']
                elif action == "auto_blink_enable":
                    self.state["blink"]["enabled"] = command["enabled"]
                elif action == "set_foot_lock":
                    self.state["foot_lock"]["enabled"] = command["enabled"]
                elif action == "set_spring":
                    self.state["spring"].update({k: v for k, v in command.items() if k not in ("action", "id")})
                elif action == 'reset_physics':
                    self.state['spring']=initial_state()['spring']
                    self.state['physics']['garment_collisions']=True
                elif action == "audio_stream_begin":
                    self.audio_open = True
                elif action in ("audio_cancel", "audio_stream_end"):
                    self.audio_open = False
                elif action == "audio_stream_chunk":
                    self.audio_chunks.append(base64.b64decode(command["data"]))
                response = dict(id=command["id"], status="ok")
                if action == "get_state":
                    response["data"] = self.state
                elif action == "audio_status":
                    response["data"] = dict(active=True, available_seconds=0.8 if self.block_audio and self.audio_chunks else 0,
                                            drained=not self.audio_open)
            data = (json.dumps(response) + "\n").encode()
            # Split a frame across writes, as a real socket may do.
            self.peer.write(data[:9])
            self.peer.write(data[9:])

    def load_qml(self):
        self.bridge.showStudio()
        self.engine = QQmlApplicationEngine()
        self.engine.rootContext().setContextProperty("bridge", self.bridge)
        self.engine.load(QUrl.fromLocalFile(str(ROOT / "vrm_overlay/qml/Main.qml")))
        self.assertTrue(self.engine.rootObjects())
        self.window = self.engine.rootObjects()[0]
        self.addCleanup(self.close_qml)
        QTest.qWait(30)

    def test_avatar_dialog_import_select_and_persist_without_starting_playback(self):
        from test_avatar_library import model_bytes
        self.bridge.avatars._featured = [dict(e, thumbnail='') for e in self.bridge.avatars._featured]
        self.load_qml()
        self.click('loadModelButton')
        dialog = self.window.findChild(QObject, 'avatarImportDialog')
        self.wait_for(lambda: dialog.property('visible'))
        avatar = Path(self.directory.name) / 'import.vrm'
        avatar.write_bytes(model_bytes('My companion'))
        self.bridge.avatars.importFile(QUrl.fromLocalFile(str(avatar)).toString(), '')
        self.wait_for(lambda: not self.bridge.avatars.busy and bool(self.bridge.avatars.installed))
        self.assertEqual(self.bridge.avatars.error, '')
        entry = self.bridge.avatars.installed[0]
        self.assertEqual(entry['name'], 'My companion')
        self.assertFalse(any(c['action'] == 'load' for c in self.commands))
        self.wait_for(lambda: dialog.property('selected')['id'] == entry['id'])
        self.click('useAvatarButton')
        self.wait_for(lambda: self.bridge.state['model_path'] == entry['path'] and not self.bridge.busy)
        self.assertFalse(dialog.property('visible'))
        self.assertNotEqual(entry['path'], str(avatar))
        avatar.unlink()
        from vrm_overlay.qt_avatar_library import AvatarLibrary
        restarted = AvatarLibrary(root=Path(self.directory.name) / 'avatars')
        self.addCleanup(restarted.shutdown)
        self.assertEqual(restarted.installed[0]['path'], entry['path'])

    def imported_avatar(self, name='Imported companion'):
        from test_avatar_library import model_bytes
        source=Path(self.directory.name)/(name+'.vrm')
        source.write_bytes(model_bytes(name))
        self.bridge.avatars.importFile(str(source),'')
        self.wait_for(lambda:not self.bridge.avatars.busy)
        self.assertEqual(self.bridge.avatars.error,'')
        return source,next(e for e in self.bridge.avatars.installed if e['name']==name)

    def test_avatar_remove_confirmation_cancel_and_persistent_library_update(self):
        source,entry=self.imported_avatar()
        _,survivor=self.imported_avatar('Other companion')
        self.bridge.avatars._featured=[dict(e,thumbnail='') for e in self.bridge.avatars._featured]
        self.load_qml()
        self.click('loadModelButton')
        self.click('installedAvatarsTab')
        dialog=self.window.findChild(QObject,'avatarImportDialog')
        dialog.setProperty('selected',entry)
        self.click('removeAvatarButton')
        confirmation=self.window.findChild(QObject,'removeAvatarConfirmDialog')
        self.wait_for(lambda:confirmation.property('visible'))
        self.click('cancelRemoveAvatarButton')
        self.wait_for(lambda:not confirmation.property('visible'))
        self.assertTrue(Path(entry['path']).is_file())
        self.click('removeAvatarButton')
        self.click('confirmRemoveAvatarButton')
        self.wait_for(lambda:not self.bridge.avatars.busy and len(self.bridge.avatars.installed)==1)
        self.assertTrue(source.is_file())
        self.assertFalse(Path(entry['path']).parent.exists())
        self.assertEqual(dialog.property('selected')['id'],survivor['id'])
        self.assertFalse(any(c['action'] in ('load','unload') for c in self.commands))
        from vrm_overlay.qt_avatar_library import AvatarLibrary
        reopened=AvatarLibrary(root=Path(self.directory.name)/'avatars')
        self.addCleanup(reopened.shutdown)
        self.assertEqual([e['id'] for e in reopened.installed],[survivor['id']])

    def test_removing_active_avatar_selects_bundled_fallback_and_keeps_hidden_state(self):
        source,entry=self.imported_avatar()
        fallback=Path(self.directory.name)/'bundled.vrm';fallback.touch()
        self.bridge._starter_avatars=[dict(path=str(fallback),rig='humanoid',animations=self.directory.name)]
        self.bridge.useAvatar(entry['path'],entry['rig'])
        self.wait_for(lambda:self.bridge.state['model_path']==entry['path'] and not self.bridge.busy)
        self.bridge.hideAvatar()
        self.wait_for(lambda:self.bridge.visibilityPhase=='hidden' and not self.bridge.busy)
        self.bridge.avatars.remove(entry['id'])
        self.wait_for(lambda:not self.bridge.avatars.busy and not self.bridge.busy and self.bridge.state['model_path']==str(fallback))
        self.assertEqual(self.bridge.modelPath,str(fallback))
        self.assertEqual(self.bridge._settings.value('model'),str(fallback))
        self.assertFalse(self.state['visible'])
        self.assertFalse(self.bridge.visibility.wanted)
        self.assertTrue(source.is_file())

    def test_removing_selected_avatar_while_disconnected_does_not_connect(self):
        _,entry=self.imported_avatar()
        fallback=Path(self.directory.name)/'bundled.vrm';fallback.touch()
        self.bridge._starter_avatars=[dict(path=str(fallback),rig='humanoid',animations=self.directory.name)]
        self.bridge.disconnectRuntime()
        self.bridge._model=entry['path']
        self.bridge._state.update(model_loaded=False,model_path='')
        self.bridge.avatars.remove(entry['id'])
        self.wait_for(lambda:not self.bridge.avatars.busy)
        self.assertFalse(self.bridge.connected)
        self.assertEqual(self.bridge.modelPath,str(fallback))
        self.assertEqual(self.bridge._settings.value('model'),str(fallback))

    def test_removing_an_old_saved_selection_keeps_the_different_live_avatar(self):
        _,entry=self.imported_avatar()
        live=Path(self.directory.name)/'live.vrm';live.touch()
        self.bridge._model=entry['path']
        self.state.update(model_loaded=True,model_path=str(live))
        self.bridge._update_state(dict(data=self.state.copy()))
        self.bridge.avatars.remove(entry['id'])
        self.wait_for(lambda:not self.bridge.avatars.busy)
        self.assertEqual(self.bridge.modelPath,str(live))
        self.assertEqual(self.bridge._settings.value('model'),str(live))
        self.assertFalse(any(c['action'] in ('load','unload') for c in self.commands))

    def test_avatar_remove_failure_reports_error_and_retains_library_selection(self):
        _,entry=self.imported_avatar()
        with patch.object(self.bridge.avatars._store,'remove',side_effect=PermissionError('Cannot remove this import')):
            self.bridge.avatars.remove(entry['id'])
            self.wait_for(lambda:not self.bridge.avatars.busy)
        self.assertIn('Cannot remove',self.bridge.avatars.error)
        self.assertEqual(self.bridge.avatars.installed[0]['id'],entry['id'])
        self.assertTrue(Path(entry['path']).is_file())

    def test_removing_active_avatar_without_bundled_assets_unloads_and_clears_selection(self):
        _,entry=self.imported_avatar()
        self.bridge._starter_avatars=[]
        self.bridge.useAvatar(entry['path'],entry['rig'])
        self.wait_for(lambda:self.bridge.state['model_path']==entry['path'] and not self.bridge.busy)
        self.bridge.avatars.remove(entry['id'])
        self.wait_for(lambda:not self.bridge.avatars.busy and not self.bridge.busy and not self.bridge.state['model_loaded'])
        self.assertEqual(self.bridge.modelPath,'')
        self.assertFalse(self.bridge._settings.contains('model'))

    def test_avatar_zip_variant_ui_and_import_error_recovery(self):
        import zipfile
        from test_avatar_library import model_bytes
        self.bridge.avatars._featured = [dict(e, thumbnail='') for e in self.bridge.avatars._featured]
        self.load_qml()
        self.click('loadModelButton')
        broken = Path(self.directory.name) / 'broken.zip'
        broken.write_text('not a zip')
        self.bridge.avatars.importFile(str(broken), '')
        self.wait_for(lambda: not self.bridge.avatars.busy)
        self.assertTrue(self.bridge.avatars.error)
        package = Path(self.directory.name) / 'outfits.zip'
        with zipfile.ZipFile(package, 'w') as z:
            z.writestr('Outfit A.vrm', model_bytes('Outfit A'))
            z.writestr('Outfit B.vrm', model_bytes('Outfit B'))
        self.bridge.avatars.importFile(str(package), 'amane')
        self.wait_for(lambda: len(self.bridge.avatars.choices) == 2 and not self.bridge.avatars.busy)
        self.assertFalse(self.bridge.avatars.error)
        self.click('importAvatarVariantButton')
        self.wait_for(lambda: not self.bridge.avatars.busy and bool(self.bridge.avatars.installed))
        self.assertEqual(self.bridge.avatars.installed[0]['name'], 'Outfit A')
        self.assertEqual(self.bridge.avatars.installed[0]['source_id'], 'amane')

    def test_avatar_choice_while_disconnected_loads_after_connecting(self):
        avatar = Path(self.directory.name) / 'chosen.vrm'
        avatar.touch()
        self.bridge.disconnectRuntime()
        self.bridge.useAvatar(str(avatar), 'humanoid')
        self.wait_for(lambda: self.bridge.connected and self.bridge.state['model_path'] == str(avatar) and not self.bridge.busy)
        self.assertFalse(self.bridge._requested_avatar)

    def close_qml(self):
        self.window.close()
        self.engine.deleteLater()
        self.app.processEvents()

    def item(self, name, window=None):
        window = window or self.window
        item = window.findChild(QQuickItem, name)
        if item is None:
            # ListView owns delegates through its model; follow visual parents
            # rather than assuming their QObject parent is the window.
            def find_visual(parent):
                if parent.objectName() == name:
                    return parent
                for child in parent.childItems():
                    found = find_visual(child)
                    if found is not None:
                        return found
                return None
            item = find_visual(window.contentItem())
        self.assertIsNotNone(item, name)
        return item

    def click(self, name, window=None):
        window = window or self.window
        item = self.item(name,window)
        self.assertTrue(item.isEnabled(), name)
        point = item.mapToScene(item.boundingRect().center())
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, QPoint(round(point.x()), round(point.y())))

    def test_chat_window_streams_to_real_speech_transport_and_qml_send_controls(self):
        from chat_http_fixture import ChatServer
        server = ChatServer(["[[expression:happy]][gasp] Hello! ", "Good to see you."])
        self.addCleanup(server.close)
        spoken = []
        class Synth:
            def synth_wav(self, text, output, stop_event=None):
                spoken.append(text)
                with wave.open(str(output), "wb") as wav:
                    wav.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                    wav.writeframes(bytes(4800))
        with patch("vrm_overlay.qt_speech.create_tts", return_value=Synth()):
            self.load_qml()
            chat = self.bridge.chat
            self.assertTrue(chat.saveSettings({**chat.config, "endpoint": server.endpoint, "model": "test-model", "no_key": True}))
            self.click("openChatButton")
            window = self.window.findChild(QObject, "chatWindow")
            self.assertTrue(window.isVisible())
            self.assertIsNone(window.transientParent())
            window.findChild(QQuickItem, "chatInput").setProperty("text", "Say hello")
            self.click("sendChatButton", window)
            self.wait_for(lambda: bool(server.requests) and not chat.busy)
            self.assertFalse(chat.error)
            self.assertEqual(spoken, ["[gasp] Hello!", "Good to see you."])
            self.assertEqual([c["action"] for c in self.commands].count("audio_stream_begin"), 2)
            self.assertEqual([c["action"] for c in self.commands].count("audio_stream_end"), 2)
            self.assertTrue(any(c["action"] == "set_expression" and c["name"] == "Joy" for c in self.commands))
            self.assertNotIn("[[", chat.messages[-1]["text"])
            window.grabWindow().save("/tmp/vrm-chat-preview.png")
            window.close()

    def test_studio_status_and_buttons_stay_stable_between_speech_requests(self):
        self.load_qml()
        speech = self.bridge.speech
        speech._busy, speech._status = True, 'Speaking'
        speech.changed.emit()
        QTest.qWait(20)
        status = self.window.findChild(QQuickItem, 'runtimeStatusLabel')
        indicator = self.window.findChild(QQuickItem, 'runtimeActivityIndicator')
        controls = [self.window.findChild(QQuickItem, name) for name in
                    ('openChatButton', 'resumeIdleButton', 'globalShortcutButton', 'runtimeStatusArea')]
        for width in (940, 1120):
            self.window.setWidth(width)
            QTest.qWait(20)
            positions = [(c.x(), c.width()) for c in controls]
            for fps in (9, 99, 100, 144):
                self.state['frame_rate'] = fps
                self.bridge._queue([dict(action='audio_status')], 'Speech playback')
                self.wait_for(lambda: not self.bridge.busy)
                self.wait_for(lambda: self.bridge.state['frame_rate'] == fps)
                QTest.qWait(20)
                self.assertEqual(status.property('text'), 'Speaking')
                self.assertTrue(indicator.property('running'))
                self.assertEqual([(c.x(), c.width()) for c in controls], positions)
                rate = self.window.findChild(QQuickItem, 'frameRateLabel')
                self.assertAlmostEqual(rate.mapToScene(rate.boundingRect().center()).x(), width / 2, delta=1)
                status_right = status.mapToScene(QPointF(status.width(), 0)).x()
                self.assertAlmostEqual(status_right, width - 22, delta=1)
        speech._busy = False
        speech.changed.emit()
        self.wait_for(lambda: status.property('text') == 'Connected')
        self.assertFalse(indicator.property('running'))

    def test_pending_and_streamed_chat_bubble_stays_above_composer_after_wrapping_and_resize(self):
        from chat_http_fixture import ChatServer
        first, finish = threading.Event(), threading.Event()
        self.addCleanup(first.set)
        self.addCleanup(finish.set)
        server = ChatServer([('A reply that wraps across many lines. ' * 8, first), (' Done.', finish)])
        self.addCleanup(server.close)
        self.load_qml()
        chat = self.bridge.chat
        self.assertTrue(chat.saveSettings({**chat.config, 'endpoint': server.endpoint, 'model': 'fixture',
                                           'no_key': True, 'read_aloud': False}))
        chat._messages = [dict(role='user' if n % 2 == 0 else 'assistant', text='Previous conversation. ' * 6, state='')
                          for n in range(8)]
        chat.messagesChanged.emit()
        self.click('openChatButton')
        window = self.window.findChild(QObject, 'chatWindow')
        window.findChild(QQuickItem, 'chatInput').setProperty('text', 'A question that wraps onto several lines. ' * 4)
        self.click('sendChatButton', window)
        self.wait_for(lambda: bool(server.requests))
        transcript = window.findChild(QQuickItem, 'chatTranscript')
        composer = window.findChild(QQuickItem, 'chatComposerArea')

        def find_visual(parent, name):
            if parent.objectName() == name:
                return parent
            for child in parent.childItems():
                found = find_visual(child, name)
                if found is not None:
                    return found
            return None

        def assert_bottom_visible():
            self.wait_for(lambda: transcript.property('atYEnd'))
            QTest.qWait(30)
            state = find_visual(window.contentItem(), 'chatMessageState9')
            bubble = find_visual(window.contentItem(), 'chatBubble9')
            self.assertIsNotNone(state)
            self.assertIsNotNone(bubble)
            bottom = transcript.mapToScene(QPointF(0, transcript.height())).y()
            self.assertLessEqual(state.mapToScene(QPointF(0, state.height())).y(), bottom)
            self.assertLessEqual(bubble.mapToScene(QPointF(0, bubble.height())).y(), bottom)
            self.assertGreaterEqual(composer.mapToScene(QPointF()).y(), bottom + 8)

        for size in ((440, 600), (360, 420), (560, 700)):
            window.resize(*size)
            assert_bottom_visible()
        first.set()
        self.wait_for(lambda: bool(chat.messages[-1]['text']))
        for size in ((360, 420), (440, 600)):
            window.resize(*size)
            assert_bottom_visible()
        # Stream updates must not re-enable following after the user scrolls back.
        window.setProperty('followReply', False)
        transcript.setProperty('contentY', transcript.property('originY'))
        chat._messages[-1]['text'] += ' More reply text.'
        chat.messagesChanged.emit()
        QTest.qWait(50)
        self.assertFalse(window.property('followReply'))
        finish.set()
        self.wait_for(lambda: not chat.busy)
        window.close()

    def test_chat_settings_dialog_is_usable_and_keeps_keys_out_of_settings(self):
        self.load_qml()
        self.click("openChatButton")
        window = self.window.findChild(QObject, "chatWindow")
        self.click("chatSettingsButton", window)
        QTest.qWait(30)
        dialog = window.findChild(QObject, "chatSettingsDialog")
        self.assertTrue(dialog.property("visible"))
        dialog.findChild(QQuickItem, "chatEndpoint").setProperty("text", "http://localhost:1234/v1/chat/completions")
        dialog.findChild(QQuickItem, "chatModel").setProperty("text", "local-test-model")
        dialog.findChild(QQuickItem, "chatNoKey").setProperty("checked", True)
        self.click("saveChatSettingsButton", window)
        self.wait_for(lambda: not dialog.property("visible"))
        self.assertEqual(self.bridge.chat.config["model"], "local-test-model")
        self.assertTrue(self.bridge.chat.config["no_key"])
        saved = self.bridge._settings.value("chat/config")
        self.assertNotIn("api_key", saved)
        window.close()

    def test_avatar_right_click_sequence_opens_chat_once_without_replaying_on_attach(self):
        requests = []
        self.bridge.chat.nearCursorRequested.connect(requests.append)
        self.state["chat_request_seq"] = 3
        self.bridge.refresh()
        self.wait_for(lambda: self.bridge._chat_request_seq == 3)
        self.assertEqual(requests, [])
        self.state["chat_request_seq"] = 4
        self.bridge.refresh()
        self.wait_for(lambda: bool(requests))
        self.bridge.refresh()
        self.wait_for(lambda: not self.bridge.busy)
        self.assertEqual(len(requests), 1)
        self.assertIn("left", requests[0])

    def test_native_studio_sequence_is_not_replayed_on_attach(self):
        requests = []
        self.bridge.studioRequested.connect(lambda: requests.append(True))
        self.state['studio_request_seq'] = 3
        self.bridge.refresh()
        self.wait_for(lambda: self.bridge._studio_request_seq == 3)
        self.assertEqual(requests, [])
        self.state['studio_request_seq'] = 4
        self.bridge.refresh()
        self.wait_for(lambda: bool(requests))
        self.bridge.refresh()
        self.wait_for(lambda: not self.bridge.busy)
        self.assertEqual(requests, [True])
        self.assertTrue(self.bridge.studioVisible)

    def test_overlay_menu_hides_and_reopens_studio_without_disconnect_and_quits_explicitly(self):
        self.assertFalse(self.bridge.studioVisible)
        self.load_qml()
        menu = self.window.findChild(QObject, "overlayMenu")
        requests, quits = [], []
        self.bridge.overlayMenuRequested.connect(requests.append)
        self.bridge.quitRequested.connect(lambda: quits.append(True))
        self.state.update(overlay_menu_seq=7, overlay_menu_position=dict(x=40,y=50))
        self.bridge.refresh()
        self.wait_for(lambda: self.bridge._menu_request_seq == 7)
        self.assertFalse(requests)  # Do not replay an old click on attach.
        self.window.close()
        self.wait_for(lambda: not self.window.isVisible())
        self.assertTrue(self.bridge.connected)
        self.assertFalse(any(c['action'] == 'shutdown' for c in self.commands))
        self.state['overlay_menu_seq'] += 1
        self.bridge.refresh()
        self.wait_for(lambda: menu.isVisible())
        QTest.qWait(40)  # Let the newly exposed popup polish its layout.
        self.assertEqual(len(requests),1)
        from PySide6.QtGui import QCursor
        self.assertEqual((requests[0]['x'],requests[0]['y']),(QCursor.pos().x(),QCursor.pos().y()))
        self.click('overlayStudioButton',menu)
        self.wait_for(lambda: self.window.isVisible() and not menu.isVisible())
        self.bridge.overlayMenuRequested.emit(dict(x=40,y=50))
        self.wait_for(lambda: menu.isVisible())
        QTest.qWait(40)
        self.click('overlayChatButton',menu)
        chat = self.window.findChild(QObject,'chatWindow')
        self.wait_for(lambda: chat.isVisible() and not menu.isVisible())
        chat.close()
        self.window.close()
        self.bridge.overlayMenuRequested.emit(dict(x=40,y=50))
        self.wait_for(lambda: menu.isVisible())
        QTest.qWait(40)
        self.click('overlayQuitButton',menu)
        self.wait_for(lambda: bool(quits))
        self.assertTrue(any(c['action'] == 'shutdown' for c in self.commands))

    def test_closing_chat_and_studio_keeps_companion_connected(self):
        self.load_qml()
        self.bridge.chat.open()
        chat = self.window.findChild(QObject,'chatWindow')
        self.wait_for(lambda: chat.isVisible())
        self.window.close()
        self.assertFalse(self.bridge.studioVisible)
        chat.close()
        self.assertTrue(self.bridge.connected)
        self.bridge.showStudio()
        self.wait_for(lambda: self.window.isVisible())

    def test_overlay_menu_cancels_on_second_request_right_click_outside_click_and_escape(self):
        self.load_qml()
        menu = self.window.findChild(QObject, 'overlayMenu')
        def show():
            self.bridge.overlayMenuRequested.emit(dict(x=40, y=50))
            self.wait_for(menu.isVisible)
            QTest.qWait(30)
        show()
        self.bridge.overlayMenuRequested.emit(dict(x=40, y=50))
        self.assertFalse(menu.isVisible())
        show()
        QTest.mouseClick(menu, Qt.RightButton, Qt.NoModifier, QPoint(12, 12))
        self.assertFalse(menu.isVisible())
        show()
        QTest.mouseClick(menu, Qt.LeftButton, Qt.NoModifier, QPoint(-15, -15))
        self.assertFalse(menu.isVisible())
        show()
        QTest.keyClick(menu, Qt.Key_Escape)
        self.assertFalse(menu.isVisible())
        self.assertFalse(any(c['action'] == 'shutdown' for c in self.commands))
        self.assertTrue(self.bridge.connected)

    def test_overlay_always_on_top_toggle_tracks_renderer_state(self):
        self.load_qml()
        menu = self.window.findChild(QObject, 'overlayMenu')
        for expected in (True, False):
            self.bridge.overlayMenuRequested.emit(dict(x=40, y=50))
            self.wait_for(menu.isVisible)
            QTest.qWait(30)
            option = self.item('overlayAlwaysOnTopCheck',menu)
            self.assertEqual(option.property('checked'), not expected)
            self.click('overlayAlwaysOnTopCheck', menu)
            self.wait_for(lambda: self.bridge.state['always_on_top'] == expected and not self.bridge.busy)
            self.assertFalse(menu.isVisible())
        self.assertEqual([c['always_on_top'] for c in self.commands if c['action'] == 'set_render'], [True, False])

    def test_gem_menu_pages_extra_actions_and_remembers_palette_without_closing(self):
        from vrm_overlay.qt_gem_menu import MenuAction
        calls=[]
        for i in range(8):
            self.bridge.gemMenu.register(MenuAction('extra:'+str(i),'Extra '+str(i),'spark',lambda i=i:calls.append(i)))
        self.load_qml()
        menu=self.window.findChild(QObject,'overlayMenu')
        def show():
            self.bridge.overlayMenuRequested.emit(dict(x=700,y=500,left=0,top=0,right=940,bottom=680))
            self.wait_for(menu.isVisible);QTest.qWait(170)
        show()
        self.assertLessEqual(menu.x()+menu.width(),940)
        self.assertLessEqual(menu.y()+menu.height(),680)
        self.click('gemNextPage',menu)
        self.wait_for(lambda:self.bridge.gemMenu.currentPage==1)
        self.click('gemAction_extra:0',menu)
        self.assertEqual(calls,[0]);self.assertFalse(menu.isVisible())
        show()
        self.click('gemAction_colours',menu)
        self.wait_for(lambda:self.bridge.gemMenu.pages[self.bridge.gemMenu.currentPage]['group']=='themes')
        self.click('gemAction_theme:mint',menu)
        self.assertTrue(menu.isVisible())
        self.assertEqual(self.bridge.gemMenu.theme['name'],'Jade')
        self.click('gemMenuCore',menu)
        self.assertEqual(self.bridge.gemMenu.currentPage,0)
        QTest.keyClick(menu,Qt.Key_Escape)
        self.assertFalse(menu.isVisible())

    def test_gem_menu_scales_into_small_workareas_and_empty_space_dismisses(self):
        self.load_qml();menu=self.window.findChild(QObject,'overlayMenu')
        self.bridge.overlayMenuRequested.emit(dict(x=370,y=340,left=40,top=50,right=390,bottom=350))
        self.wait_for(menu.isVisible);QTest.qWait(170)
        self.assertGreaterEqual(menu.x(),40);self.assertGreaterEqual(menu.y(),50)
        self.assertLessEqual(menu.x()+menu.width(),390);self.assertLessEqual(menu.y()+menu.height(),350)
        QTest.mouseClick(menu,Qt.LeftButton,Qt.NoModifier,QPoint(4,4))
        self.assertFalse(menu.isVisible())
        self.assertFalse(any(c['action']=='shutdown' for c in self.commands))

    def test_native_gem_events_validate_context_ids_and_initial_sequence(self):
        requests=[];self.bridge.studioRequested.connect(lambda:requests.append(True))
        context=self.bridge.gemMenu.spec['context']
        self.state.update(menu_action_seq=4,menu_action_id='studio',menu_action_context=context)
        self.bridge.refresh();self.wait_for(lambda:self.bridge._native_menu_request_seq==4)
        self.assertFalse(requests)
        self.state.update(menu_action_seq=5,menu_action_context='old avatar')
        self.bridge.refresh();self.wait_for(lambda:self.bridge._native_menu_request_seq==5)
        self.assertFalse(requests)
        self.state.update(menu_action_seq=6,menu_action_context=context)
        self.bridge.refresh();self.wait_for(lambda:bool(requests))
        self.assertEqual(requests,[True])

    def test_expected_socket_close_during_quit_does_not_open_error_window(self):
        quits=[]
        self.bridge.quitRequested.connect(lambda:quits.append(True))
        self.bridge._quitting=True
        self.peer.abort()
        self.wait_for(lambda:bool(quits))
        self.assertFalse(self.bridge.lastError)
        self.assertFalse(self.bridge.studioVisible)

    @patch('vrm_overlay.qt_controller.development_file', return_value=None)
    def test_first_launch_opens_studio_with_vespa_and_respects_saved_choices(self, _development_file):
        root = Path(self.directory.name)
        settings = QSettings(str(root / 'fresh.ini'), QSettings.IniFormat)

        def launch(**options):
            controller = Controller(self.bridge.socketPath, settings=settings, avatar_dir=root / 'avatars', **options)
            self.addCleanup(controller.shutdown)
            return controller

        fresh = launch()
        self.assertTrue(fresh.studioVisible)
        self.assertEqual(Path(fresh.modelPath), ROOT / 'assets/starter/models/vespa.vrm')
        self.assertEqual(Path(fresh.animationFolder).name, 'humanoid')
        saved = str(root / 'custom.vrm')
        settings.setValue('model', saved)
        returning = launch()
        self.assertFalse(returning.studioVisible)
        self.assertEqual(returning.modelPath, saved)
        returning.showStudio()
        reopened = launch()
        self.assertTrue(reopened.studioVisible)
        reopened.hideStudio()
        hidden_again = launch()
        self.assertFalse(hidden_again.studioVisible)
        explicit = launch(show_studio=True, model=fresh.modelPath)
        self.assertTrue(explicit.studioVisible)
        self.assertEqual(explicit.modelPath, fresh.modelPath)

    def test_explicit_quit_and_ctrl_c_exit_real_gui_event_loop_and_run_cleanup(self):
        # Observing quitRequested alone misses QGuiApplication.quit() being
        # vetoed by the QML window's hide-on-close handler. Use the production
        # launcher in a child so a stuck real event loop cannot hang the suite.
        script = '''
import signal
import sys
from vrm_overlay.qt_controller import Controller
from vrm_overlay import gui
interrupt = sys.argv.pop(1) == 'interrupt'
def ready(self):
    if interrupt:
        signal.raise_signal(signal.SIGINT)
    else:
        self.quitApplication()
Controller.connectRuntime = ready
original_shutdown = Controller.shutdown
def shutdown(self):
    original_shutdown(self)
    print("Studio cleanup completed", flush=True)
Controller.shutdown = shutdown
sys.argv = ["control.py"] + sys.argv[1:]
raise SystemExit(gui.main())
'''
        for action, flags in [('quit', ['--attach']), ('quit', ['--studio']), ('interrupt', [])]:
            with self.subTest(action=action, flags=flags):
                root=Path(self.directory.name)
                result = subprocess.run([sys.executable,"-c",script,action,*flags,'--companion-socket',str(root/'quit-companion.sock')],cwd=ROOT,
                    env=dict(os.environ,QT_QPA_PLATFORM="offscreen",QT_QUICK_BACKEND="software",
                             XDG_CONFIG_HOME=str(root/'child-config'),XDG_DATA_HOME=str(root/'child-data'),XDG_CACHE_HOME=str(root/'child-cache')),
                    capture_output=True,text=True,timeout=10)
                self.assertEqual(result.returncode,130 if action == 'interrupt' else 0,result.stderr)
                self.assertNotIn('KeyboardInterrupt', result.stderr)
                self.assertNotIn('Binding loop detected', result.stderr)
                self.assertFalse((root / 'quit-companion.sock').exists())
                self.assertIn("Studio cleanup completed",result.stdout)

    def test_next_previous_buttons_and_blink_switch(self):
        self.load_qml()
        self.assertFalse(any(c["action"] == "auto_blink_enable" for c in self.commands))
        self.click("nextAnimationButton")
        self.wait_for(lambda: self.bridge.selectedAnimation == 0 and not self.bridge.busy)
        self.click("nextAnimationButton")
        self.wait_for(lambda: self.bridge.selectedAnimation == 1 and not self.bridge.busy)
        self.click("previousAnimationButton")
        self.wait_for(lambda: self.bridge.selectedAnimation == 0 and not self.bridge.busy)
        self.click("autoBlinkSwitch")
        self.wait_for(lambda: not self.bridge.state["blink"]["enabled"])
        self.click("autoBlinkSwitch")
        self.wait_for(lambda: self.bridge.state["blink"]["enabled"])
        actions = [c["action"] for c in self.commands if c["action"] != "get_state"]
        self.assertEqual(actions[:9], ["load_animation", "blend_to", "play"] * 3)
        self.assertFalse(self.bridge.lastError)

    def test_foot_planting_control(self):
        self.load_qml()
        tabs = self.window.findChild(QQuickItem, "workspaceTabs")
        tabs.setProperty("currentIndex", 2)
        QTest.qWait(20)
        self.click("footLockSwitch")
        self.wait_for(lambda: not self.bridge.state["foot_lock"]["enabled"])
        self.click("footLockSwitch")
        self.wait_for(lambda: self.bridge.state["foot_lock"]["enabled"])

    def test_expression_selection_survives_state_polling(self):
        self.load_qml()
        selector = self.window.findChild(QQuickItem, "expressionSelector")
        self.assertIsNotNone(selector)
        selector.setProperty("currentIndex", 1)
        QTest.qWait(650)
        self.assertEqual(selector.property("currentIndex"), 1)

    def test_failed_load_aborts_blend_and_play(self):
        self.fail_action = "load_animation"
        self.bridge.playAnimation(1)
        self.wait_for(lambda: bool(self.bridge.lastError))
        self.assertFalse(any(c["action"] in ("blend_to", "play") for c in self.commands))
        self.assertIn("deliberate failure", self.bridge.lastError)

    def test_slider_changes_are_coalesced_and_flushed_before_save(self):
        for value in (1.1, 1.2, 1.3):
            self.bridge.tune("set_spring", "stiffness", value)
        self.bridge.command("save_tuning", {})
        self.wait_for(lambda: not self.bridge.busy)
        requests = [c for c in self.commands if c["action"] != "get_state"]
        self.assertEqual([c["action"] for c in requests], ["set_spring", "save_tuning"])
        self.assertEqual(requests[0]["stiffness"], 1.3)

    def test_physics_defaults_button_flushes_old_edits_and_preserves_animation_controls(self):
        self.state['spring'].update(stiffness=3,drag=2,gravity=.2,cloth_mode=True)
        self.state['physics']['garment_collisions']=False
        self.state['blend']['seam']=.32
        self.bridge._update_state(dict(data=self.state.copy()))
        self.load_qml()
        self.window.setHeight(1300)
        self.window.findChild(QQuickItem,'workspaceTabs').setProperty('currentIndex',1)
        QTest.qWait(30)
        self.bridge.tune('set_spring','stiffness',4)
        self.click('resetPhysicsDefaultsButton')
        self.wait_for(lambda:not self.bridge.busy and self.bridge.state['spring']==initial_state()['spring'])
        self.assertTrue(self.bridge.state['physics']['garment_collisions'])
        self.assertEqual(self.bridge.state['blend']['seam'],.32)
        QTest.qWait(200)
        self.assertEqual(self.bridge.state['spring']['stiffness'],1)
        actions=[c['action'] for c in self.commands if c['action']!='get_state']
        self.assertEqual(actions,['set_spring','reset_physics'])
        self.assertIn('this avatar',self.window.findChild(QQuickItem,'physicsSettingsScope').property('text'))
        self.click('savePhysicsButton')
        self.wait_for(lambda:not self.bridge.busy)
        self.assertTrue(any(c['action']=='save_physics' for c in self.commands))

    def test_physics_reset_failure_keeps_values_and_reports_error(self):
        self.state['spring']['stiffness']=3
        self.bridge._update_state(dict(data=self.state.copy()))
        self.fail_action='reset_physics'
        self.bridge.command('reset_physics',{})
        self.wait_for(lambda:bool(self.bridge.lastError))
        self.assertEqual(self.bridge.state['spring']['stiffness'],3)

    def test_wrap_and_poll_state_matches_selected_animation(self):
        self.bridge.playAnimation(0)
        self.wait_for(lambda: self.bridge.selectedAnimation == 0 and not self.bridge.busy)
        self.bridge.stepAnimation(-1)
        self.wait_for(lambda: self.bridge.selectedAnimation == 2 and not self.bridge.busy)
        self.assertEqual(self.bridge.state["animation_path"], str(self.files[2]))

    def test_animation_master_checks_persist_without_playing_and_filter_uses_source_row(self):
        self.load_qml()
        self.assertEqual(self.bridge.llmAnimationCount, 0)
        self.assertEqual(self.bridge.enabledAnimationCount, 3)
        self.click("animationEnabledCheck0")
        self.assertFalse(self.bridge.animationFiles[0]['enabled'])
        self.assertFalse(self.bridge.animationFiles[0]["llm_enabled"])
        self.assertNotIn("[[animation:a]]", self.bridge.chat.prompt)
        self.assertFalse(any(c["action"] == "load_animation" for c in self.commands))
        self.window.findChild(QQuickItem, "animationSearch").setProperty("text", "C")
        QTest.qWait(25)
        self.click("animationEnabledCheck2")
        self.assertFalse(self.bridge.animationFiles[2]['enabled'])
        self.assertTrue(self.bridge.animationFiles[1]['enabled'])
        other = Controller(self.bridge.socketPath, attach=True, settings=self.bridge._settings)
        self.addCleanup(other.shutdown)
        self.assertEqual(other.animationFolder, self.bridge.animationFolder)
        self.assertEqual([f['enabled'] for f in other.animationFiles], [False, True, False])
        self.assertFalse(any(f['llm_enabled'] for f in other.animationFiles))
        self.bridge.disconnectRuntime()
        QTest.qWait(20)
        self.click("animationEnabledCheck2")
        self.assertTrue(self.bridge.animationFiles[2]['enabled'])

    def test_llm_access_property_is_saved_separately_and_master_disable_gates_prompt(self):
        self.load_qml()
        self.click('animationPropertiesButton1')
        QTest.qWait(25)
        dialog = self.window.findChild(QObject, 'animationPropertiesDialog')
        control = dialog.findChild(QQuickItem, 'animationLlmAccessProperty')
        self.assertFalse(control.property('checked'))
        control.setProperty('checked', True)
        self.click('saveAnimationPropertiesButton')
        self.wait_for(lambda: not dialog.property('visible'))
        self.assertTrue(self.bridge.animationFiles[1]['enabled'])
        self.assertTrue(self.bridge.animationFiles[1]['llm_enabled'])
        self.assertIn('llm_enabled=1', self.files[1].with_suffix('.cfg').read_text())
        self.assertIn('[[animation:b]]', self.bridge.chat.prompt)
        self.assertFalse(any(c['action'] == 'load_animation' for c in self.commands))
        self.click('animationEnabledCheck1')
        self.assertTrue(self.bridge.animationFiles[1]['llm_enabled'])
        self.assertNotIn('[[animation:b]]', self.bridge.chat.prompt)
        self.click('animationEnabledCheck1')
        self.assertIn('[[animation:b]]', self.bridge.chat.prompt)
        other = Controller(self.bridge.socketPath, attach=True, settings=self.bridge._settings)
        self.addCleanup(other.shutdown)
        self.assertTrue(other.animationFiles[1]['llm_enabled'])

    def test_animation_permissions_are_per_library_and_new_files_are_not_auto_enabled(self):
        self.bridge.setAnimationLlmEnabled(1, True)
        root = Path(self.directory.name)
        folder = root / "another"
        folder.mkdir()
        (folder / "B.glb").touch()
        self.bridge.setAnimationFolder(str(folder))
        self.assertFalse(self.bridge.animationFiles[0]["llm_enabled"])
        self.bridge.setAnimationFolder(str(root))
        self.assertTrue(self.bridge.animationFiles[1]["llm_enabled"])
        (root / "Relax.vrma").touch()
        self.bridge.scanAnimations()
        relaxed = next(f for f in self.bridge.animationFiles if f["name"] == "Relax")
        self.assertFalse(relaxed["llm_enabled"])
        self.assertNotIn("[[animation:idle]]", self.bridge.chat.prompt)
        self.assertIn("[[animation:b]]", self.bridge.chat.prompt)

    def test_existing_sidebar_choices_migrate_to_master_switches_once(self):
        self.bridge._settings.remove(self.bridge._animation_enabled_key())
        self.bridge._settings.setValue(self.bridge._animation_choices_key(), json.dumps({'A.vrma': False, 'B.glb': True, 'C.vrma': False}))
        self.bridge.scanAnimations()
        self.assertEqual([f['enabled'] for f in self.bridge.animationFiles], [False, True, False])
        self.assertEqual([f['llm_enabled'] for f in self.bridge.animationFiles], [False, True, False])
        self.bridge.setAnimationEnabled(0, True)
        self.bridge.scanAnimations()
        self.assertTrue(self.bridge.animationFiles[0]['enabled'])
        self.assertFalse(self.bridge.animationFiles[0]['llm_enabled'])
        new = Path(self.directory.name) / 'New.vrma'
        new.touch()
        self.bridge.scanAnimations()
        entry = next(f for f in self.bridge.animationFiles if f['path'] == str(new))
        self.assertTrue(entry['enabled'])
        self.assertFalse(entry['llm_enabled'])

    def test_disabled_automatic_playback_stops_but_manual_preview_still_works(self):
        self.bridge.setAnimationLlmEnabled(1, True)
        self.bridge.queueCharacterAnimation(self.bridge._animation_commands(str(self.files[1])), 'Character B')
        self.wait_for(lambda: self.bridge.selectedAnimation == 1 and not self.bridge.busy)
        self.bridge.tune('set_time', 't', 0.7)
        self.bridge.setAnimationEnabled(1, False)
        self.wait_for(lambda: not self.bridge.state['playing'] and not self.bridge.busy)
        self.bridge.tune('set_time', 't', 0.9)
        QTest.qWait(120)
        self.assertFalse(any(c['action'] == 'set_time' for c in self.commands))
        self.assertNotIn('[[animation:b]]', self.bridge.chat.prompt)
        self.bridge.command('play', {})
        self.assertIn('preview', self.bridge.lastError)
        self.bridge.clearError()
        self.bridge.playAnimation(1)
        self.wait_for(lambda: self.bridge.state['playing'] and not self.bridge.busy)
        self.assertFalse(self.bridge.state['loop'])
        self.assertFalse(self.bridge.animationFiles[1]['enabled'])
        self.assertEqual(self.bridge.previewAnimationPath, str(self.files[1]))
        self.assertNotIn('[[animation:b]]', self.bridge.chat.prompt)
        self.bridge.stepAnimation(1)
        self.wait_for(lambda: self.bridge.selectedAnimation == 2 and not self.bridge.busy)
        self.bridge.stepAnimation(-1)
        self.wait_for(lambda: self.bridge.selectedAnimation == 1 and not self.bridge.busy)

    def test_sidebar_previews_a_disabled_loopable_clip_once_without_granting_access(self):
        self.bridge.saveAnimationProperties(str(self.files[1]), dict(loopable=True, startup=False, is_idle=True, llm_enabled=True))
        self.bridge.setAnimationEnabled(1, False)
        self.load_qml()
        self.click('animationPreviewButton1')
        self.wait_for(lambda: self.bridge.selectedAnimation == 1 and not self.bridge.busy)
        self.assertTrue(self.bridge.state['playing'])
        self.assertFalse(self.bridge.state['loop'])
        self.assertFalse(self.bridge.animationFiles[1]['enabled'])
        self.assertTrue(self.bridge.animationFiles[1]['llm_enabled'])
        self.assertEqual(self.bridge.llmAnimationCount, 0)
        self.assertIsNone(self.bridge._motion)
        self.assertNotIn('[[animation:b]]', self.bridge.chat.prompt)
        self.assertTrue(self.window.findChild(QQuickItem, 'playPauseButton').isEnabled())
        self.click('playPauseButton')
        self.wait_for(lambda: not self.bridge.state['playing'] and not self.bridge.busy)
        self.click('playPauseButton')
        self.wait_for(lambda: self.bridge.state['playing'] and not self.bridge.busy)
        self.bridge.setAnimationEnabled(1, True)
        self.bridge.setAnimationEnabled(1, False)
        QTest.qWait(30)
        self.assertTrue(self.bridge.state['playing'])
        self.finish_current_motion()
        QTest.qWait(50)
        self.assertEqual(self.bridge.state['animation_path'], str(self.files[1]))
        self.assertIsNone(self.bridge._motion)

    def test_disabled_startup_and_idles_never_load_and_disabling_current_idle_uses_another(self):
        from vrm_overlay.animation_config import save_properties
        entrance, idle = self.motion_library()
        other = Path(self.directory.name) / 'OtherIdle.vrma'
        other.touch()
        save_properties(other, dict(loopable=True, startup=False, is_idle=True))
        self.bridge.scanAnimations()
        index = lambda path: next(i for i, f in enumerate(self.bridge.animationFiles) if f['path'] == str(path))
        self.bridge.setAnimationEnabled(index(entrance), False)
        self.bridge.setAnimationEnabled(index(idle), False)
        avatar = Path(self.directory.name) / 'new.vrm'
        avatar.touch()
        self.bridge.loadModel(str(avatar))
        self.wait_for(lambda: self.bridge.state['animation_path'] == str(other) and not self.bridge.busy)
        self.assertFalse(any(c['action'] == 'load_animation' and c['path'] in (str(entrance), str(idle)) for c in self.commands))
        self.bridge.setAnimationEnabled(index(idle), True)
        self.bridge.setAnimationEnabled(index(other), False)
        self.wait_for(lambda: self.bridge.state['animation_path'] == str(idle) and not self.bridge.busy)
        self.assertTrue(self.bridge.state['playing'])
        self.assertFalse(self.bridge.animationFiles[index(idle)]['llm_enabled'])
        self.assertEqual([e['path'] for e in self.bridge._idle_entries()], [str(idle)])

    def test_disabling_an_inflight_load_cancels_its_remaining_blend_and_play(self):
        self.bridge.queueCharacterAnimation(self.bridge._animation_commands(str(self.files[1])), 'Character B')
        self.assertIsNotNone(self.bridge._pending)
        self.bridge.setAnimationEnabled(1, False)
        self.bridge.setAnimationEnabled(1, True)  # Re-enabling must not revive an old transaction.
        self.wait_for(lambda: not self.bridge.busy)
        self.assertTrue(any(c['action'] == 'pause' for c in self.commands))
        self.assertFalse(any(c['action'] in ('blend_to', 'play') for c in self.commands))

    def test_enabling_an_idle_adds_it_to_a_previously_resident_loop(self):
        from vrm_overlay.animation_config import save_properties
        _entrance, idle = self.motion_library()
        other = Path(self.directory.name) / 'OtherIdle.vrma'
        other.touch()
        save_properties(other, dict(loopable=True, startup=False, is_idle=True))
        self.bridge.scanAnimations()
        index = next(i for i, f in enumerate(self.bridge.animationFiles) if f['path'] == str(other))
        self.bridge.setAnimationEnabled(index, False)
        self.bridge.resumeIdle()
        self.wait_for(lambda: self.bridge.state['animation_path'] == str(idle) and not self.bridge.busy)
        self.assertTrue(self.bridge.state['loop'])
        self.bridge.setAnimationEnabled(index, True)
        self.wait_for(lambda: not self.bridge.state['loop'] and not self.bridge.busy)
        self.finish_current_motion()
        self.wait_for(lambda: self.bridge.state['animation_path'] == str(other) and not self.bridge.busy)

    def test_disabling_a_future_pose_transition_prevents_its_dispatch(self):
        from vrm_overlay.animation_config import save_properties
        root = Path(self.directory.name)
        lying, situp, standup, walk = [root / (name + '.vrma') for name in ('Lying', 'SitUp', 'StandUp', 'Walk')]
        for path, start, end in ((lying, 'lying', 'lying'), (situp, 'lying', 'sitting'),
                                 (standup, 'sitting', 'standing'), (walk, 'standing', 'standing')):
            path.touch()
            save_properties(path, dict(loopable=path in (lying, walk), startup=False, is_idle=path == lying,
                                       entry_pose=start, exit_pose=end))
        self.bridge.scanAnimations()
        self.state.update(animation_path=str(lying), playing=True, time=1, duration=1, loop=True)
        self.bridge.refresh()
        self.wait_for(lambda: self.bridge.state['animation_path'] == str(lying))
        self.bridge.queueCharacterAnimation(self.bridge._animation_commands(str(walk)), 'Walk')
        self.wait_for(lambda: self.bridge.state['animation_path'] == str(situp) and not self.bridge.busy)
        index = next(i for i, f in enumerate(self.bridge.animationFiles) if f['path'] == str(standup))
        self.bridge.setAnimationEnabled(index, False)
        self.finish_current_motion()
        QTest.qWait(100)
        self.assertFalse(any(c['action'] == 'load_animation' and c['path'] in (str(standup), str(walk)) for c in self.commands))
        self.assertIsNone(self.bridge._motion)

    def test_streamed_chat_can_call_a_checked_animation_but_cannot_call_unchecked_one(self):
        from chat_http_fixture import ChatServer
        server = ChatServer(["[[animation:a]][[animation:b]]Hello!"])
        self.addCleanup(server.close)
        self.bridge.setAnimationLlmEnabled(1, True)
        chat = self.bridge.chat
        self.assertTrue(chat.saveSettings({**chat.config, "endpoint": server.endpoint, "model": "test-model", "no_key": True, "read_aloud": False}))
        chat.send("Try a gesture")
        self.wait_for(lambda: bool(server.requests) and not chat.busy)
        self.assertFalse(chat.error)
        prompt = server.requests[0]["body"]["messages"][0]["content"]
        self.assertIn("[[animation:b]]", prompt)
        self.assertNotIn("[[animation:a]]", prompt)
        self.assertEqual([c["path"] for c in self.commands if c["action"] == "load_animation"], [str(self.files[1])])

    def test_unchecking_during_chat_revokes_pending_speech_and_animation(self):
        from chat_http_fixture import ChatServer
        server = ChatServer(["Hello! [[animation:b]]Later."])
        self.addCleanup(server.close)
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        class Synth:
            def synth_wav(self, text, output, stop_event=None):
                started.set()
                release.wait(2)
                with wave.open(str(output), "wb") as wav:
                    wav.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                    wav.writeframes(bytes(4800))
        self.bridge.setAnimationLlmEnabled(1, True)
        chat = self.bridge.chat
        self.assertTrue(chat.saveSettings({**chat.config, "endpoint": server.endpoint, "model": "test-model", "no_key": True}))
        with patch("vrm_overlay.qt_speech.create_tts", return_value=Synth()):
            chat.send("Try a gesture")
            self.wait_for(started.is_set)
            self.bridge.setAnimationLlmEnabled(1, False)
            release.set()
            QTest.qWait(100)
            self.assertFalse(chat.busy)
            self.assertFalse(self.bridge.speech.busy)
            self.assertNotIn("[[animation:b]]", chat.prompt)
            self.assertFalse(any(c["action"] in ("load_animation", "audio_stream_chunk") for c in self.commands))

    def motion_library(self, idle_loop=True):
        from vrm_overlay.animation_config import save_properties
        root = Path(self.directory.name)
        entrance, idle = root / "Entrance.vrma", root / "Idle.vrma"
        for path, values in ((entrance, dict(loopable=False, startup=True, is_idle=False)),
                             (idle, dict(loopable=idle_loop, startup=False, is_idle=True))):
            path.touch()
            save_properties(path, values)
        self.bridge.scanAnimations()
        return entrance, idle

    def finish_current_motion(self):
        self.state["time"] = self.state["duration"]
        self.bridge.refresh()

    def test_startup_plays_once_then_enters_idle_and_manual_pause_cancels_ownership(self):
        entrance, idle = self.motion_library()
        avatar = Path(self.directory.name) / "new.vrm"
        avatar.touch()
        self.bridge.loadModel(str(avatar))
        self.wait_for(lambda: self.state["animation_path"] == str(entrance) and not self.bridge.busy)
        self.assertFalse(self.state["loop"])
        self.assertTrue(self.state["blink"]["enabled"])
        load=next(c for c in self.commands if c['action']=='load')
        self.assertTrue(load['defer_show'])
        blend=next(c for c in self.commands if c['action']=='blend_to')
        self.assertEqual(blend['duration'],0)
        self.finish_current_motion()
        self.wait_for(lambda: self.state["animation_path"] == str(idle) and not self.bridge.busy)
        self.assertTrue(self.state["loop"])
        self.bridge.loadModel(str(avatar))
        self.wait_for(lambda: self.state["animation_path"] == str(entrance) and not self.bridge.busy)
        self.bridge.command("pause", {})
        self.wait_for(lambda: not self.state["playing"] and not self.bridge.busy)
        self.state.update(time=2, playing=True)
        self.bridge.refresh()
        QTest.qWait(80)
        self.assertEqual(self.state["animation_path"], str(entrance))
        self.assertIsNone(self.bridge._motion)

    def test_motion_completion_refresh_does_not_wait_for_periodic_ui_poll(self):
        entrance, idle = self.motion_library()
        avatar = Path(self.directory.name) / 'new.vrm'
        avatar.touch()
        self.bridge.loadModel(str(avatar))
        self.wait_for(lambda: self.bridge.state['animation_path'] == str(entrance) and not self.bridge.busy)
        self.bridge._poll.stop()
        self.state.update(duration=.08, time=0, loop=False)
        self.bridge.refresh()
        self.wait_for(lambda: self.bridge.state['duration'] == .08 and self.bridge._motion_end.isActive())
        QTimer.singleShot(40, lambda: self.state.update(time=.08))
        self.wait_for(lambda: self.state['animation_path'] == str(idle) and not self.bridge.busy)
        self.assertFalse(self.bridge._poll.isActive())

    def test_one_shot_idle_cycles_to_another_idle(self):
        from vrm_overlay.animation_config import save_properties
        entrance, idle = self.motion_library(idle_loop=False)
        second = Path(self.directory.name) / 'Rest.vrma'
        second.touch()
        save_properties(second,dict(loopable=True,startup=False,is_idle=True))
        self.bridge.scanAnimations()
        avatar=Path(self.directory.name)/'new.vrm'
        avatar.touch()
        self.bridge.loadModel(str(avatar))
        self.wait_for(lambda:self.state['animation_path']==str(entrance) and not self.bridge.busy)
        self.finish_current_motion()
        self.wait_for(lambda:self.state['animation_path']==str(idle) and not self.bridge.busy)
        self.assertFalse(self.state['loop'])
        self.finish_current_motion()
        self.wait_for(lambda:self.state['animation_path']==str(second) and not self.bridge.busy)
        self.assertFalse(self.state['loop'])
        self.finish_current_motion()
        self.wait_for(lambda:self.state['animation_path']==str(idle) and not self.bridge.busy)

    def test_loopable_idle_pool_rotates_and_waits_for_speech_then_manual_pause_wins(self):
        from vrm_overlay.animation_config import save_properties
        _, idle = self.motion_library()
        second = Path(self.directory.name) / 'Rest.vrma'
        second.touch()
        save_properties(second,dict(loopable=True,startup=False,is_idle=True))
        self.bridge.scanAnimations()
        self.bridge.resumeIdle()
        self.wait_for(lambda:self.state['animation_path']==str(idle) and not self.bridge.busy)
        self.assertFalse(self.state['loop'])
        with patch.object(type(self.bridge._speech),'busy',property(lambda self:True)):
            self.finish_current_motion()
            QTest.qWait(100)
            self.assertEqual(self.state['animation_path'],str(idle))
        self.bridge._maybe_idle()
        self.wait_for(lambda:self.state['animation_path']==str(second) and not self.bridge.busy)
        self.assertFalse(self.state['loop'])
        self.bridge.command('pause',{})
        self.wait_for(lambda:not self.state['playing'] and not self.bridge.busy)
        self.finish_current_motion()
        QTest.qWait(80)
        self.assertEqual(self.state['animation_path'],str(second))
        self.bridge.resumeIdle()
        self.wait_for(lambda:self.state['animation_path']==str(idle) and not self.bridge.busy)

    def test_single_loopable_idle_stays_resident(self):
        _, idle = self.motion_library()
        self.bridge.resumeIdle()
        self.wait_for(lambda:self.state['animation_path']==str(idle) and not self.bridge.busy)
        self.assertTrue(self.state['loop'])
        loaded = sum(c['action']=='load_animation' for c in self.commands)
        self.state['time'] = 1.5
        self.bridge.refresh()
        QTest.qWait(100)
        self.assertEqual(sum(c['action']=='load_animation' for c in self.commands),loaded)

    def test_character_walk_waits_for_get_up_and_cancellation_stops_the_route(self):
        from vrm_overlay.animation_config import save_properties
        root=Path(self.directory.name)
        lying,getup,walk=[root/(name+'.vrma') for name in ('Lying','GetUp','Walk')]
        for path,start,end in ((lying,'lying','lying'),(getup,'lying','standing'),(walk,'standing','standing')):
            path.touch()
            save_properties(path,dict(loopable=path!=getup,startup=False,is_idle=path==lying,
                                       entry_pose=start,exit_pose=end,floor_contact=False))
        self.bridge.scanAnimations()
        self.state.update(animation_path=str(lying),playing=True,time=1,duration=1,loop=True)
        self.bridge.refresh()
        self.wait_for(lambda:self.bridge.state['animation_path']==str(lying))
        done=[]
        self.bridge.queueCharacterAnimation(self.bridge._animation_commands(str(walk)),'Walk',done=lambda reply:done.append(True))
        self.wait_for(lambda:self.bridge.state['animation_path']==str(getup) and not self.bridge.busy)
        self.assertFalse(done)
        self.finish_current_motion()
        self.wait_for(lambda:self.bridge.state['animation_path']==str(walk) and bool(done) and not self.bridge.busy)
        count=len(self.commands);already=[]
        self.bridge.queueCharacterAnimation(self.bridge._animation_commands(str(getup)),'Already up',done=already.append)
        self.assertEqual(len(self.commands),count)
        self.assertEqual(already[0]['data']['already_in_pose'],'standing')
        self.state.update(animation_path=str(lying),playing=True,time=1,duration=1,loop=True)
        self.bridge.refresh()
        self.wait_for(lambda:self.bridge.state['animation_path']==str(lying))
        self.bridge.queueCharacterAnimation(self.bridge._animation_commands(str(walk)),'Walk')
        self.wait_for(lambda:self.bridge.state['animation_path']==str(getup) and not self.bridge.busy)
        self.bridge.command('pause',{})
        self.wait_for(lambda:not self.state['playing'] and not self.bridge.busy)
        self.state.update(playing=True,time=2)
        self.bridge.refresh();QTest.qWait(100)
        self.assertEqual(self.state['animation_path'],str(getup))

    def test_pose_matching_idle_pool_and_starter_model_library_selection(self):
        from vrm_overlay.animation_config import save_properties
        _,standing=self.motion_library()
        lying=Path(self.directory.name)/'Lying.vrma';lying.touch()
        save_properties(lying,dict(loopable=True,startup=False,is_idle=True,
                                   entry_pose='lying',exit_pose='lying',floor_contact=False))
        self.bridge.scanAnimations()
        self.state.update(animation_path=str(lying),time=1,duration=1,playing=True,loop=True)
        self.bridge.refresh();self.wait_for(lambda:self.bridge.state['animation_path']==str(lying))
        self.assertEqual(self.bridge._choose_idle()['path'],str(lying))
        avatar=next(e for e in self.bridge.starterAvatars if e['rig']=='generic')
        self.bridge.loadModel(avatar['path'])
        self.wait_for(lambda:self.bridge.state['model_path']==avatar['path'] and self.bridge.state['animation_path'].endswith('/fox/idle.glb') and not self.bridge.busy)
        self.assertEqual(self.bridge.animationFolder,avatar['animations'])
        self.assertFalse(any(e['llm_enabled'] for e in self.bridge.animationFiles))

    def test_motion_owner_waits_for_post_play_state_before_matching_paths(self):
        with patch.object(self.bridge, 'refresh'):
            self.bridge.queueCharacterAnimation(self.bridge._animation_commands(str(self.files[1])), 'Character B')
            self.wait_for(lambda:not self.bridge.busy and self.bridge._motion is not None)
            self.assertNotEqual(self.bridge.state['animation_path'],str(self.files[1]))
            self.bridge._maybe_idle()
            self.assertIsNotNone(self.bridge._motion)
        self.bridge.refresh()
        self.wait_for(lambda:self.bridge.state['animation_path']==str(self.files[1]))
        self.assertIsNotNone(self.bridge._motion)

    def test_properties_editor_preserves_tuning_and_exposes_roles_to_prompt(self):
        path=self.files[1]
        path.with_suffix('.cfg').write_text('# Keep me\nspring.drag=1.250\nbounds.world_w=2.345\nloopable=0\n')
        self.bridge.scanAnimations()
        self.bridge.setAnimationLlmEnabled(1,True)
        self.load_qml()
        self.click('animationPropertiesButton1')
        QTest.qWait(25)
        dialog=self.window.findChild(QObject,'animationPropertiesDialog')
        self.assertTrue(dialog.property('visible'))
        dialog.findChild(QQuickItem,'animationLoopableProperty').setProperty('checked',True)
        dialog.findChild(QQuickItem,'animationStartupProperty').setProperty('checked',True)
        dialog.findChild(QQuickItem,'animationExitProperty').setProperty('checked',True)
        self.click('saveAnimationPropertiesButton')
        self.wait_for(lambda:not dialog.property('visible'))
        text=path.with_suffix('.cfg').read_text()
        self.assertIn('# Keep me',text)
        self.assertIn('spring.drag=1.250',text)
        self.assertIn('bounds.world_w=2.345',text)
        self.assertIn('startup=1',text)
        self.assertIn('is_exit=1',text)
        self.assertIn('loopable=1',text)
        self.assertIn('startup/entrance',self.bridge.chat.prompt)
        other=Controller(self.bridge.socketPath,attach=True,animation_dir=self.directory.name,settings=self.bridge._settings)
        self.addCleanup(other.shutdown)
        self.assertTrue(other.animationFiles[1]['loopable'])
        self.assertTrue(other.animationFiles[1]['startup'])

    def test_chat_one_shot_finishes_before_returning_to_an_idle_unavailable_to_llm(self):
        from chat_http_fixture import ChatServer
        _entrance,idle=self.motion_library()
        self.bridge.setAnimationLlmEnabled(1,True)
        server=ChatServer(['[[animation:b]]Hello!'])
        self.addCleanup(server.close)
        chat=self.bridge.chat
        self.assertTrue(chat.saveSettings({**chat.config,'endpoint':server.endpoint,'model':'fixture','no_key':True,'read_aloud':False}))
        chat.send('Wave')
        self.wait_for(lambda:bool(server.requests) and not chat.busy and not self.bridge.busy)
        self.assertEqual(self.state['animation_path'],str(self.files[1]))
        self.assertFalse(self.state['loop'])
        self.finish_current_motion()
        self.wait_for(lambda:self.state['animation_path']==str(idle) and not self.bridge.busy)
        self.assertNotIn('[[animation:idle]]',server.requests[0]['body']['messages'][0]['content'])

    def test_disconnect_does_not_stop_attached_server(self):
        self.bridge.disconnectRuntime()
        QTest.qWait(20)
        self.assertFalse(self.bridge.connected)
        self.assertFalse(any(c["action"] == "shutdown" for c in self.commands))
        self.assertFalse(self.bridge.lastError)
        self.bridge.connectRuntime()
        self.wait_for(lambda: self.bridge.connected)

    def test_external_agent_source_disables_builtin_chat_and_revokes_presentations(self):
        self.load_qml()
        self.bridge.setExternalAgent(True)
        QTest.qWait(20)
        self.assertEqual(self.window.findChild(QQuickItem, 'conversationSource').property('currentIndex'), 1)
        self.assertFalse(self.window.findChild(QQuickItem, 'openChatButton').property('enabled'))
        self.bridge.chat.send('This must not start a model request.')
        self.assertFalse(self.bridge.chat.busy)
        self.assertIn('external agent', self.bridge.chat.error)
        identifier = self.bridge.presentations.submit('fixture', expression='happy')['id']
        self.bridge.setExternalAgent(False)
        self.assertEqual(self.bridge.presentations.status('fixture', identifier)['state'], 'cancelled')
        self.assertEqual(self.bridge._settings.value('chat/source'), 'builtin')

    def test_speech_profiles_survive_model_switch_and_controller_restart(self):
        self.load_qml()
        speech = self.bridge.speech
        self.assertEqual(speech.config["model"], "chatterbox-nano")
        self.assertEqual(speech.config["device"], "vulkan")
        self.assertEqual(self.window.findChild(QQuickItem, "ttsDeviceSelector").property("currentIndex"), 0)
        speech.setOption("model_path", "nano.gguf")
        speech.setOption("device", "cpu")
        speech.selectModel("chatterbox-turbo")
        speech.setOption("model_path", "turbo.gguf")
        speech.selectProvider("piper")
        speech.setOption("model_path", "voice.onnx")
        speech.selectProvider("crispasr")
        self.assertEqual(speech.config["model"], "chatterbox-turbo")
        speech.selectModel("chatterbox-nano")
        selector = self.window.findChild(QQuickItem, "ttsModelSelector")
        self.assertEqual(selector.property("currentIndex"), 0)
        other = Controller(self.bridge.socketPath, attach=True, settings=self.bridge._settings)
        self.addCleanup(other.shutdown)
        self.assertEqual(other.speech.config["model_path"], "nano.gguf")
        self.assertEqual(other.speech.config["device"], "cpu")

    def test_qml_speak_uses_existing_transport_and_drains_audio(self):
        class Synth:
            def synth_wav(self, text, output, stop_event=None):
                with wave.open(str(output), "wb") as wav:
                    wav.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                    wav.writeframes(struct.pack("<h", 900)*6000)
        with patch("vrm_overlay.qt_speech.create_tts", return_value=Synth()) as factory:
            self.load_qml()
            self.window.findChild(QQuickItem, "workspaceTabs").setProperty("currentIndex", 4)
            QTest.qWait(20)
            # Conversation controls add scrollable content above the preview.
            flickable = self.window.findChild(QQuickItem, 'speechPanel').property('contentItem')
            button = self.window.findChild(QQuickItem, 'speakPreviewButton')
            bottom = button.mapToItem(flickable, QPointF(0, button.height())).y()
            flickable.setProperty('contentY', max(0, flickable.property('contentY') + bottom - flickable.height() + 8))
            QTest.qWait(20)
            self.click("speakPreviewButton")
            self.wait_for(lambda: not self.bridge.speech.busy)
            self.assertFalse(self.bridge.speech.error)
            self.assertEqual(b"".join(self.audio_chunks), struct.pack("<h", 900)*6000)
            self.assertEqual(factory.call_args.args[0].model, "chatterbox-nano")
            self.assertEqual([c["action"] for c in self.commands].count("audio_stream_end"), 1)

    def test_switch_during_synthesis_discards_late_audio(self):
        started, release = threading.Event(), threading.Event()
        class Synth:
            def synth_wav(self, text, output, stop_event=None):
                started.set()
                release.wait(2)
                with wave.open(str(output), "wb") as wav:
                    wav.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                    wav.writeframes(bytes(4800))
        with patch("vrm_overlay.qt_speech.create_tts", return_value=Synth()):
            self.bridge.speech.speak("old")
            self.wait_for(started.is_set)
            self.bridge.speech.selectModel("chatterbox-turbo")
            release.set()
            QTest.qWait(100)
            self.assertFalse(self.audio_chunks)
            self.assertFalse(any(c["action"] == "audio_stream_begin" for c in self.commands))
            self.assertFalse(self.bridge.speech.busy)

    def test_audio_failure_ends_speech_without_leaving_it_busy(self):
        class Synth:
            def synth_wav(self, text, output, stop_event=None):
                with wave.open(str(output), "wb") as wav:
                    wav.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                    wav.writeframes(bytes(4800))
        self.fail_action = "audio_stream_chunk"
        with patch("vrm_overlay.qt_speech.create_tts", return_value=Synth()):
            self.bridge.speech.speak("hello")
            self.wait_for(lambda: bool(self.bridge.speech.error))
            self.assertFalse(self.bridge.speech.busy)
            self.assertIn("deliberate failure", self.bridge.speech.error)

    def test_switch_during_playback_cancels_audio_and_discards_pending_chunks(self):
        class Synth:
            def synth_wav(self, text, output, stop_event=None):
                with wave.open(str(output), "wb") as wav:
                    wav.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                    wav.writeframes(bytes(200000))
        self.block_audio = True
        with patch("vrm_overlay.qt_speech.create_tts", return_value=Synth()):
            self.bridge.speech.speak("old playback")
            self.wait_for(lambda: bool(self.audio_chunks))
            count = len(self.audio_chunks)
            self.bridge.speech.selectModel("chatterbox-turbo")
            self.wait_for(lambda: not self.audio_open)
            QTest.qWait(100)
            self.assertEqual(len(self.audio_chunks), count)
            self.assertFalse(self.bridge.speech.busy)
