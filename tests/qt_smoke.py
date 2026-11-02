#!/usr/bin/env python3
"""Exercise QML controls and all local animation files against the actual renderer.

Requires an X11 display and user-supplied assets. The Qt control window
uses offscreen rendering; the avatar renderer still opens on the desktop.
"""
import os
import json
import argparse
from pathlib import Path
import sys
import shutil
import tempfile
import time
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["QT_QPA_PLATFORMTHEME"] = "basic"
os.environ.setdefault("QT_QUICK_BACKEND", "software")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QPoint, QSettings, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from vrm_overlay.qt_controller import Controller

ROOT = Path(__file__).resolve().parent.parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--speech", action="store_true", help="Also synthesize Nano through the real CrispASR sidecar")
    parser.add_argument("--chat", action="store_true", help="Exercise a streamed local LLM fixture with real Nano speech and avatar cues")
    parser.add_argument("--speech-device", choices=["cpu", "vulkan"], default="vulkan")
    parser.add_argument("--model", type=Path, default=Path(os.environ.get("VRM_SMOKE_MODEL", ROOT / "test.vrm")))
    parser.add_argument("--animation-dir", type=Path, default=Path(os.environ.get("VRM_SMOKE_ANIMATIONS", ROOT / "animation")))
    parser.add_argument("--reference-fixture", action="store_true", help="Require the original local avatar's collider and stance coverage")
    args = parser.parse_args()
    if not args.model.is_file():
        parser.error("Avatar not found; pass --model or VRM_SMOKE_MODEL (see docs/development.md)")
    if not args.animation_dir.is_dir() or not any(p.suffix.lower() in (".vrma", ".glb") for p in args.animation_dir.iterdir() if p.is_file()):
        parser.error("No animations found; pass --animation-dir or VRM_SMOKE_ANIMATIONS")
    QQuickStyle.setStyle("Fusion")
    app = QGuiApplication([])
    app.setQuitOnLastWindowClosed(False)
    with tempfile.TemporaryDirectory(prefix="vrm-studio-smoke-") as directory:
        root = Path(directory)
        bridge = Controller(str(root / "runtime.sock"), model=str(args.model.resolve()),
                            animation_dir=str(args.animation_dir.resolve()),
                            show_studio=True, renderer_settings=str(root / "renderer.cfg"),
                            settings=QSettings(str(root / "settings.ini"), QSettings.IniFormat))
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty("bridge", bridge)
        engine.load(QUrl.fromLocalFile(str(ROOT / "vrm_overlay/qml/Main.qml")))
        assert engine.rootObjects(), "QML did not load"
        window = engine.rootObjects()[0]

        def wait(predicate, timeout=35):
            deadline = time.monotonic() + timeout
            while not predicate():
                if bridge.lastError:
                    raise AssertionError(bridge.lastError + "\n" + bridge.logText[-3000:])
                if time.monotonic() > deadline:
                    raise AssertionError("Timed out: " + bridge.status + "\n" + bridge.logText[-3000:])
                QTest.qWait(10)

        def click(name):
            item = window.findChild(QQuickItem, name)
            assert item is not None and item.isEnabled(), name + " is unavailable"
            point = item.mapToScene(item.boundingRect().center())
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, QPoint(round(point.x()), round(point.y())))

        def command(action, values, predicate=lambda: True):
            bridge.command(action, values)
            wait(lambda: not bridge.busy)
            revision=bridge._state_revision
            bridge.refresh()
            wait(lambda: bridge._state_revision>revision and not bridge.busy and predicate())

        try:
            bridge.connectRuntime()
            wait(lambda: bridge.connected and bridge.state["model_loaded"] and not bridge.busy)
            startup = next((f for f in bridge.animationFiles if f["startup"]), None)
            if startup and any(f["is_idle"] for f in bridge.animationFiles):
                assert bridge._motion and bridge._motion["mode"] == "startup", bridge._motion
                assert not bridge.state["loop"], "Startup must play once"
                wait(lambda: bridge._motion and bridge._motion["mode"] == "idle", timeout=60)
                print("Startup check: entrance completed once, then transitioned to configured idle", flush=True)
            assert bridge.state["lip_sync"], "Lip sync should be enabled before any audio command"
            physics=bridge.state["physics"]
            if args.reference_fixture:
                assert bridge.state["foot_lock"]["supported"] == 2, bridge.state["foot_lock"]
                assert physics["garment_chains"] == 6, physics
                assert physics["arm_colliders"] >= 16, physics
            print(f"Physics: {physics['garment_chains']} garment chains, {physics['arm_colliders']} arm volumes",flush=True)
            command("set_auto_resize", {"enabled": False})
            assert bridge.animationFiles, "No animations in the selected library"
            for index, entry in enumerate(bridge.animationFiles):
                bridge.playAnimation(index)
                wait(lambda: bridge.selectedAnimation == index and not bridge.busy)
                assert bridge.state["playing"], entry["file"] + " did not start"
                assert bridge.state["duration"] > 0, entry["file"] + " has no duration"
                print(f"Animation {index + 1}/{len(bridge.animationFiles)}: {entry['file']}", flush=True)
            # Let representative poses evolve beyond their transition frames.
            import math
            observed_plant=False
            for name in ("Relax", "restless_arms", "push_left", "push_right"):
                index=next((i for i,f in enumerate(bridge.animationFiles) if f["name"]==name),None)
                if index is None:
                    continue
                bridge.playAnimation(index)
                wait(lambda: bridge.selectedAnimation==index and not bridge.busy)
                wait(lambda: not bridge.state["blend"]["active"])
                maximum=0
                for _ in range(4):
                    QTest.qWait(250)
                    physics=bridge.state["physics"]
                    assert math.isfinite(physics["max_penetration"]), physics
                    maximum=max(maximum,physics["garment_arm_penetration"])
                    for side in ("left", "right"):
                        foot=bridge.state["foot_lock"][side]
                        assert math.isfinite(foot["error"]), foot
                        if foot["planted"] and foot["weight"] >= 0.99:
                            observed_plant=True
                            assert foot["error"] < 0.01, foot
                feet=bridge.state["foot_lock"]
                print(f"Motion check {name}: peak garment/arm proxy overlap {maximum*1000:.1f} mm; feet {feet['left']['planted']}/{feet['right']['planted']}, error {feet['left']['error']*1000:.1f}/{feet['right']['error']*1000:.1f} mm; raw height {feet['left']['height']:.3f}/{feet['right']['height']:.3f}",flush=True)
            if args.reference_fixture:
                assert observed_plant, "No planted stance was detected in the motion checks"
            jump=next((i for i,f in enumerate(bridge.animationFiles) if f["name"]=="Jump"),None)
            if jump is not None:
                bridge.playAnimation(jump)
                wait(lambda: bridge.selectedAnimation==jump and not bridge.busy)
                deadline=time.monotonic()+min(bridge.state["duration"]+0.3,10)
                airborne=0
                while time.monotonic()<deadline:
                    QTest.qWait(25)
                    for side in ("left", "right"):
                        foot=bridge.state["foot_lock"][side]
                        if foot["height"]>0.05:
                            assert not foot["planted"], foot
                            airborne+=1
                assert airborne>0, "Jump never entered an airborne contact state"
                print("Jump check: airborne feet release their anchors",flush=True)
            command("set_foot_lock", {"enabled": False}, lambda: not bridge.state["foot_lock"]["enabled"])
            command("set_foot_lock", {"enabled": True}, lambda: bridge.state["foot_lock"]["enabled"])
            previous = bridge.selectedAnimation
            click("nextAnimationButton")
            wait(lambda: bridge.selectedAnimation == (previous + 1) % len(bridge.animationFiles) and not bridge.busy)
            click("previousAnimationButton")
            wait(lambda: bridge.selectedAnimation == previous and not bridge.busy)
            click("playPauseButton")
            wait(lambda: not bridge.state["playing"] and not bridge.busy)
            command("set_time", {"t": 0.2}, lambda: abs(bridge.state["time"] - 0.2) < 0.02)
            command("set_playback", {"speed": 0.5, "loop": True}, lambda: bridge.state["speed"] == 0.5)
            click("playPauseButton")
            wait(lambda: bridge.state["playing"] and not bridge.busy)
            initial_blink = bridge.state["blink"]["enabled"]
            click("autoBlinkSwitch")
            wait(lambda: bridge.state["blink"]["enabled"] != initial_blink and not bridge.busy)
            click("autoBlinkSwitch")
            wait(lambda: bridge.state["blink"]["enabled"] == initial_blink and not bridge.busy)
            assert bridge.state["expressions"], "No expressions found"
            click("applyExpressionButton")
            wait(lambda: not bridge.busy)
            command("clear_expressions", {})
            command("set_spring", {"stiffness": 1.25, "cloth_mode": True},
                    lambda: bridge.state["spring"]["stiffness"] == 1.25 and bridge.state["spring"]["cloth_mode"])
            command("reset_spring", {})
            command("set_blend", {"duration": 0.4, "seam": 0.2, "group": 3, "factor": 0.9},
                    lambda: abs(bridge.state["blend"]["duration"] - 0.4) < 0.001)
            for shader in ("toon", "pbr", "anime"):
                command("set_render", {"shader": shader}, lambda: bridge.state["shader"] == shader)
            wav_path = root / "silence.wav"
            with wave.open(str(wav_path), "wb") as wav:
                wav.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                wav.writeframes(bytes(4800))
            bridge.playAudio(str(wav_path))
            wait(lambda: not bridge.busy and bridge.state["lip_sync"])
            command("audio_cancel", {})
            if args.speech:
                speech = bridge.speech
                speech.selectModel("chatterbox-nano")
                speech.setOption("device", args.speech_device)
                statuses = []
                speech.changed.connect(lambda: statuses.append(speech.status))
                speech.speak("Hello! I am your desktop companion.")
                wait(lambda: not speech.busy, timeout=900)
                assert not speech.error, speech.error
                assert "Speaking" in statuses, statuses
                assert bridge.state["lip_sync"]
                print(f"Speech check: real Nano/{args.speech_device}, synthesized PCM playback and drain passed", flush=True)
            if args.chat:
                from chat_http_fixture import ChatServer
                server = ChatServer(["[[expression:happy]][gasp] Hello! ", "[[animation:thinking]]I am your desktop companion. [[animation:idle]]"])
                try:
                    speech = bridge.speech
                    speech.selectModel("chatterbox-nano")
                    speech.setOption("device", args.speech_device)
                    statuses = []
                    speech.changed.connect(lambda: statuses.append(speech.status))
                    face_scales = []
                    def record_face():
                        face = bridge.state.get("face", {})
                        if face.get("speech_active"):
                            face_scales.append(face["emotion_scale"])
                    bridge.stateChanged.connect(record_face)
                    chat = bridge.chat
                    assert chat.saveSettings({**chat.config, "endpoint": server.endpoint, "model": "local-fixture", "no_key": True})
                    click("openChatButton")
                    from PySide6.QtCore import QObject
                    chat_window = window.findChild(QObject, "chatWindow")
                    chat_window.findChild(QQuickItem, "chatInput").setProperty("text", "Say hello and show a thinking pose.")
                    item = chat_window.findChild(QQuickItem, "sendChatButton")
                    point = item.mapToScene(item.boundingRect().center())
                    QTest.mouseClick(chat_window, Qt.LeftButton, Qt.NoModifier, QPoint(round(point.x()), round(point.y())))
                    wait(lambda: bool(server.requests) and not chat.busy, timeout=900)
                    assert not chat.error, chat.error
                    assert "Speaking" in statuses, statuses
                    assert face_scales and min(face_scales) < 0.6, face_scales
                    assert "[[" not in chat.messages[-1]["text"], chat.messages
                    assert bridge.state["lip_sync"]
                    wait(lambda: bridge.state["animation_path"].endswith("Relax.vrma"))
                    wait(lambda: bridge.state.get("face", {}).get("emotion_scale", 0) > 0.99)
                    bridge.stateChanged.disconnect(record_face)
                    chat_window.grabWindow().save("/tmp/vrm-chat-connected.png")
                    chat_window.close()
                    print(f"Chat check: streamed API fixture, real Nano/{args.speech_device}, QML send, expressions, thinking/idle gestures and playback drain passed", flush=True)
                finally:
                    server.close()
            window.grabWindow().save("/tmp/vrm-studio-connected.png")
            # Verify persistence without changing a source animation's tuning file.
            copied = root / "tuning.vrma"
            shutil.copyfile(bridge.animationFiles[0]["path"], copied)
            from vrm_overlay.animation_config import save_properties
            save_properties(copied, dict(loopable=False, startup=False, is_idle=False))
            bridge.setAnimationFolder(str(root))
            bridge.playAnimation(0)
            wait(lambda: bridge.state["animation_path"] == str(copied) and not bridge.busy)
            assert not bridge.state["animation_properties"]["loopable"]
            for values in ({"action": "set_playback", "loop": True},
                           {"action": "blend_to", "index": 0, "loop": True},
                           {"action": "blend_to", "index": 0, "count": 2}):
                rejected = []
                bridge._queue([values], "Check one-shot restriction", failed=rejected.append)
                wait(lambda: bool(rejected))
                assert "loopable=0" in rejected[0], rejected
            command("set_spring", {"stiffness": 1.25})
            command("set_blend", {"seam": 0.2})
            command("save_tuning", {})
            saved = copied.with_suffix(".cfg").read_text()
            assert "spring.stiffness" not in saved, saved
            assert "anim.seam_blend_time=0.200" in saved, saved
            assert "loopable=0" in saved and "startup=0" in saved and "is_idle=0" in saved, saved
            original_model=bridge.state['model_path']
            profiles=root/'renderer.cfg.physics.json'
            assert json.loads(profiles.read_text())['models'][str(Path(original_model).resolve())]['stiffness']==1.25
            # Old animation physics must not override a model's live settings.
            with copied.with_suffix('.cfg').open('a') as config:
                config.write('\nspring.stiffness=4.0\nspring.gravity=0.01\n# Preserve legacy tuning\n')
            legacy=copied.with_suffix('.cfg').read_text()
            command('load_animation',dict(path=str(copied)))
            assert bridge.state['spring']['stiffness']==1.25 and bridge.state['spring']['gravity']==1
            another=root/'another.vrm'
            shutil.copyfile(original_model,another)
            command('load',dict(path=str(another)))
            assert bridge.state['spring']['stiffness']==1,bridge.state['spring']
            command('set_spring',dict(stiffness=2.5,garment_collisions=False))
            command('save_physics',{})
            command('load',dict(path=original_model))
            assert bridge.state['spring']['stiffness']==1.25,bridge.state['spring']
            command('load_animation',dict(path=str(copied)))
            assert bridge.state['spring']['stiffness']==1.25,bridge.state['spring']
            command('reset_physics',{})
            assert bridge.state['spring']['stiffness']==1 and bridge.state['physics']['garment_collisions']
            assert copied.with_suffix('.cfg').read_text()==legacy,'Physics reset modified animation metadata'
            command('load',dict(path=str(another)))
            assert bridge.state['spring']['stiffness']==2.5 and not bridge.state['physics']['garment_collisions']
            command('load',dict(path=original_model))
            command('load_animation',dict(path=str(copied)))
            assert bridge.state['spring']['stiffness']==1 and bridge.state['spring']['gravity']==1
            print('Model physics: animation independence, legacy preservation, separate profiles, reload and persisted reset passed',flush=True)
            command("pause", {})
            paused_time = bridge.state["time"]
            assert bridge.saveAnimationProperties(str(copied), dict(loopable=True, startup=False, is_idle=False))
            wait(lambda: not bridge.busy and bridge.state["animation_properties"]["loopable"])
            assert abs(bridge.state["time"] - paused_time) < 0.02, bridge.state["time"]
            command("set_playback", {"loop": True}, lambda: bridge.state["loop"])
            print("Animation metadata check: loop restrictions, config preservation and live reload without seeking passed", flush=True)
            print("Qt Quick smoke passed: all animations, next/previous, pause/seek/speed, blinking, expressions, springs, shaders and audio.")
        finally:
            bridge.shutdown()
            window.close()
            engine.deleteLater()
            app.processEvents()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
