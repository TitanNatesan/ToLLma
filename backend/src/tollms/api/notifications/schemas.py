"""Notification request/response models."""

import uuid
from datetime import datetime

from pydantic import BaseModel


class NotificationRead(BaseModel):
    id: uuid.UUID
    org_id: uuid.UUID | None
    kind: str
    title: str
    body: str | None
    ref: dict
    read_at: datetime | None
    created_at: datetime
