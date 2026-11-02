"""Agent-friendly waits retain actual completion, concurrency and cancellation."""
import asyncio
import time
import unittest

from vrm_overlay.companion import SIMPLE_TOOLS, validate_call
from vrm_overlay.mcp_tools import AgentTools


class FakeClient:
    def __init__(self):
        self.job = dict(id='one', kind='presentation', state='queued', error='', reason='')
        self.calls = []
        self.accept_delay = 0

    def call(self, name, arguments):
        self.calls.append((name, arguments))
        if name in ('avatar_present','avatar_walk'):
            time.sleep(self.accept_delay)
            if name == 'avatar_walk':
                self.job.update(id='walk_one', kind='motion')
            return dict(self.job)
        if name in ('avatar_cancel','avatar_motion_cancel'):
            self.job.update(state='cancelled', reason='agent_cancel')
        if name == 'avatar_ready':
            return dict(ready=True)
        return dict(self.job)


class AgentToolSchemaTests(unittest.TestCase):
    def test_simple_vocabulary_and_strict_booleans(self):
        self.assertEqual(len(SIMPLE_TOOLS), 9)
        for name, args in (('avatar_say',dict(text='Hi',wait=False)),
                           ('avatar_walk',dict(x=-30,wait=True,timeout_seconds=.1)),
                           ('avatar_prompt',dict(format='builtin')),
                           ('avatar_set_visibility',dict(visible=False)),
                           ('avatar_set_runtime',dict(enabled=True))):
            validate_call(name,args)
        for name,args in (('avatar_set_runtime',dict(enabled=1)),
                          ('avatar_say',dict(text='Hi',wait='true')),
                          ('avatar_say',dict(text='  ')),
                          ('avatar_wait',dict(id='one',timeout_seconds=True)),
                          ('avatar_perform',dict(wait=True)),
                          ('avatar_prompt',dict(format='secret'))):
            with self.subTest(name=name,args=args),self.assertRaises(ValueError):
                validate_call(name,args)


class AgentWaitTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = FakeClient()
        self.agent = AgentTools(self.client, interval=.01)

    async def test_default_say_waits_for_actual_drain_and_allows_concurrent_calls(self):
        task = asyncio.create_task(self.agent.call('avatar_say', dict(text='Hello.')))
        await asyncio.sleep(.04)
        self.assertFalse(task.done())
        # Another request completes while speech remains active.
        ready = await asyncio.wait_for(self.agent.call('avatar_ready', {}), .5)
        self.assertTrue(ready['ready'])
        self.client.job['state'] = 'completed'
        result = await asyncio.wait_for(task, .5)
        self.assertTrue(result['done'])
        self.assertEqual(result['state'],'completed')
        self.assertEqual(sum(n=='avatar_present' for n,_ in self.client.calls),1)

    async def test_timeout_then_wait_does_not_submit_speech_twice(self):
        result = await self.agent.call('avatar_say', dict(text='Hello.',timeout_seconds=.05))
        self.assertFalse(result['done'])
        self.assertTrue(result['wait_timed_out'])
        self.assertEqual(result['next_action'],dict(tool='avatar_wait',arguments=dict(id='one')))
        self.client.job['state']='completed'
        result = await self.agent.call('avatar_wait', dict(id='one'))
        self.assertTrue(result['done'])
        self.assertEqual(sum(n=='avatar_present' for n,_ in self.client.calls),1)

    async def test_wait_false_returns_id_and_cancellation_is_terminal(self):
        result = await self.agent.call('avatar_walk', dict(direction='left',wait=False))
        self.assertFalse(result['done'])
        self.client.job.update(state='cancelled',reason='user_drag')
        result = await self.agent.call('avatar_wait', dict(id=result['id']))
        self.assertTrue(result['done'])
        self.assertEqual(result['reason'],'user_drag')
        self.assertIn('do not retry',result['message'])

    async def test_progress_is_optional_and_strictly_increases(self):
        progress=[]
        async def update(count,message):
            progress.append((count,message))
            if len(progress)==1:
                self.client.job['state']='completed'
        result=await self.agent.call('avatar_say',dict(text='Hi.'),progress=update)
        self.assertEqual(result['state'],'completed')
        self.assertEqual(progress,[(1,'queued'),(2,'completed')])

    async def test_request_cancellation_stops_only_its_accepted_job(self):
        task=asyncio.create_task(self.agent.call('avatar_say',dict(text='Hi.')))
        await asyncio.sleep(.03)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):await task
        self.assertIn(('avatar_cancel',dict(presentation_id='one')),self.client.calls)
        self.assertFalse(any(n=='avatar_stop' for n,_ in self.client.calls))

    async def test_cancellation_before_acceptance_still_cancels_the_job(self):
        self.client.accept_delay=.08
        task=asyncio.create_task(self.agent.call('avatar_say',dict(text='Hi.')))
        await asyncio.sleep(.02)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):await task
        self.assertEqual(self.client.job['state'],'cancelled')

    async def test_cancelling_wait_before_first_status_reply_stops_the_existing_job(self):
        original=self.client.call
        def delayed(name,arguments):
            if name=='avatar_wait':time.sleep(.08)
            return original(name,arguments)
        self.client.call=delayed
        task=asyncio.create_task(self.agent.call('avatar_wait',dict(id='one')))
        await asyncio.sleep(.02)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):await task
        self.assertEqual(self.client.job['state'],'cancelled')

    async def test_newer_visibility_request_cancels_wait_without_undoing_user_action(self):
        class Controls:
            def call(self,name,args):
                return (dict(phase='exiting',requested_visible=False,generation=1) if name=='avatar_set_visibility' else
                        dict(phase='entering',requested_visible=True,generation=2))
        result=await AgentTools(Controls(),interval=.01).call('avatar_set_visibility',dict(visible=False))
        self.assertEqual(result['state'],'cancelled')
        self.assertEqual(result['reason'],'control_changed')
