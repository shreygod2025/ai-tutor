"""Approved media identity."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class MediaAsset(BaseModel):
    model_config = {"populate_by_name": True, "extra": "forbid"}

    id: str = Field(min_length=1)
    asset_id: str = Field(
        alias="assetId", pattern=r"^[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$"
    )
    kind: Literal["image", "audio"]
    title: str = Field(min_length=1)
    mime_type: str = Field(alias="mimeType", min_length=1)
    sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    alt: str | None = None
