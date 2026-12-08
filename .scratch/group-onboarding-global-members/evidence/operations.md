# Synthetic Edge acceptance

- Refreshed native directory; searched by original ID and name; selected two groups; saved and refreshed; the unselected group remained off and two saved routes explicitly awaited handoff.
- Searched by stable member ID; one row covered two groups; saved employee and read back true; removed and read back false without a merchant grant.
- Changed the synthetic client proof and reconfirmed the groups: employee remained on the same domain; changed identity evidence and reconfirmed routes: original identity was pending until explicit confirmation.
- Connected workbench rejected a missing CSRF token and a client-forged operator; no writes occurred.
- Simulated directory failure; refreshed both panels; both saved groups remained pending with no active grant; employee writes were unavailable.
- Review round 2: headless Edge read `sample` and `requires_member_approval` via the connected API and showed distinct labels while both selected routes still awaited handoff. Screenshot `05-business-identity-capability.png` uses the browser fixture's capabilities; the actual local-reply assembly is independently exercised by the Python test, including `pending` without an independent backend.
