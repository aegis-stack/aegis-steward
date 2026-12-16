"""The apps that registered to sign people in over MCP (``oauth``): a
client registers itself once, before its first sign-in, and is known by
the id it was given from then on."""

from datetime import datetime

from sqlalchemy import Column, DateTime, String, Text
from sqlmodel import Field, SQLModel

from app.core.time import utcnow


class McpClient(SQLModel, table=True):
    """One registered client: its id, and what it said of itself (its
    name, where its sign-ins come back to), as it registered."""

    __tablename__ = "mcp_client"

    client_id: str = Field(sa_column=Column(String(64), primary_key=True))
    # The registration as the SDK models it (``OAuthClientInformationFull``).
    info: str = Field(sa_column=Column(Text, nullable=False))
    created_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime, nullable=False)
    )
