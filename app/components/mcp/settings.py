"""MCP settings, kept out of config.py's size budget.

``Settings`` inherits these, so they load from ``.env`` like every other
setting.
"""

from pydantic_settings import BaseSettings


class McpSettings(BaseSettings):
    # The tools an MCP client may call (``<app> mcp``), by registered name; a
    # write is never served (``app.core.tools.mcp_servable``). Every stack
    # gets Overseer's reads (health, errors, logs, requests); ``run_code``
    # runs a script on the read tools where AI's code mode is. In ``.env``:
    # a JSON list.
    MCP_TOOLS: list[str] = [
        "health",
        "errors",
        "logs",
        "requests",
        "ontology",
        "aggregate",
        "stack_menu",
        "ledger",
        "accounts",
        "quote",
        "categories",
        "bills",
        "bill_candidates",
        "tags",
        "run_code",
    ]
    # Who stdio's calls (and, without auth, a token's) act for; None reads
    # every row (a single-tenant install). With auth, proposals need it.
    MCP_OWNER_USER_ID: int | None = None
