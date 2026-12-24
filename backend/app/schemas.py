from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class FolderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class FolderUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=100)


class FolderReorder(BaseModel):
    folder_ids: list[str]


class DocumentUpdate(BaseModel):
    title: str | None = None
    notes: str | None = None
    folder_id: str | None = None
    authors: str | None = None
    doi: str | None = None


class BatchRequest(BaseModel):
    action: str
    document_ids: list[str]
    folder_id: str | None = None


class ReparseRequest(BaseModel):
    confirm_discard_edits: bool = False


class SentenceUpdate(BaseModel):
    text: str
    base_revision: int | None = None


class SentenceRetranslateRequest(BaseModel):
    replace_manual: bool = False


class PageRetranslateRequest(BaseModel):
    include_manual: bool = False


class HistoryRestoreRequest(BaseModel):
    history_id: str


class MergeRequest(BaseModel):
    sentence_ids: list[str]


class SplitRequest(BaseModel):
    parts: list[str]


class GroupEditRequest(BaseModel):
    text: str


class ResetAlignmentRequest(BaseModel):
    group_id: str | None = None
    sentence_ids: list[str] | None = None


class ReadingPositionRequest(BaseModel):
    page_number: int
    scroll_ratio: float = 0.0
    client_session_id: str = ""
    duration_delta: int = 0


class TermCreate(BaseModel):
    source_term: str
    target_term: str
    scope: str = "global"
    document_id: str | None = None
    confirmed: bool = True


class TermUpdate(BaseModel):
    source_term: str | None = None
    target_term: str | None = None
    confirmed: bool | None = None


class SettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: dict[str, Any] | None = None
    translation: dict[str, Any] | None = None
    reading: dict[str, Any] | None = None


class ModelInstallRequest(BaseModel):
    model_key: str | None = None


class ModelSwitchRequest(BaseModel):
    model_key: str


class BackupFilenameRequest(BaseModel):
    filename: str


class MigrationRequest(BaseModel):
    target_dir: str
    include_models: bool = True
    trash_old: bool = False
