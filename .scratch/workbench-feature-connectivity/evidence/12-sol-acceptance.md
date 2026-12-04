# Ticket 12 local takeover acceptance

Date: 2026-12-05 Asia/Shanghai

## Ownership and baseline

- Original Worker delivery: `e45aa33f3a51f803138c4722aaee7b6c61ef9506` (Task `task_fb3e1b0822ba`, Dispatch `ctx_8bd690023f82`).
- Local repair branch: `codex/connectivity-local-12`, worktree `C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-12`.
- Repair is limited to the ticket 12 manual group notice adapter and its connected behavior test. The original Sol has stopped writing; the current Codex Desktop session owns integration.

## Finding and fix

The delivered connected path read the whitelist epoch, then released the store transaction before the SCRM availability check and POST. A route could be revoked to `test` or `off` in that gap while the request still reached the SCRM POST. The fix holds the same store transaction through the preflight and POST handoff, so whitelist revocation waits for a completed authorized handoff and cannot race into a send after the last authorization read.

The new test covers both `test` and `off` revocation concurrently with the POST handoff and verifies the subsequent request is rejected without a second POST. Existing behavior keeps manual notices independent from automatic pause and quiet-window controls.

## Validation

Command, using the existing isolated Python 3.12 environment:

```text
python -m pytest -q -rs tests/test_workbench_connectivity_manual_notice.py::test_route_revocation_and_notice_submission_have_a_single_order
2 passed

python -m pytest -q -rs tests/test_scrm_manual_group_send.py tests/test_workbench_connectivity_manual_notice.py tests/test_workbench_group_send.py
48 passed, 1 skipped
```

The one skipped test requires the local Orca browser. No CI was run, per the user's waiver. No real SCRM endpoint, credential, managed port, group, or receiver was used. Production `MANUAL_NOTICE_RECEIPT_VERIFIER=None` and the unverified 11029 response/permission/route evidence remain formal external blockers; synthetic connected success is not recorded as production readiness.
