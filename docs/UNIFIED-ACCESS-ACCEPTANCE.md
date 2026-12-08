# Unified LibreChat access — deployment acceptance

Target: Ubuntu VM via SSH alias web-ai-ts; project /opt/avtom1cgl.

## Delivered behavior

The existing LibreChat LDAP search policy is the sole admission policy. A read-only Node snapshot inside LibreChat intersects the current permitted, enabled, unexpired LDAP identities with actual Mongo LibreChat accounts by ldapId and email. Host reconciliation automatically provisions both Hermes and OpenClaw after an eligible account's first login. No second manual CSV/JSON admission step remains. A root cron job runs every minute and is persistent across reboot. Allow one polling interval plus directory-query and container-startup time; admission is not instantaneous.

Existing identities, keys, departments and personal storage are preserved. New identities receive neutral common skills scope. Reused email with different Mongo ID is quarantined, not attached to old data. Successful snapshots remove ineligible users from active authorization and stop their containers without deleting personal data.

## Verified execution

- Before: g.gazizov had a LibreChat LDAP account but both agent requests returned HTTP 403 (absent from testers registry).
- Read-only LDAP/Mongo preview: 3 Mongo users, 3 eligible, 0 conflicts.
- Installed unit suite: 15 tests passed, including revocation, identity quarantine, unchanged keys, failed/incomplete snapshots, retries, locking, obsolete CSV guard and restrictive umask publication.
- Node snapshot policy tests passed.
- Existing router image suite: 34 tests passed, one pre-existing Starlette/AnyIO deprecation warning.
- Independent review identified directory traversal permissions under umask 077. Separate fix + regression test completed; narrow independent re-review passed.
- Runtime acceptance: 13/13 checks passed, including unchanged existing identity/key hashes, unique scopes, both agents for the previously denied user, authorized model discovery HTTP 200, unauthenticated HTTP 401, unknown user HTTP 403.
- Real Hermes and OpenClaw requests for g.gazizov each returned HTTP 200 with ACCESS_OK.
- Qwen direct model route baseline returned HTTP 200 with ACCESS_OK; model/provider configuration was not changed.
- Initial readiness checks returned HTTP 503 while containers started. A later OpenClaw test with max_tokens=32 produced reasoning-only output and HTTP 500; correcting the QA request budget to 4096, without changing production model settings, produced the verified HTTP 200 response.
- Live registry contains 3 isolated users with both engines. New user's uploads mount maps to that user's actual LibreChat ID; separate per-engine outboxes remain.
- Root cron is enabled and active. Automatic ticks logged ok=true, changed=false, eligible=3, conflicts=0. No pending reconciliation remains.
- OpenClaw health: healthy for all three users. Router health HTTP 200 with users=3; both new agent health endpoints HTTP 200.
- Registry permissions: access-live directory 0755 (under protected parent); private archive 0600. Router reads an atomic directory-bound file, avoiding stale-inode single-file mounts.

## Operational limits

If LDAP/Mongo is unavailable or a snapshot is malformed, no new grants are made and last-known-good access remains. Revocation is therefore not guaranteed during directory/scheduler outages. Already authorized in-flight responses are not cancelled. LibreChat temporary IP/session violation bans remain its own middleware responsibility; the separate Keyv bans collection is not replicated into this reconciler. Local/non-LDAP accounts are deliberately not admitted; all current deployed accounts are LDAP. Pinned approved image IDs are reused; image upgrades require explicit maintenance. Legacy stand.py up refuses CSV management in unified mode; use agents/access_sync.py instead.

## Installed artifacts

- agents/access_sync.py
- agents/access_snapshot.cjs
- agents/stand.py (managed reconciliation support)
- tests/test_access_sync.py
- tests/test_snapshot.cjs
- agents/deploy/avtom1cgl-access-sync.cron
- agents/deploy/avtom1cgl-access-sync.logrotate
- /etc/cron.d/avtom1cgl-access-sync
- /etc/logrotate.d/avtom1cgl-access-sync
- /var/log/avtom1cgl-access-sync.log
- docs/UNIFIED-ACCESS.md (operation and rollback)

Pre-change backup, verified archive with five files:
/home/eye/backups/access-unification-20261116T114948Z/access-before.tar.gz

No remote Git push and no LibreChat login-policy, provider-key or model-routing changes were required.
