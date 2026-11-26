"""Workspace cell: branch/version races — concurrent branch switches.

Complements the covered same-parent regeneration races
(``test_concurrent_branch_regeneration``) and serial ``select_message``
semantics (``test_conversation_tree_versions``): two racing ``select_message``
calls serialize on the conversation row — the final leaf is always one of
the two selected tips and the returned path is consistent (leaf == path tip,
single conversation, newest-descends ordering intact). No torn leaf.
"""

from __future__ import annotations

import threading

from sqlalchemy.orm import sessionmaker

from tollms.api.conversations.schemas import ConversationCreate
from tollms.api.conversations.service import (
    add_message,
    conversation_path,
    create_conversation,
    select_message,
)
from tollms.models.message import Role


def test_concurrent_branch_switches_never_tear_the_leaf(db) -> None:
    conv = create_conversation(db, ConversationCreate(title="race"), None)
    root = add_message(db, conv.id, Role.USER, "root", user_id=None)
    tip_a = add_message(db, conv.id, Role.ASSISTANT, "branch A",
                        user_id=None, parent_message_id=root.id)
    tip_b = add_message(db, conv.id, Role.ASSISTANT, "branch B",
                        user_id=None, parent_message_id=root.id,
                        use_active_leaf=False)
    assert tip_a.id != tip_b.id

    maker = sessionmaker(bind=db.get_bind())
    outcomes: list = []
    lock = threading.Lock()

    def _switch(target):
        session = maker()
        try:
            path = select_message(session, conv.id, target, None)
            with lock:
                outcomes.append(path)
        finally:
            session.close()

    threads = [threading.Thread(target=_switch, args=(tip_a.id,)),
               threading.Thread(target=_switch, args=(tip_b.id,))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(outcomes) == 2

    db.expire_all()
    final = conversation_path(db, conv.id, None)
    # Final leaf is one of the two raced tips — never a torn mix.
    assert final["active_leaf_id"] in (tip_a.id, tip_b.id)
    # Every observed path (both racers + final read) is internally
    # consistent: tip == leaf, single conversation, root-first order.
    for path in (*outcomes, final):
        node_ids = [n.id for n in path["path"]]
        assert path["active_leaf_id"] == node_ids[-1]
        assert node_ids[0] == root.id
        assert path["active_leaf_id"] in (tip_a.id, tip_b.id)
