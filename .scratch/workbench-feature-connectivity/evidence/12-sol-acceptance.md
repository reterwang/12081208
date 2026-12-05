# Ticket 12 local takeover acceptance

Date: 2026-12-05 Asia/Shanghai

## Ownership and baseline

- Original Worker delivery: `e45aa33f3a51f803138c4722aaee7b6c61ef9506` (Task `task_fb3e1b0822ba`, Dispatch `ctx_8bd690023f82`).
- Local repair branch: `codex/connectivity-local-12`, worktree `C:/Users/admin/orca/workspaces/自动化群运营系统/connectivity-local-12`.
- Repair is limited to the ticket 12 manual group notice adapter and its connected behavior test. The original Sol has stopped writing; the current Codex Desktop session owns integration.

## Finding and fix

The delivered connected path read the whitelist epoch, then released the store transaction before the SCRM availability check and POST. A route could be revoked to `test` or `off` in that gap while the request still reached the SCRM POST. The final fix holds the whitelist's business-store transaction through the preflight and POST handoff. The already committed management-store reservation survives an interrupted handoff; final writeback occurs after the business transaction exits.

The first local repair used the management-store transaction. Independent review found it did not protect direct whitelist saves, and its initial management-to-business nesting could deadlock with normal inbound processing. The final repair orders the initial reservation business-to-management, then holds only the business store during the handoff. A public API concurrent-ingest probe reproduced both requests failing with `database is locked` in 32.8242 seconds on `881010f`, while the final product returned inbound HTTP 202 and notice HTTP 200 with one synthetic channel call in 0.0634 seconds. Independent evidence remains under the coordinator's ignored `runtime/12-review-local/` directory. The final reviewed product SHA-256 is `194059DDA34CE1C41F8D3654CC6FA87DAAB77862EA50837C09B6F531C3F5C841`.

The new test covers both `test` and `off` revocation concurrently with the POST handoff and verifies the subsequent request is rejected without a second POST. Existing behavior keeps manual notices independent from automatic pause and quiet-window controls.

## Validation

Command, using the existing isolated Python 3.12 environment:

```text
python -m pytest -q -rs tests/test_workbench_connectivity_manual_notice.py::test_route_revocation_and_notice_submission_have_a_single_order
2 passed

python -m pytest -q -rs tests/test_scrm_manual_group_send.py tests/test_workbench_connectivity_manual_notice.py tests/test_workbench_group_send.py
48 passed, 1 skipped

python -m pytest -q -rs tests/test_scrm_manual_group_send.py tests/test_workbench_connectivity_manual_notice.py tests/test_workbench_group_send.py tests/test_workbench_wecom_group_whitelist.py tests/test_workbench_connectivity_pause_resume.py tests/test_workbench_connectivity_reply_text.py tests/test_wecom_workbench_ingress.py
108 passed, 1 skipped

SCRM_ORCA_BROWSER_TEST=1 ORCA_BROWSER_WORKTREE=<coordinator worktree selector> python -m pytest -q -rs tests/test_workbench_connectivity_manual_notice.py::test_orca_connected_notice_normal_entry_and_durable_receipt
1 passed
```

The ordinary suite's one browser skip was subsequently executed successfully in the actual Orca browser. Initial browser attempts failed at tab lookup because the synthetic SCRM fixture cleared a test selector stored under `SCRM_`; using `ORCA_BROWSER_WORKTREE` preserves the selector while keeping business environment isolation. The passing browser run uses the current candidate's isolated servers, normal connected UI, one captured 11029 submit, readback, refresh/double-click protection, and an unknown-outcome action; all its tabs and servers were closed by the fixture.

The original reproduction probe expects revocation to finish while holding the synthetic POST gate, so on the fixed version its own 10-second gate assertion fails instead of reproducing an unauthorized send. The permanent test uses two concurrent operations and verifies their ordering without that circular wait.

After serial integration at `daecad524e3297d70100292d06dfd86941fd55cd`, the coordinator independently checked the reviewed product hash and ran the concurrent revoke test, empty-ledger connected submission, actual Orca notice UI and independent SCRM recovery browser: `5 passed`, no skips/failures/cancellations. The SCRM/config/admin surfaces are byte-identical to the original reviewed e45 delivery.

No CI was run, per the user's waiver. No real SCRM endpoint, credential, managed port, group, or receiver was used in functional acceptance. A separate read-only browser diagnostic loaded the managed workbench UI without logging in or changing state. Production `MANUAL_NOTICE_RECEIPT_VERIFIER=None` and the unverified 11029 response/permission/route evidence remain formal external blockers; synthetic connected success is not recorded as production readiness. A slow SCRM request holds the business SQLite write transaction until handoff returns, so concurrent operations can reach the existing 30-second busy timeout; such errors do not report successful revocation or authorize a retry.
