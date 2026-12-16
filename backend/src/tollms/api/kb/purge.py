"""Purge seams facade (api.kb.purge) over services.kb.storage.

Kept as a thin re-export module for existing callers/tests. Startup installs
real Qdrant + attachment object-store backends via register_default_backends.
"""
from __future__ import annotations

from tollms.services.kb import storage as _storage

QdrantPurger = _storage.QdrantPurger
CollectionDropper = _storage.CollectionDropper
ObjectPutter = _storage.ObjectPutter
ObjectDeleter = _storage.ObjectDeleter
ObjectReader = _storage.ObjectReader
_default_qdrant_purger = _storage._default_qdrant_purger
_default_collection_dropper = _storage._default_collection_dropper
_store_root = _storage._store_root
_default_path = _storage._default_path
_default_put = _storage._default_put
_default_delete = _storage._default_delete
_default_read = _storage._default_read
_real_qdrant_purger = _storage._real_qdrant_purger
_real_collection_dropper = _storage._real_collection_dropper
_attachment_put = _storage._attachment_put
_attachment_delete = _storage._attachment_delete
_attachment_read = _storage._attachment_read
register_qdrant_purger = _storage.register_qdrant_purger
register_collection_dropper = _storage.register_collection_dropper
register_object_store = _storage.register_object_store
reset_seams = _storage.reset_seams
purge_points = _storage.purge_points
drop_collection = _storage.drop_collection
store_object = _storage.store_object
delete_object = _storage.delete_object
read_object = _storage.read_object
register_default_backends = _storage.register_default_backends
