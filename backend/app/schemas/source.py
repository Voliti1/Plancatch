"""Source material API schemas."""

import hashlib
import uuid
from datetime import datetime
from typing import Literal

from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    model_validator,
)


class SourceCreate(BaseModel):
    """URL or text material submitted for later extraction."""

    source_type: Literal["url", "text"]
    title: str | None = Field(default=None, min_length=1, max_length=255)
    original_url: AnyHttpUrl | None = None
    original_text: str | None = Field(default=None, min_length=1, max_length=100_000)

    @model_validator(mode="after")
    def validate_source_content(self) -> "SourceCreate":
        """Require content that matches the selected source type."""
        if self.source_type == "url" and self.original_url is None:
            raise ValueError("original_url is required for URL sources")
        if self.source_type == "text" and not self.original_text:
            raise ValueError("original_text is required for text sources")
        return self


class SourceUpdate(BaseModel):
    """Editable fields for URL and text source material."""

    title: str | None = Field(default=None, min_length=1, max_length=255)
    original_url: AnyHttpUrl | None = None
    original_text: str | None = Field(default=None, min_length=1, max_length=100_000)


class FileMetadata(BaseModel):
    document_title: str | None = None
    company_name: str | None = None
    deadlines: list[datetime] = Field(default_factory=list)


class SourceResponse(BaseModel):
    """Source material returned to its owner."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    source_type: str
    title: str | None
    original_filename: str | None = None
    file_metadata: FileMetadata | None = None
    original_url: str | None
    storage_key: str | None
    original_text: str | None
    extracted_text: str | None
    processing_status: str
    error_message: str | None
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def refresh_file_company_name(self) -> "SourceResponse":
        """Recompute missing or invalid company_name on read without mutating DB rows."""
        if self.source_type not in {"pdf", "image"} or not self.extracted_text or self.file_metadata is None:
            return self
        from app.services.file_source_metadata import (
            file_summary,
            is_valid_company_value,
        )

        current = self.file_metadata.company_name
        if not current or not is_valid_company_value(current):
            _, refreshed = file_summary(self.extracted_text, self.file_metadata.document_title or self.title)
            self.file_metadata = self.file_metadata.model_copy(update={"company_name": refreshed})
        return self

    @computed_field
    @property
    def image_sha256(self) -> str | None:
        if self.source_type != "image":
            return None
        from app.services.source_images import file_hash
        return file_hash(self.storage_key, "image")

    @computed_field
    @property
    def pdf_sha256(self) -> str | None:
        if self.source_type != "pdf":
            return None
        from app.services.source_images import file_hash
        return file_hash(self.storage_key, "pdf")

    @computed_field
    @property
    def extracted_text_hash(self) -> str | None:
        return hashlib.sha256(self.extracted_text.encode("utf-8")).hexdigest() if self.extracted_text is not None else None
