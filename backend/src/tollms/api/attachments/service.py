"""Attachment CRUD + ownership. Rows gate every byte served or forwarded."""

from tollms.services.attachments import (
    attachments_for_messages,
    delete_attachment,
    get_attachment,
    get_many,
    link_to_message,
    persist_inline_images,
    read_content,
    upload_attachment,
)
from tollms.services.gateway.attachments import max_bytes as max_bytes
from tollms.services.gateway.attachments import storage_root as storage_root

__all__ = [
    "attachments_for_messages",
    "delete_attachment",
    "get_attachment",
    "get_many",
    "link_to_message",
    "persist_inline_images",
    "read_content",
    "upload_attachment",
    "max_bytes",
    "storage_root",
]
