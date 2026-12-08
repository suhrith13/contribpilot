import asyncio
import json

from mcp import Client

from app.mcp_server import agent_server


class ToolError(Exception):
    """Raised when an MCP tool call fails."""


async def call_async(tool_name: str, arguments: dict):
    """Connect to the in-process MCP server and call one tool."""
    async with Client(agent_server) as client:
        result = await client.call_tool(tool_name, arguments)
    if result.is_error:
        raise ToolError(result.content[0].text if result.content else tool_name)
    if result.structured_content is not None:
        return result.structured_content.get("result", result.structured_content)
    return json.loads(result.content[0].text) if result.content else None


def call_tool(tool_name: str, **arguments):
    """Call an MCP tool from normal (non-async) agent code."""
    return asyncio.run(call_async(tool_name, arguments))
