"""Wire compatibility with the official MCP client over a real stdio session."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from vrm_overlay.mcp_server import supported_sdk

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    import test_presentation as fixtures
    HAS_QT = fixtures.HAS_QT
    HAS_SDK = supported_sdk()
except ImportError:
    HAS_SDK = False
    HAS_QT = False

ROOT = Path(__file__).resolve().parent.parent


@unittest.skipUnless(HAS_SDK and HAS_QT, 'Install requirements-mcp.txt and PySide6 for protocol integration')
class McpProtocolTests(fixtures.PresentationFixture if HAS_SDK and HAS_QT else unittest.TestCase):
    def run_adapter(self, scenario, *, advanced=False):
        from vrm_overlay.qt_companion import CompanionServer
        with tempfile.TemporaryDirectory() as directory:
            path=str(Path(directory)/'companion.sock')
            server=CompanionServer(self.runtime,path)
            async def connected():
                parameters=StdioServerParameters(command=sys.executable,
                    args=['-m','vrm_overlay.mcp_server','--companion-socket',path]+(['--advanced-tools'] if advanced else []),
                    env=dict(os.environ,PYTHONPATH=str(ROOT)))
                async with stdio_client(parameters) as (read,write):
                    async with ClientSession(read,write,message_handler=on_message) as client:
                        await client.initialize()
                        await scenario(client,notifications)
            notifications=[]
            async def on_message(message):notifications.append(message)
            try:self.threaded(lambda:asyncio.run(connected()),timeout=20)
            finally:server.close()

    def test_simple_speech_prompt_resources_notifications_progress_and_timeout(self):
        from PySide6.QtCore import QTimer
        from mcp import types
        from pydantic import AnyUrl
        self.runtime.chat.config=dict(character='You are Foxy. Speak gently.',endpoint='secret-endpoint')
        original=self.runtime.speech.speak
        def speak(text,**kwargs):
            original(text,**kwargs)
            if text != 'Keep running.':
                QTimer.singleShot(180,lambda:setattr(self.runtime.speech,'busy',False))
        self.runtime.speech.speak=speak
        async def scenario(client,notifications):
            tools=await client.list_tools()
            self.assertEqual(len(tools.tools),9)
            self.assertNotIn('avatar_perform',[t.name for t in tools.tools])
            ready=await client.call_tool('avatar_ready',{})
            self.assertTrue(ready.structuredContent['can_say'])
            self.assertNotIn('gestures',ready.structuredContent)
            prompt=await client.call_tool('avatar_prompt',{})
            self.assertEqual(prompt.structuredContent['character_prompt'],self.runtime.chat.config['character'])
            self.assertNotIn('secret-endpoint',str(prompt))
            template=await client.get_prompt('avatar_character')
            self.assertEqual(template.messages[0].content.text,prompt.structuredContent['system_prompt'])
            resources=await client.list_resources()
            self.assertEqual(len(resources.resources),4)
            snapshot=await client.read_resource(AnyUrl('avatar://prompt'))
            self.assertEqual(json.loads(snapshot.contents[0].text)['system_prompt'],template.messages[0].content.text)
            await client.subscribe_resource(AnyUrl('avatar://session'))
            progress=[]
            async def changed(value,total,message):progress.append((value,message))
            speech=await client.call_tool('avatar_say',dict(text='Hello, human.'),progress_callback=changed)
            self.assertFalse(speech.isError)
            self.assertEqual(speech.structuredContent['state'],'completed')
            self.assertEqual(speech.structuredContent['spoken_text'],'Hello, human.')
            self.assertFalse(self.runtime.speech.busy)
            self.assertGreaterEqual(len(progress),2)
            self.assertEqual([p[0] for p in progress],sorted(set(p[0] for p in progress)))
            deadline=asyncio.get_running_loop().time()+2
            while not any(isinstance(n,types.ServerNotification) and isinstance(n.root,types.ResourceUpdatedNotification) for n in notifications):
                self.assertLess(asyncio.get_running_loop().time(),deadline)
                await asyncio.sleep(.02)
            session=await client.read_resource(AnyUrl('avatar://session'))
            self.assertEqual(json.loads(session.contents[0].text)['presentations'][-1]['state'],'completed')
            await client.unsubscribe_resource(AnyUrl('avatar://session'))
            pending=await client.call_tool('avatar_say',dict(text='Keep running.',timeout_seconds=.1))
            self.assertTrue(pending.structuredContent['wait_timed_out'])
            self.assertFalse(pending.structuredContent['done'])
            self.assertEqual(self.runtime.speech.utterances.count('Keep running.'),1)
            await client.call_tool('avatar_stop',{})
            stopped=await client.call_tool('avatar_wait',dict(id=pending.structuredContent['id']))
            self.assertEqual(stopped.structuredContent['state'],'cancelled')
            self.assertEqual(stopped.structuredContent['reason'],'agent_cancel')
        self.run_adapter(scenario)

    def test_mode_error_is_structured_and_names_the_exact_studio_setting(self):
        self.runtime.externalAgent=False
        async def scenario(client,notifications):
            result=await client.call_tool('avatar_say',dict(text='Hi.'))
            self.assertTrue(result.isError)
            self.assertEqual(result.structuredContent['code'],'external_agent_disabled')
            self.assertIn('Speech → Conversation → External agent (MCP)',result.structuredContent['message'])
            self.assertFalse(self.runtime.speech.utterances)
        self.run_adapter(scenario)

    def test_advanced_tool_discovery_keeps_legacy_names(self):
        async def scenario(client,notifications):
            tools=await client.list_tools()
            self.assertIn('avatar_present',[t.name for t in tools.tools])
            self.assertIn('avatar_perform',[t.name for t in tools.tools])
        self.run_adapter(scenario,advanced=True)

    def test_sdk_cancellation_stops_only_the_waited_presentation(self):
        from mcp import types
        from mcp.shared.exceptions import McpError
        async def scenario(client,notifications):
            # The SDK does not emit protocol cancellation when a Python task is
            # cancelled. Send the actual client notification with its wire ID.
            request_id=client._request_id
            speaking=asyncio.create_task(client.call_tool('avatar_say',dict(text='Interrupt me.')))
            deadline=asyncio.get_running_loop().time()+3
            while not self.runtime.speech.utterances:
                self.assertLess(asyncio.get_running_loop().time(),deadline)
                await asyncio.sleep(.01)
            queued=await client.call_tool('avatar_say',dict(text='Leave me queued.',wait=False))
            await client.send_notification(types.ClientNotification(types.CancelledNotification(
                params=types.CancelledNotificationParams(requestId=request_id,reason='User interrupted'))))
            with self.assertRaises(McpError):await speaking
            await asyncio.sleep(.2)
            snapshot=await client.read_resource('avatar://session')
            jobs=json.loads(snapshot.contents[0].text)['presentations']
            self.assertEqual(jobs[0]['state'],'cancelled')
            self.assertEqual(jobs[0]['reason'],'agent_cancel')
            self.assertNotEqual(jobs[1]['state'],'cancelled')
            await client.call_tool('avatar_stop',{})
        self.run_adapter(scenario)

    def test_official_client_discovers_validates_and_calls_the_server(self):
        from vrm_overlay.qt_companion import CompanionServer
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / 'companion.sock')
            server = CompanionServer(self.runtime, path)
            async def scenario():
                parameters = StdioServerParameters(command=sys.executable,
                    args=['-m', 'vrm_overlay.mcp_server', '--companion-socket', path],
                    env=dict(os.environ, PYTHONPATH=str(ROOT)))
                async with stdio_client(parameters) as (read, write):
                    async with ClientSession(read, write) as client:
                        initialized = await client.initialize()
                        self.assertEqual(initialized.serverInfo.name, 'domovushka')
                        tools = await client.list_tools()
                        self.assertEqual(len(tools.tools), 9)
                        self.assertEqual(tools.tools[0].name, 'avatar_say')
                        bad = await client.call_tool('avatar_present', dict(text='Hi', command='rm'))
                        self.assertTrue(bad.isError)
                        caps = await client.call_tool('avatar_capabilities', {})
                        self.assertTrue(caps.structuredContent['external_agent'])
                        self.assertNotIn('model_path', caps.structuredContent)
                        accepted = await client.call_tool('avatar_present', dict(text='Hello from an external agent.'))
                        self.assertFalse(accepted.isError)
                        identifier = accepted.structuredContent['id']
                        state = await client.call_tool('avatar_status', dict(presentation_id=identifier))
                        self.assertIn(state.structuredContent['state'], ('queued', 'running', 'presenting'))
                        cancelled = await client.call_tool('avatar_cancel', dict(presentation_id=identifier))
                        self.assertEqual(cancelled.structuredContent['state'], 'cancelled')
            try:
                self.threaded(lambda: asyncio.run(scenario()), timeout=20)
            finally:
                server.close()


class McpLauncherTests(unittest.TestCase):
    def test_sdk_range_matches_optional_requirements(self):
        for installed, supported in [('1.25.0', False), ('1.26.0', True), ('2.3.0', False)]:
            with patch('vrm_overlay.mcp_server.version', return_value=installed):
                self.assertEqual(supported_sdk(), supported)

    def test_help_is_available_without_importing_the_optional_sdk(self):
        result = subprocess.run([sys.executable, '-m', 'vrm_overlay.mcp_server', '--help'],
                                cwd=ROOT, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--companion-socket', result.stdout)
