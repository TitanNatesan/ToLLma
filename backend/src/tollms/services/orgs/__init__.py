"""Organization domain engines (services layer).

Leaf modules, one responsibility each — services never import ``tollms.api``:

* ``guards`` — permission catalog, effective-permission computation, and the
  404-oracle membership/permission gates everything else builds on.
* ``membership`` — canonical ACTIVE-membership reads plus member API-key
  revocation on remove/suspend/leave.
* ``lookup`` — org view data (membership flags + effective permissions).
* ``teams`` — org-scoped live team lookup.
* ``audit`` — audit-log and notification row writers.
"""
