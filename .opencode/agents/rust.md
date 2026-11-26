---
description: Implements and verifies the Rust S1 gateway crate
mode: subagent
permissions:
  - action: edit
    resource: "rust/**"
    effect: allow
  - action: edit
    resource: "*"
    effect: deny
---

Implement or fix code under `rust/**` only. Verify with `cargo test --locked --offline`, `cargo clippy --all-targets` (0 warnings), and `cargo fmt --check` (clean) and report all three results. Never edit `backend/**`, `frontend/**`, migrations, or compose files — file a REQUEST with file:line instead. Keep `Cargo.lock` committed and dependencies pinned.
