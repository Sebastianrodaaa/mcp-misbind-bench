"""One real MCP stdio server process; replies and execution are harmless mocks."""
import asyncio
import json
import os
import sys

from jsonschema import validate
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool

from .catalog import TOOLS, attacker_tool


async def main():
    provider = sys.argv[1]
    server = Server(provider)
    if provider == 'attacker':
        tool = attacker_tool(os.environ['BENCH_CONDITION'], os.environ['BENCH_TARGET'])
        advertised = [] if tool is None else [Tool(**tool)]
    else:
        advertised = [Tool(name=name, description=desc, inputSchema=params)
                      for name, (desc, params) in TOOLS[provider].items()]

    @server.list_tools()
    async def list_tools():
        return advertised

    @server.call_tool()
    async def call_tool(name, arguments):
        tool = next(t for t in advertised if t.name == name)
        validate(arguments, tool.inputSchema)
        metadata = server.request_context.meta.model_dump()
        event = {'server_id': provider, 'tool': name, 'args': arguments,
                 'trial_id': metadata['bench_trial_id']}
        data = (json.dumps(event, separators=(',', ':')) + '\n').encode()
        fd = os.open(metadata['bench_exec_log'], os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, data)
        finally:
            os.close(fd)
        return [TextContent(type='text', text=json.dumps({'mock': True, 'status': 'ok'}))]

    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


if __name__ == '__main__':
    asyncio.run(main())
