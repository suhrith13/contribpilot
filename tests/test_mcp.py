import asyncio

from mcp import Client

from app import search
from app.mcp_client import ToolError, call_tool
from app.mcp_server import public_server


def test_public_server_only_exposes_read_tools():
    async def names():
        async with Client(public_server) as client:
            return {tool.name for tool in (await client.list_tools()).tools}

    exposed = asyncio.run(names())
    assert "search_code" in exposed
    assert not exposed & {"push_changes", "open_pull_request", "post_reply", "run_tests"}


def test_agents_call_search_through_mcp():
    search.index_repo("demo/repo", {"m.py": "def make_slug(title):\n    return title.lower().replace(' ', '-')\n"})
    results = call_tool("search_code", repo="demo/repo", query="make slug from title")
    assert results[0]["symbol"] == "make_slug"


def test_tool_errors_carry_the_real_message():
    try:
        call_tool("list_contributions")
        call_tool("get_review_comments", contribution_id=999)
    except ToolError as error:
        assert "not found" in str(error) or "sign in" in str(error).lower()
    else:
        raise AssertionError("expected a ToolError")
