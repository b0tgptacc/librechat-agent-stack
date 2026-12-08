# Unified LibreChat -> Hermes/OpenClaw

Deployment uses root cron, not the optional systemd timer. See runtime acceptance report for verified state.

## Authority and behavior

`agents/access_snapshot.cjs` executes read-only inside the existing LibreChat Node runtime. It loads `/app/.env`, uses existing `ldapjs` + `mongoose`, and the **live LDAP_SEARCH_FILTER** from `/opt/librechat/.env`. The reviewed filter uses `sAMAccountName={{username}}`, recursive AI-Pilot membership OR the explicit g.gazizov exception. Only that placeholder is replaced with `*` for a paged enumeration; no policy is modified or duplicated. Mongo users are intersected by exact ldapId AND normalized email. Non-LDAP users are denied. AD disabled/expired accounts and explicit Mongo user disabled/banned fields are denied. **LibreChat's separate Keyv `bans` collection is not consumed**: live collection is empty; checkBan.js/getLogStores.js use temporary user/IP violation bans with cached expiry. IP/session bans remain LibreChat middleware responsibility; supporting persistent per-account bans from that collection requires a tested adapter for its exact Keyv schema and is not claimed here. LDAP credentials stay inside the process and errors suppress their details.

`agents/access_sync.py` validates a complete fresh snapshot, then reconciles all Mongo users, including future first logins. New users receive BOTH engines and `common` department (never guessed from AD or email). Existing slug, department, keys, engine keys and personal files remain unchanged. Removed/disabled users leave the active router list and Compose; `--remove-orphans` removes only their containers, NOT host data. Historical `access-registry.json` retains keys and identity, root-only, so re-admission with the SAME Mongo id does not rotate them. Reused email/different Mongo id is quarantined, counted as a conflict, and cannot inherit old data; unrelated revocations proceed. Manual admin review is required to resolve a conflict.

Successful no-change ticks do NOT call cmd_up, build, rewrite configs, restart/recreate containers, or write registry. First apply pins exact *existing* Hermes/OpenClaw/router image IDs in `access-images.json`. No builds, pulls, downloads or new dependencies. The existing router code/image is unchanged. `stand.py` has an explicit managed-users/reuse-images/publisher interface; managed mode NEVER reads users.csv or queries Mongo itself. Once access-registry.json exists, legacy `stand.py up` REFUSES obsolete CSV mode, including calls from apply-update.sh. Operators must run access_sync.py after updates; upstream updates overwriting these files must preserve this patch.

### Router visibility and revocation window

The old direct-file Docker bind mount would retain the old inode after atomic rename. Compose now mounts ONLY `agents-data/access-live/` read-only and sets `USERS_FILE=/data/access-live/users.json`; existing router mtime reload sees replacements. First apply recreates the router once because its mount/environment changes. Later authorization changes are visible immediately on atomic publication, without a router build/restart. Per-user engine containers only change when their Compose configuration changes.

Schedule minutely: new grants/removals/AD disabled accounts are observed by the next successful tick, normally <=60 seconds PLUS LDAP/Mongo query and initial container startup. In-flight responses already authorized are not cancelled. There is NO login hook.

**Explicit outage policy:** malformed, incomplete, stale, failed LDAP/Mongo snapshots cause NO grants, registry writes, config writes, or Compose action. Previously known authorization remains last-known-good; revocation cannot be guaranteed while LDAP/Mongo/scheduler is unavailable. No expiring lease is implemented (would require changing router code/image). Monitor failed cron/service ticks and alert; if strict outage fail-closed revocation is required, do not deploy this variant without adding a router lease. This is not silently claimed as strict <=60-second revocation under upstream failures.

## Tests / read-only preview

From /home/eye/access-unification-stage:

    python3 -m unittest discover -s tests -v
    docker run --rm --pull never --network none --entrypoint node \
      -v /home/eye/access-unification-stage:/stage:ro \
      $(docker inspect -f '{{.Image}}' LibreChat) /stage/tests/test_snapshot.cjs
    python3 agents/access_sync.py --check \
      --data /home/eye/access-unification-stage/preview-data \
      --lock /home/eye/access-unification-stage/check.lock

Preview with production agents-data should be run as root or through the approved Docker helper with /opt mounted read-only. Check mode creates only its explicit lock file, never data/config/container changes. Reports contain counts and status only, no emails/keys.

## Proposed deployment (PARENT ONLY)

1. Verify root-only backup of stand.py, users.json, users.csv and docker-compose.yml; keep current image IDs. Do not modify LDAP/LibreChat policy, model configuration or UI.
2. Install ONLY agents/stand.py, agents/access_sync.py, agents/access_snapshot.cjs into /opt/avtom1cgl/agents, owned root, modes 0644 (Python is invoked explicitly). Do NOT copy staged router directory or tests over production. Source directory must not be employee-writable.
3. Root read-only preview: `python3 /opt/avtom1cgl/agents/access_sync.py --check`. Verify eligible=3, conflicts=0, existing dept/id/key hashes preserved.
4. First root apply: `python3 /opt/avtom1cgl/agents/access_sync.py`. It copies existing identities from users.json, adds the third user, archives all identities, atomically publishes active authorization and runs Compose with the current image IDs. Router is recreated once to fix the mount; no image build.
5. Verify nonsecret counts, unchanged existing hashes, unique per-user mounts and keys, unknown users403/unauthenticated401, both engines for g.gazizov, file isolation, then second apply changed=false and stable container start times.
6. Install EITHER `deploy/avtom1cgl-access-sync.cron` as /etc/cron.d/avtom1cgl-access-sync (root:root0644, cron daemon active), OR systemd service+timer; never both. Cron logs go to /var/log/avtom1cgl-access-sync.log; rotate under host policy. No service restarts were performed in stage.
7. Monitor failures/conflicts. access-images.json pins IDs intentionally; upgrades require an explicitly reviewed offline image update, not automatic tag drift.

A cross-process nonblocking flock at /run/lock/avtom1cgl-agents.lock serializes sync invocations. Pending state survives interruption/Compose failure and retries with the same keys. Do not run legacy tools/maintenance concurrently with the first migration. The registry blocks legacy CSV up after activation.

## Rollback (PARENT ONLY)

Disable/remove cron or stop+disable timer FIRST. Preserve access-registry.json and new users' host directories for recovery; do not delete personal data. Restore backed-up stand.py, users.json and docker-compose.yml and run docker compose with that restored file (no builds). The restored router mount/environment forces its recreation; `--remove-orphans` stops newly added containers without deleting their host data. Move (do not destroy) access-registry.json/access-images.json/access-live/.access-sync-pending aside if intentionally returning to legacy CSV management. Keep the new user's files; never assign their slug to another Mongo id. Restore the unified mode before any future normal update if CSV must no longer be authoritative.
