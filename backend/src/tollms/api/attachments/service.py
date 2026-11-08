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

__all__ = [
    "attachments_for_messages",
    "delete_attachment",
    "get_attachment",
    "get_many",
    "link_to_message",
    "persist_inline_images",
    "read_content",
    "upload_attachment",
]
