# 23 SCRM inbox and recovery evidence

- Execution: `asus16` / environment `0f09929b-c61d-46a6-aaac-4068bf64518a`; run `run_9a35a14b3d78`, task `task_6967578bb7ad`, dispatch `ctx_48dfd84a3a07`.
- Delivery ref: `refs/heads/connectivity-23-scrm`. Product commit `cac4e802aaf74b2ed1ea6a7fb3d25a0c4154842c`; tested merged product SHA `b5575fa52f110e137c3ee698a4ad8de2ba268877`. The evidence-only child of that SHA does not change the tested source.
- Clean checkout and official private `origin` confirmed before writing; Windows identity and remote Git read succeeded without exposing private configuration. Fixed baseline `582912bc620f471688fa1adbfbab32ab2487c848` and approved merged integration tip `7b966275e951391075f541aed812a1f01e550a13` are both ancestors. Fetched later integration tip `48adb62675cef72ddcd1b53b0feab48a282ef166` contains only coordinator dispatch, issue and ledger documentation; not merged again per Sol.

## Complete ticket diff

`git diff 7b966275e951391075f541aed812a1f01e550a13..b5575fa52f110e137c3ee698a4ad8de2ba268877`:

- `integrations/scrm106/README.md`
- `integrations/scrm106/scrm_middle_platform.py`
- `integrations/scrm106/trade_inbox_assets/inbox.js`
- `integrations/scrm106/wecom_customer_service_demo.py`
- `tests/test_scrm_trade_inbox.py`
- `tests/test_wecom_workbench_ingress.py`
- `tests/test_workbench_connectivity_scrm_recovery.py`

The delivery adds only this evidence file to that diff. No workbench runner, business backend, UI, auth/media internals, dispatch, formal issue or shared test setup was edited.

## Executed validation

Python: `$env:LOCALAPPDATA/OrcaDevTools/AutomatedGroupOperations/venv/Scripts/python.exe`. Final suite uses a new temporary SCRM base, DB and empty env file, clears inherited SCRM/WeCom/workbench fixture settings, and never starts the default service. The browser test starts its own ephemeral loopback server and closes only its own Orca tab; non-loopback I/O and real business transports are barred by fixture.

- Fixed baseline: `python -m pytest -q tests/test_wecom_workbench_ingress.py tests/test_scrm_trade_inbox.py` — 27 passed.
- Red/green: `python -m pytest -q tests/test_wecom_workbench_ingress.py -k persists_outage` failed for missing `delivery_mode` on an outage-time callback received after recovery, then passed. `python -m pytest -q tests/test_scrm_trade_inbox.py -k revalidates` failed because a stale operator scope still submitted, then passed. `-k separates_partial` exposed unhandled `BadStatusLine`; timeout and malformed protocol status both now yield bounded partial/unknown results and stop subsequent parts.
- Browser development: one run reached partial/unknown recovery but exposed fixture probe mismatch; a later run recovered successfully but used an Orca visible-element wait against a deliberately hidden control. Both test issues fixed; focused pre-merge Orca browser and transport subset passed (3 passed, 16 deselected).
- Final with `SCRM_ORCA_BROWSER_TEST=1`: `python -m pytest -q tests/test_wecom_workbench_ingress.py tests/test_scrm_trade_inbox.py tests/test_workbench_connectivity_scrm_recovery.py` — 30 passed, including the Orca browser test on the merged product SHA.
- `python -m pytest -q tests/test_scrm_local_test_quote.py` — 70 passed; the explicit localhost machine quote access and transport gates are preserved.
- `python -m pytest -q integrations/scrm106/test_trade_inbox_legacy.py integrations/scrm106/test_wecom_customer_service_ui.py integrations/scrm106/test_scrm_message_media.py` — 68 passed.
- `node --check integrations/scrm106/trade_inbox_assets/inbox.js` and `git diff --check 7b966275e951391075f541aed812a1f01e550a13..HEAD` passed. No failures, skips or cancellations in the final suite. An earlier non-browser regression run reported 98 passed, 1 intentional browser skip, followed by 68 passed in the adjacent suite.

## Observed behavior and limits

- Synthetic WeCom callback saves raw originals, sender and channel time, plus scoped durable outbox. Scope checks and stable event identity still use existing contracts. The existing authenticated probe reports workbench offline while bound WeCom reports online; SCRM renders the original text, scoped native quote and local image as a separate path from workbench handoff.
- Orca used the SCRM login UI and actual file-input, composer, and review actions against real SCRM HTTP handlers with synthetic auth/channel boundaries. The browser suppressed Ctrl+Enter during composition; text plus file survived a reload, did not appear after switching the route to an unrelated group, and returned on the original route. During outage the bound-only channel substitute observed 11029 text submission, then 11030 timeout; reload removed only submitted text and kept the uncertain image locked. Operator reconciliation did not submit anything. A separate deliberate image submission reached 11030 with exact bytes and returned submitted. Submission is not delivery.
- Bridge test covered failed probe/no leased attempts, outage duplicate callback, lost acceptance receipt, restart, stable event IDs, preserved route and original timestamps, late-native callback classification, retry dedupe, and acceptance through the workbench's normal persistent ingress and connected `/api/state` readback. With sending and planning enabled in the recovery fixture, message actions are cancelled with `wecom_recovery_no_send`; no automatic channel transport runs. The browser test separately observes offline→online, two durable recovered texts in connected state, and no manual replay. Adjacent legacy regression covers old queued, review and scheduled jobs not resumed in managed inbox mode.
- Normal auth is required for human sends and rechecked against the target before each part; tests reject stale operator scope and prevent image submission after the text part expires the session. IndexedDB is scoped to browser origin, operator, instance and route; it is not a cross-device draft store. Unknown submit state survives reload, and no browser submit is attempted if that state cannot be saved. Connection badges are bounded observations; unobserved short outages are not claimed as detected.
- Opt-in `SCRM_TRADE_INBOX_LOCAL_READ_ONLY` remains separate; it is not recovery evidence. The independent, explicitly authorized localhost machine quote path is not made equivalent to read-only browser behavior. No actual provider, independent recipient, real group, native production media transfer, managed deployment or live rollback was exercised. 25 remains separately authorized and unexecuted.
