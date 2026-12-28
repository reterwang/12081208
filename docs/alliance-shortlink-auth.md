# Alliance Shortlink Authentication

The alliance shortlink client supports two explicit transports:

- `cookie` keeps the existing instance-level SSO cookie behavior.
- `zzcli` invokes the local ZZ CLI and relies on its persisted profile; the workbench does not read, persist, or pass the BOT Token itself.

To select the ZZ CLI transport, set `TRADE_ALLIANCE_SHORTLINK_AUTH_MODE=zzcli` in the workbench backend process environment, or pass `auth_mode: "zzcli"` in the shortlink client configuration. This environment setting lets existing deployment adapters select the new transport without passing the legacy cookie into the client. When selected, the client ignores any legacy cookie field and does not fall back to it if the CLI profile or request fails.

The backend must run as the Windows user who completed ZZ CLI authorization. `zzcli.exe` must be on `PATH`, or `TRADE_ALLIANCE_ZZCLI_PATH` must identify it. The CLI reads its own persisted profile from its normal user configuration. Before the first shortlink API call, the client performs a local `--dry-run` and requires both that ZZ CLI reports the persisted `profile` source for the exact link path and that the injected `sso_code` is a `BOT_` token. The dry-run output, including its cookie header, is captured in memory and is never logged. If authentication is missing or another cookie source wins, the request fails closed before reaching the business API.

`middle_platform/alliance_shortlink_zzcli.json` contains only the `collection/list`, `collection/save`, and `collection/link` command definitions for the allowlisted alliance host. No token or user-specific value belongs in this file. The client adds the alliance host to `NO_PROXY` for the CLI child process to preserve the existing direct-connection behavior.

The cookie transport remains the default for backward compatibility when a legacy cookie is supplied and neither `auth_mode` nor `TRADE_ALLIANCE_SHORTLINK_AUTH_MODE` selects ZZ CLI. Enabling ZZ CLI in a deployment is a separate configuration change; this code change alone does not alter a running workbench.
