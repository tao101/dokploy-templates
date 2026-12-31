# Trigger.dev Distributed Deployment Guide (Dokploy)

Deploy Trigger.dev v4.8.10 with a separate webapp server and worker server(s) using Dokploy.

## Upgrade an Existing Deployment to v4.8.10 (December 2026)

These templates pin the webapp and supervisor images to `v4.8.10`. Review the
[v4.8.10 release](https://github.com/triggerdotdev/trigger.dev/releases/tag/v4.8.10) and the
releases between your version and it before upgrading. Every task project must already be on the
Trigger.dev v4 SDK/CLI.

| Service | Before | Now |
|---------|--------|-----|
| Webapp, supervisor | `v4.5.8` | `v4.8.10` |
| PostgreSQL | `postgres:14` | `postgres:14.25` (same major version, data directory reused) |
| Redis | `redis:7` | `redis:7.4.12` |
| ClickHouse | `25.8` | `26.3.77.6` |
| Electric | `1.2.9` | `1.8.1` |
| Object storage | `pgsty/minio` + `pgsty/mc` | `pgsty/silo` (the same fork under its new name; `mc` is included) |
| Registry | `registry:2` | `registry:3.1.4` |
| Docker socket proxy | `latest` | `v0.5.0` |

The datastores are part of the webapp compose, so they are upgraded with it; workers come last.

1. Back up PostgreSQL, ClickHouse, the object storage volume, the registry volume and your current
   Dokploy environment values. Take a server snapshot before the ClickHouse upgrade: 26.3 rewrites
   metadata on first start, and going back to 25.8 on the same volume is not supported.
2. Keep every secret, database password, the registry password and the worker token unchanged.
3. Paste the new compose files and redeploy. Nothing has to change in the environment for the
   version itself (see "Security Defaults" below for the variables that are now required:
   `WHITELISTED_EMAILS` and `TRIGGER_METRICS_AUTH_PASSWORD`):
   - The webapp compose uses the current Run Engine variable names (`COMMON_WORKER_CONCURRENCY_LIMIT`,
     `RUN_ENGINE_MASTER_QUEUE_*`, `RUN_ENGINE_PROCESS_WORKER_QUEUE_DEBOUNCE_MS`); the old
     `WORKER_CONCURRENCY`, `MASTER_QUEUE_*`, `MARQS_*` names are ignored by this version.
   - Realtime is pinned to what the stack runs: `REALTIME_STREAMS_DEFAULT_VERSION=v1` (Redis) and
     `REALTIME_BACKEND_DEFAULT=electric`. Upstream's new default (v2 streams) needs an S2 service.
   - The artifacts API gets its own `ARTIFACTS_OBJECT_STORE_*` settings and `minio-init` creates
     the `artifacts` bucket next to `packets`. Without them `POST /api/v1/artifacts` answers 500.
   - Registry 3 no longer reads `/etc/docker/registry/config.yml`; the compose writes its config
     itself.
   - The registry now has a named volume, `registry-data`. Earlier versions of this compose kept the
     images in an unnamed volume tied to the container, which `docker compose down` or a cleanup of
     stopped containers loses. The named volume starts empty, so carry the images over (see below).
   - Electric has no volume. `ELECTRIC_IMAGE` is still read if you need to pin another build; the
     `electricsql/electric-temp` workaround from September 2026 is gone, so delete that line from
     your environment.
   - ClickHouse no longer keeps `trace_log`, `opentelemetry_span_log`, `processors_profile_log`
     and `query_views_log`, and the memory and query profilers are off. On a busy instance
     `trace_log` grows by one row per 4 MB allocated and ends up starving the merge pool. Free the
     space the old tables hold once, after the upgrade:
     `docker exec <prefix>-clickhouse clickhouse-client --password "$CLICKHOUSE_PASSWORD" --query "DROP TABLE IF EXISTS system.trace_log SYNC"`
     (repeat for the other three).

   **Keep the task images.** If your registry service has no `volumes:` entry yet, copy the images out
   before the redeploy and back in after it, on the webapp server:

   ```bash
   docker cp <prefix>-registry:/var/lib/registry ./registry-backup      # before
   # redeploy with the new compose, then:
   docker cp ./registry-backup/. <prefix>-registry:/var/lib/registry/   # after
   ```

   Skipping this means every task project has to be deployed again before its runs can start on a
   server that does not have the image yet.
4. The webapp entrypoint applies the PostgreSQL and ClickHouse migrations on start. Wait for its
   healthcheck, then redeploy each worker.
5. In each task project run `npx trigger.dev@4.8.10 update`, review the dependency changes and
   redeploy with that CLI.
6. Verify login, an existing run, a newly triggered run, task logs and a deploy (registry push
   and pull).

**Not on v4.9 yet.** Upstream v4.9 removes Electric from its self-hosting stack and starts the
supervisor differently. These templates stay on the 4.8 line until that migration has been
tested; do not just change the tag.

## Security Defaults

- **Secrets are required.** The env templates ship blank secrets and the compose refuses to
  deploy while one is blank (`required variable ... is missing a value`). Generate each with
  `openssl rand -hex 16`. Existing deployments already have them set.
- **Sign-in is closed by default.** `WHITELISTED_EMAILS` is required: a regex of the email
  addresses that may log in, for example `(you|colleague)@yourcompany\.com`. Without it anyone who
  reaches the login page can create an account and an organisation on your instance. `ADMIN_EMAILS`
  (optional) makes matching users admin when they first sign in. An admin can act as any user and
  read every environment variable, so name single addresses, never a whole domain. Taking an
  address out does not demote a user who is already admin: set `admin` to false on their row in
  the `User` table.
- **Mark credentials as secret.** A variable saved without "Secret value" can be read back in the
  dashboard by everyone with access to the project, and by every admin.
- **Metrics need a token.** `/metrics` answers on the public domain. `TRIGGER_METRICS_AUTH_PASSWORD`
  is required; a scraper sends it as `Authorization: Bearer <value>`.
- **Magic links only work in the browser that requested them**
  (`MAGIC_LINK_SAME_BROWSER_REQUIRED=true`).
- **Workers accept no inbound connections.** The supervisor port 8020 is published on
  `127.0.0.1`; task containers reach it over `dokploy-network`.
- **The datastores are not published on the host.** Postgres, Redis, ClickHouse, Electric and
  MinIO are only reachable on the compose network.
- Only ports 80/443 (Traefik) and SSH need to be open on either server.

## Architecture

```
[Webapp Server]                         [Worker Server]
trigger:3000 (HTTPS, public)  <------   supervisor (connects via TRIGGER_API_URL)
postgres:5432                           supervisor:8020 (workload API)
redis:6379                              (task containers only, not published)
clickhouse:8123                         docker-proxy:2375
electric:3000                           /var/run/docker.sock
minio:9000                              |
registry:5000 (HTTPS, public)           task containers (spawned)
```

**Communication flow:**
- **Worker -> Webapp**: HTTPS via public `TRIGGER_API_URL` (no firewall issue)
- **Webapp -> Worker**: none. The supervisor pulls work from the webapp; port 8020 is for the task containers on the worker itself.
- **Worker -> Registry**: HTTPS via public `DOCKER_REGISTRY_URL` (pulls task images)

## Prerequisites

- Two servers (or more for multiple workers)
- Dokploy installed on both servers
- DNS records pointing to both servers:
  - `trigger.yourdomain.com` -> Webapp server IP
  - `registry.yourdomain.com` -> Webapp server IP
- Docker installed on both servers (Dokploy handles this)

## Step 1: Prepare the Webapp Server

1. Run **[`../SERVER-SETUP.md`](../SERVER-SETUP.md)** first (system updates, Dokploy install, Docker daemon tuning, kernel params, file descriptors, swap, firewall, NTP).
2. Then run **`server-setup-webapp.md`** on the webapp server for any remaining app-specific tuning.

If you already ran `SERVER-SETUP.md`, all base kernel tuning is done — `server-setup-webapp.md` has no additional required steps beyond the shared guide.

Verify output shows all expected values.

## Step 2: Deploy Webapp on Dokploy

### 2.1 Create Compose Project

1. In Dokploy UI, go to **Projects** -> **Create Project**
2. Name it `trigger-webapp` (or similar)
3. Inside the project, create a new **Compose** service
4. Set **Source** to "Raw" (paste compose directly)

### 2.2 Paste Compose File

Copy the entire contents of `trigger-webapp-docker-compose.yml` into the compose editor.

### 2.3 Configure Environment Variables

1. Go to the **Environment** tab of the compose service
2. Copy the contents of `trigger-webapp.env`
3. Paste into the environment variables section

### 2.4 Secrets

The env file contains placeholders. For a fresh deployment, generate a unique value
for every required secret with:

```bash
openssl rand -hex 16
```

**Important:** Copy the generated `MANAGED_WORKER_SECRET` and `REGISTRY_PASSWORD`
values to the worker env file; they must match the webapp.

### 2.5 Select Hardware Tier

In the env vars, uncomment ONE tier section for PostgreSQL, Redis, and resource limits matching your server:

| Tier | Server | PG_SHARED_BUFFERS | REDIS_MAXMEMORY |
|------|--------|-------------------|-----------------|
| 1 | 4 vCPU, 16GB RAM | 4GB | 6gb |
| 2 | 8 vCPU, 32GB RAM | 8GB | 12gb |
| 3 | 16 vCPU, 64GB RAM | 16GB | 24gb |
| 4 | 32 vCPU, 128GB RAM | 32GB | 48gb |

### 2.6 Deploy

Click **Deploy**. Wait for all services to start (first deploy takes a few minutes as images are pulled).

Check logs for the trigger service - it should show startup messages and eventually print the worker token.

## Step 3: Configure Domains

After the first deploy succeeds, add domains in the Dokploy UI.

### 3.1 Trigger Webapp Domain

1. In Dokploy, go to your compose service -> **Domains**
2. Click **Add Domain**
3. Configure:
   - **Domain**: `trigger.yourdomain.com`
   - **Service Name**: `trigger` (the service name in the compose file)
   - **Container Port**: `3000`
   - **HTTPS**: Enabled (Traefik auto-provisions SSL via Let's Encrypt)

### 3.2 Registry Domain

1. Click **Add Domain** again
2. Configure:
   - **Domain**: `registry.yourdomain.com`
   - **Service Name**: `registry`
   - **Container Port**: `5000`
   - **HTTPS**: Enabled

### 3.3 Update Environment Variables

Update these env vars to match your domains:

```
TRIGGER_DOMAIN=trigger.yourdomain.com
REGISTRY_DOMAIN=registry.yourdomain.com
```

### 3.4 Redeploy

Redeploy the compose service so the trigger app picks up the correct domain URLs.

### 3.5 Verify

- Visit `https://trigger.yourdomain.com` - you should see the Trigger.dev login page
- Test registry: `curl -s -o /dev/null -w '%{http_code}' https://registry.yourdomain.com/v2/` should print `401`: the registry is up and asks for a password

## Step 4: Get Worker Token

After the webapp is running, retrieve the worker token from the trigger container logs:

```bash
# Find the trigger container
docker ps | grep trigger-webapp-trigger

# Get the worker token
docker logs <trigger-container-name> 2>&1 | grep -A15 "Worker Token"
```

Copy the `TRIGGER_WORKER_TOKEN` value (starts with `tr_wgt_`).

The token is printed only once, on the first start. If the log has already rotated, read it from the shared volume:

```bash
docker exec <trigger-container-name> cat /home/node/shared/worker_token
```

## Step 5: Prepare the Worker Server

1. Run **[`../SERVER-SETUP.md`](../SERVER-SETUP.md)** first (system updates, Dokploy install, Docker daemon tuning, kernel params, file descriptors, swap, firewall, NTP).
2. Then run **`server-setup-worker.md`** on the worker server for worker-specific tuning: ephemeral port range expansion (`ip_local_port_range`).

Verify output shows all expected values.

## Step 6: Deploy Worker on Dokploy

### 6.1 Create Compose Project

1. In Dokploy UI **on the worker server**, go to **Projects** -> **Create Project**
2. Name it `trigger-worker`
3. Inside the project, create a new **Compose** service
4. Set **Source** to "Raw"

### 6.2 Paste Compose File

Copy the entire contents of `trigger-worker-docker-compose.yml` into the compose editor.

### 6.3 Configure Environment Variables

1. Go to the **Environment** tab
2. Copy the contents of `trigger-worker.env`
3. Paste into the environment variables section

### 6.4 Set Required Values

Update these values:

| Variable | Value | Source |
|----------|-------|--------|
| `TRIGGER_API_URL` | `https://trigger.yourdomain.com` | Your webapp domain from Step 3 |
| `TRIGGER_WORKER_TOKEN` | `tr_wgt_xxxxx` | From Step 4 |
| `DOCKER_REGISTRY_URL` | `https://registry.yourdomain.com` | Your registry domain from Step 3 |

**Note:** Copy `MANAGED_WORKER_SECRET` and `REGISTRY_PASSWORD` from the deployed
webapp environment. `DOCKER_RUNNER_NETWORKS` is hardcoded to `dokploy-network` in
the compose file — no configuration needed.

### 6.5 Deploy

Click **Deploy**. Check the supervisor logs:

```bash
docker logs <trigger-worker-supervisor-container> 2>&1 | tail -50
```

You should see it connect to the webapp and start polling for work.

## Step 7: Verify Cross-Server Connectivity

### 7.1 Worker -> Webapp (HTTPS)

From the worker server, verify it can reach the webapp:

```bash
curl -s https://trigger.yourdomain.com/healthcheck
```

Should return a 200 response. This is the public HTTPS endpoint - no special firewall rules needed.

### 7.2 Supervisor Health (on the worker)

The webapp does not connect to the worker. Check the supervisor on the worker server itself:

```bash
curl -s http://127.0.0.1:8020/health
```

Should return a 200 response. If not, check that the supervisor container is running and healthy.

### 7.3 Worker -> Registry (HTTPS)

From the worker server, verify it can pull images:

```bash
curl -s -u trigger:<REGISTRY_PASSWORD> https://registry.yourdomain.com/v2/
```

Should return `{}`. Without the password it answers `401`.

### 7.4 Check Supervisor Logs

The supervisor logs should show:

```
Connected to webapp at https://trigger.yourdomain.com
Polling for work...
```

If you see connection errors, verify `TRIGGER_API_URL` and `TRIGGER_WORKER_TOKEN`.

## Step 8: Optional Configuration

### Email (Magic Link Login)

Email is optional. With `EMAIL_TRANSPORT` unset the webapp starts normally and prints each magic
link to its log instead of sending it:

```bash
docker logs <trigger-container> 2>&1 | grep -o 'https\?://[^ ]*/magic?[^ ]*' | tail -1
```

To enable email login, set these in the webapp env:

```
WHITELISTED_EMAILS=user@yourdomain.com
EMAIL_TRANSPORT=resend
FROM_EMAIL=noreply@yourdomain.com
RESEND_API_KEY=re_xxxxxxxxxxxx
```

### Alerts

Alerts reuse the email settings above. No separate alert configuration needed.

### Slack Integration

```
ORG_SLACK_INTEGRATION_CLIENT_ID=your-client-id
ORG_SLACK_INTEGRATION_CLIENT_SECRET=your-client-secret
```

### Admin Auto-Promotion

```
ADMIN_EMAILS=you@yourcompany\.com
```

Name single addresses. An admin can open every organisation on the instance.

### Backups

These templates do not include a backup service. Back up at least PostgreSQL yourself: it holds the
projects, schedules and encrypted environment variables, and the environment variables are only
readable with the `ENCRYPTION_KEY` from your env file, so keep a copy of that file off the server too.

## Troubleshooting

### Supervisor can't connect to webapp

**Symptom:** Supervisor logs show connection refused or timeout to TRIGGER_API_URL.

**Fix:**
- Verify `TRIGGER_API_URL` is correct and accessible from worker server
- Check DNS resolution: `nslookup trigger.yourdomain.com` from worker server
- Verify the webapp's trigger service is running: `docker ps | grep trigger`

### Tasks stay queued

**Symptom:** Tasks stay in "queued" state, never start executing.

**Fix:**
- Check the supervisor logs on the worker: it must be dequeuing from `TRIGGER_API_URL` without auth errors (`TRIGGER_WORKER_TOKEN`, `MANAGED_WORKER_SECRET`).
- From the worker, `curl -s -o /dev/null -w '%{http_code}' $TRIGGER_API_URL/healthcheck` must print 200.
- The worker must be able to pull from the registry (`DOCKER_REGISTRY_URL`, `REGISTRY_PASSWORD`).

### Worker token invalid

**Symptom:** Supervisor logs show authentication errors.

**Fix:**
- Re-check the token from webapp logs: `docker logs <trigger-container> 2>&1 | grep -A15 "Worker Token"`
- Ensure no extra whitespace in the env var
- The token is generated on first webapp boot - if you recreated the database, you need a new token

### Task containers can't pull images

**Symptom:** Tasks fail with "image pull" errors.

**Fix:**
- Verify `DOCKER_REGISTRY_URL` matches the webapp's registry domain
- Verify `REGISTRY_USERNAME` and `REGISTRY_PASSWORD` match webapp values
- Test: `docker login registry.yourdomain.com -u trigger -p <password>`

### ClickHouse not starting

**Symptom:** ClickHouse container exits or restarts repeatedly.

**Fix:**
- Check `ulimit -n` on the host is at least 262144
- Verify `fs.file-max` sysctl: `sysctl fs.file-max` (should be 2097152)
- Check ClickHouse logs: `docker logs <clickhouse-container>`

### PostgreSQL performance issues

**Symptom:** Slow queries, high CPU on database.

**Fix:**
- Ensure you selected the correct tier for your server size
- Check shared_buffers is set correctly: `docker exec <pg-container> psql -U postgres -c "SHOW shared_buffers;"`
- If using huge pages, verify: `sysctl vm.nr_hugepages` (uncomment in server-setup-webapp.md)
- Monitor connections: `docker exec <pg-container> psql -U postgres -c "SELECT count(*) FROM pg_stat_activity;"`

### Redis warnings in logs

**Symptom:** Redis logs show "WARNING Memory overcommit must be enabled!"

**Fix:**
- Verify `vm.overcommit_memory=1`: `sysctl vm.overcommit_memory`
- If not set, run: `sudo sysctl -w vm.overcommit_memory=1` and add to `/etc/sysctl.conf`

## File Reference

| File | Purpose |
|------|---------|
| `trigger-webapp-docker-compose.yml` | Webapp compose (trigger, postgres, redis, clickhouse, electric, minio, registry) |
| `trigger-webapp.env` | Webapp environment with required secret placeholders and tiered hardware tuning |
| `trigger-worker-docker-compose.yml` | Worker compose (supervisor, docker-proxy) |
| `trigger-worker.env` | Worker environment with matching secrets and scaling settings |
| `server-setup-webapp.md` | Host kernel tuning commands for webapp server |
| `server-setup-worker.md` | Host kernel tuning for worker server |
| `DEPLOY-GUIDE.md` | This guide |
