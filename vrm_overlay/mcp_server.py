"""Optional MCP stdio adapter for a running domovushka companion."""
from __future__ import annotations

import argparse
import asyncio
from importlib.metadata import PackageNotFoundError, version
import json
import sys
from contextlib import suppress

from .companion import AvatarError, CompanionClient, SIMPLE_TOOLS, TOOLS
from .mcp_tools import AgentTools

INSTRUCTIONS = """Drive the avatar with these simple tools:
1. Say something: avatar_say {"text":"Hello!"}. It waits for speech to finish.
2. Walk: avatar_walk {"direction":"left"} or {"x":900}. It waits for arrival.
3. Show: avatar_set_visibility {"visible":true}. Hide uses {"visible":false}.
4. Wake: avatar_set_runtime {"enabled":true}. Sleep uses {"enabled":false}. Wake preserves visibility.
Use avatar_ready if something is unavailable; follow its recovery steps.
Read avatar_prompt once to learn the user's configured personality/system prompt.
Plain speech needs no catalogue lookup. For an expression, get its ID from avatar_actions.
Use wait=false to overlap speech and walking; use avatar_wait with the returned ID
when completion matters. A timeout is still-running work, never a reason to submit it again.
Use avatar_stop to stop your session's speech/walking. Respect cancelled work and
user interruptions; do not automatically retry. Estimates never prove completion.
Gestures need exclusive body ownership. Advanced queued APIs remain callable;
--advanced-tools advertises them. The companion supplies presentation, not filesystem,
email, command execution or desktop perception. Use your own tools for those tasks.
Keep speech concise and plain. Never narrate secrets or raw tool output."""

RESOURCES = {
    'avatar://ready': ('Avatar readiness', 'avatar_ready'),
    'avatar://actions': ('Permitted avatar actions', 'avatar_actions'),
    'avatar://prompt': ('Configured avatar system prompt', 'avatar_prompt'),
    'avatar://session': ('This agent session’s presentations and motions', '_avatar_session'),
}


def supported_sdk():
    """The optional stdio adapter uses the SDK 1.x low-level server API."""
    try:
        major, minor, *_ = version('mcp').split('.')
        return major == '1' and int(minor) >= 26
    except (PackageNotFoundError, ValueError):
        return False


async def serve(path, *, advanced_tools=False):
    from mcp import types
    from mcp.server import Server
    from mcp.server.stdio import stdio_server
    from mcp.server.lowlevel.helper_types import ReadResourceContents
    from pydantic import AnyUrl

    client = CompanionClient(path)
    agent = AgentTools(client)
    server = Server('domovushka', version='0.1.0', instructions=INSTRUCTIONS)
    subscriptions = {}

    async def resource_value(uri):
        if uri not in RESOURCES:
            raise ValueError('Unknown avatar resource.')
        return await agent.rpc(RESOURCES[uri][1], {})

    @server.list_tools()
    async def list_tools():
        return [types.Tool(**tool) for tool in TOOLS if advanced_tools or tool['name'] in SIMPLE_TOOLS]

    @server.call_tool(validate_input=False)
    async def call_tool(name, arguments):
        try:
            context = server.request_context
            token = context.meta.progressToken if context.meta else None
            async def progress(count, message):
                await context.session.send_progress_notification(token, count, message=message)
            result = await agent.call(name, arguments, progress=progress if token is not None else None)
            if result.get('state') == 'failed':
                return types.CallToolResult(content=[types.TextContent(type='text', text=json.dumps(result))], structuredContent=result, isError=True)
            return result
        except (ValueError, ConnectionError) as error:
            detail = error.result() if isinstance(error, AvatarError) else dict(code=getattr(error,'code','invalid_arguments'), message=str(error), next_action=None)
            return types.CallToolResult(content=[types.TextContent(type='text', text=json.dumps(detail))], structuredContent=detail, isError=True)

    @server.list_resources()
    async def list_resources():
        return [types.Resource(uri=AnyUrl(uri), name=label, mimeType='application/json') for uri,(label,_) in RESOURCES.items()]

    @server.read_resource()
    async def read_resource(uri):
        return [ReadResourceContents(content=json.dumps(await resource_value(str(uri))), mime_type='application/json')]

    @server.subscribe_resource()
    async def subscribe(uri):
        uri = str(uri)
        value = await resource_value(uri)
        subscriptions[uri] = (server.request_context.session, json.dumps(value, sort_keys=True))

    @server.unsubscribe_resource()
    async def unsubscribe(uri):
        subscriptions.pop(str(uri), None)

    @server.list_prompts()
    async def list_prompts():
        return [types.Prompt(name='avatar_character', description='The user-configured avatar personality and MCP system prompt.')]

    @server.get_prompt()
    async def get_prompt(name, arguments):
        if name != 'avatar_character' or arguments:
            raise ValueError('Use avatar_character without arguments.')
        value = await resource_value('avatar://prompt')
        return types.GetPromptResult(description='User-configured avatar persona; respect your host instructions.',
            messages=[types.PromptMessage(role='user', content=types.TextContent(type='text', text=value['system_prompt']))])

    async def notify_subscribers():
        while True:
            await asyncio.sleep(.25)
            for uri, (session, previous) in list(subscriptions.items()):
                try:
                    current = json.dumps(await resource_value(uri), sort_keys=True)
                except (ValueError, ConnectionError) as error:
                    current = json.dumps(dict(error=str(error)))
                # A subscription removed/replaced during the read stays removed.
                if subscriptions.get(uri) != (session, previous):
                    continue
                if current != previous:
                    subscriptions[uri] = (session, current)
                    await session.send_resource_updated(AnyUrl(uri))

    try:
        async with stdio_server() as (read, write):
            notifier = asyncio.create_task(notify_subscribers())
            try:
                await server.run(read, write, server.create_initialization_options())
            finally:
                notifier.cancel()
                with suppress(asyncio.CancelledError):
                    await notifier
    finally:
        client.close()


def main():
    parser = argparse.ArgumentParser(prog='domovushka-mcp', description=__doc__)
    parser.add_argument('--companion-socket', help='Private companion presentation socket; never the renderer socket')
    parser.add_argument('--advanced-tools', action='store_true', help='Also advertise the compatible queued/status/gesture tools (default: nine everyday tools)')
    args = parser.parse_args()
    if not supported_sdk():
        parser.exit(1, 'Install the optional MCP SDK (mcp>=1.26,<2). See docs/mcp.md for setup.\n')
    try:
        import mcp.server
    except ImportError:
        parser.exit(1, 'The optional MCP SDK could not load. Check its dependencies in docs/mcp.md.\n')
    try:
        asyncio.run(serve(args.companion_socket, advanced_tools=args.advanced_tools))
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == '__main__':
    sys.exit(main())
