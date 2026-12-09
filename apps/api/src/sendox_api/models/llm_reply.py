"""A model reply, kept under the hash of exactly what was asked.

Global rather than tenant-scoped, and deliberately small. The key is a
SHA-256 of the model and the whole prompt, so the only way to read a row is
to already hold every byte that produced it: a workspace cannot ask for
another workspace's reply without having its prompt. The prompt itself is
not stored here — `prompt_logs` is the audit trail, and this is not one.
"""

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from sendox_api.models.base import Base


class LlmReply(Base):
    __tablename__ = "llm_replies"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    model: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    reply: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # What the reply cost the first time, so a replay can say what it saved.
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
