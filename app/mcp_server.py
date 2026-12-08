import functools

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from app import tools

READ_TOOLS = [tools.search_code, tools.find_symbol, tools.read_file, tools.list_contributions]
WRITE_TOOLS = [
    tools.index_repository,
    tools.prepare_fork,
    tools.push_changes,
    tools.run_tests,
    tools.get_review_comments,
    tools.open_pull_request,
    tools.post_reply,
    tools.start_update_branch,
    tools.promote_branch,
]


def with_clear_errors(function):
    """Turn any exception into a ToolError so the caller sees the real message."""

    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except Exception as error:
            raise ToolError(f"{type(error).__name__}: {error}") from error

    return wrapper


def build_server(include_write_tools: bool) -> MCPServer:
    """Create the MCP server. Outside clients only get read tools (least privilege)."""
    server = MCPServer("contribpilot")
    for function in READ_TOOLS + (WRITE_TOOLS if include_write_tools else []):
        server.add_tool(with_clear_errors(function))
    return server


agent_server = build_server(include_write_tools=True)
public_server = build_server(include_write_tools=False)

if __name__ == "__main__":
    public_server.run("stdio")
