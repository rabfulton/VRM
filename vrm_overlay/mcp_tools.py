"""Async convenience operations; all playback and motion ownership stays in Qt.

No GUI or optional SDK imports: this layer can be exercised without either.
Only individual socket round trips take the client lock, never a job lifetime.
"""
from __future__ import annotations

import asyncio
from contextlib import nullcontext
import time

from .companion import validate_call

TERMINAL = {'completed', 'cancelled', 'failed'}
WAIT_DEFAULTS = {'avatar_say', 'avatar_walk', 'avatar_set_visibility', 'avatar_set_runtime', 'avatar_wait'}


def cancellation_shield():
    # MCP uses AnyIO cancellation scopes. Ordinary asyncio callers/tests need no
    # optional SDK installation, and can use the standard-library fallback.
    try:
        from anyio import CancelScope
    except ImportError:
        return nullcontext()
    return CancelScope(shield=True)


class AgentTools:
    def __init__(self, client, *, interval=.2):
        self.client, self.interval = client, interval

    async def rpc(self, name, arguments):
        return await asyncio.to_thread(self.client.call, name, arguments)

    async def _accept(self, name, arguments):
        # A cancelled request may already have submitted its job. Finish reading
        # the short acknowledgement before cancelling exactly that job, including
        # the race where cancellation arrives before the caller learns its ID.
        task = asyncio.create_task(self.rpc(name, arguments))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            with cancellation_shield():
                try:
                    result = await task
                    if result.get('id') and result.get('state') not in TERMINAL:
                        await self.cancel(result)
                except (ValueError, ConnectionError):
                    pass
            raise

    async def cancel(self, job):
        motion = job.get('kind') == 'motion'
        await self.rpc('avatar_motion_cancel' if motion else 'avatar_cancel',
                       {'motion_id' if motion else 'presentation_id': job['id']})

    async def call(self, name, arguments, *, progress=None):
        validate_call(name, arguments)
        if name.startswith('_'):
            raise ValueError('Unknown avatar tool.')
        arguments = dict(arguments)
        wait = arguments.pop('wait', name in WAIT_DEFAULTS)
        timeout = arguments.pop('timeout_seconds', 30)
        target = arguments.get('visible') if name == 'avatar_set_visibility' else arguments.get('enabled')
        request_name = 'avatar_present' if name == 'avatar_say' else name
        job_call = name in ('avatar_say', 'avatar_present', 'avatar_perform', 'avatar_walk')
        result = await (self._accept(request_name, arguments) if job_call or name == 'avatar_wait' else self.rpc(request_name, arguments))
        if not wait:
            return self.describe(result)
        if name not in WAIT_DEFAULTS and not job_call:
            return result
        generation = result.get('generation')
        deadline = time.monotonic() + timeout
        previous, count = None, 0
        try:
            while True:
                if 'id' in result:
                    done = result['state'] in TERMINAL
                else:
                    requested_key = 'requested_visible' if name == 'avatar_set_visibility' else 'requested_enabled'
                    phase = 'visible' if target else 'hidden'
                    if name == 'avatar_set_runtime':
                        phase = 'running' if target else 'suspended'
                    if result.get('generation') != generation or result.get(requested_key) != target:
                        return dict(result, state='cancelled', done=True, reason='control_changed',
                                    message='A newer visibility or power request superseded this one. Do not retry automatically.')
                    done = result['phase'] in (phase, 'failed')
                    result = dict(result, state='completed' if result['phase']==phase else 'failed' if result['phase']=='failed' else 'running')
                marker = (result.get('state'), result.get('phase'))
                if progress and marker != previous:
                    count += 1
                    await progress(count, result.get('phase') or result['state'])
                    previous = marker
                if done:
                    return self.describe(dict(result, done=True, wait_timed_out=False))
                if time.monotonic() >= deadline:
                    next_action = (dict(tool='avatar_wait', arguments=dict(id=result['id'])) if 'id' in result else
                                   dict(tool=name, arguments=dict(arguments)))
                    return self.describe(dict(result, done=False, wait_timed_out=True, next_action=next_action))
                await asyncio.sleep(min(self.interval, max(0, deadline-time.monotonic())))
                if 'id' in result:
                    result = await self.rpc('avatar_wait', dict(id=result['id']))
                else:
                    result = await self.rpc('avatar_visibility' if name == 'avatar_set_visibility' else 'avatar_runtime_status', {})
        except asyncio.CancelledError:
            if 'id' in result and result.get('state') not in TERMINAL:
                with cancellation_shield():
                    try:
                        await self.cancel(result)
                    except (ValueError, ConnectionError):
                        pass
            # Companion-wide visibility/power requests persist after cancellation.
            raise

    @staticmethod
    def describe(result):
        if 'state' not in result:
            return result
        result = dict(result)
        state = result['state']
        result.setdefault('done', state in TERMINAL)
        if state == 'completed':
            result['message'] = ('Arrived and settled into idle.' if result.get('kind')=='motion' else
                                 'Presentation finished; any speech audio has drained.' if result.get('kind')=='presentation' else
                                 'Request completed.')
        elif state == 'cancelled':
            result['message'] = 'Cancelled: ' + (result.get('reason') or 'interrupted') + '. Respect the interruption; do not retry automatically.'
        elif state == 'failed':
            result['message'] = result.get('error') or 'The request failed. Check avatar_ready or Studio for details.'
        elif result.get('wait_timed_out'):
            result['message'] = 'Still running. Use the returned next_action to wait; do not submit the action again.'
        elif 'id' in result:
            result['message'] = 'Accepted and running or queued. Use avatar_wait with this ID when completion matters.'
        return result
