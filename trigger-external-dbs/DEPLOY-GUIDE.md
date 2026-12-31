# Trigger.dev Distributed Deployment Guide — External Databases (Dokploy Remote Servers)

Deploy Trigger.dev v4.8.10 with databases on a dedicated Dokploy remote server, the webapp as a Dokploy Stack (Docker Swarm with replicas), and multiple workers on Dokploy remote servers.

## Upgrade an Existing Deployment to v4.8.10 (December 2026)

These templates pin the webapp and supervisor images to `v4.8.10`. Review the
[v4.8.10 release](https://github.com/triggerdotdev/trigger.dev/releases/tag/v4.8.10) and the
releases between your version and it before upgrading. Every task project must already be on the
Trigger.dev v4 SDK/CLI.

| Service | Before | Now |
|---------|--------|-----|
| Webapp, supervisor | `v4.5.8` | `v4.8.10` |
| PostgreSQL | `postgres:16` | `postgres:16.16` (same major version, data directory reused) |
| Redis | `redis:7` | `redis:7.4.12` |
| ClickHouse | `25.8` | `26.3.77.6` |
| Electric | `1.4.4` | `1.8.1` |
| Object storage | `pgsty/minio` + `pgsty/mc` | `pgsty/silo` (the same fork under its new name; `mc` is included) |
| Registry | `registry:2` | `registry:3.1.4` |
| Docker socket proxy | `latest` | `v0.5.0` |

Deploy `trigger-dbs-docker-compose.yml` on the DB server first, then the webapp, then the workers.

1. Back up PostgreSQL, ClickHouse, the object storage volume, the registry volume and your current
   Dokploy environment values. Take a server snapshot before the ClickHouse upgrade: 26.3 rewrites
   metadata on first start, and going back to 25.8 on the same volume is not supported.
2. Keep every secret, database password, the registry password and the worker token unchanged.
3. Paste the new compose files and redeploy. Nothing has to change in the environment for the
   version itself (see "Security Defaults" below for the variables that are now required:
   `WHITELISTED_EMAILS`, `TRIGGER_METRICS_AUTH_PASSWORD`, and `DBS_BIND_ADDRESS` on the DB server):
   - The webapp compose uses the current Run Engine variable names (`COMMON_WORKER_CONCURRENCY_LIMIT`,
     `RUN_ENGINE_MASTER_QUEUE_*`, `RUN_ENGINE_PROCESS_WORKER_QUEUE_DEBOUNCE_MS`); the old
     `WORKER_CONCURRENCY`, `MASTER_QUEUE_*`, `MARQS_*` names are ignored by this version.
   - Realtime is pinned to what the stack runs: `REALTIME_STREAMS_DEFAULT_VERSION=v1` (Redis) and
     `REALTIME_BACKEND_DEFAULT=electric`. Upstream's new default (v2 streams) needs an S2 service.
   - The artifacts API gets its own `ARTIFACTS_OBJECT_STORE_*` settings and `minio-init` creates
     the `artifacts` bucket next to `packets`. Without them `POST /api/v1/artifacts` answers 500.
   - Registry 3 no longer reads `/etc/docker/registry/config.yml`; the compose writes its config
     itself. The `registry-data` volume is reused.
   - Electric has no volume. `ELECTRIC_IMAGE` is still read if you need to pin another build; the
     `electricsql/electric-temp` workaround from September 2026 is gone, so delete that line from
     your environment.
   - ClickHouse no longer keeps `trace_log`, `opentelemetry_span_log`, `processors_profile_log`
     and `query_views_log`, and the memory and query profilers are off. On a busy instance
     `trace_log` grows by one row per 4 MB allocated and ends up starving the merge pool. Free the
     space the old tables hold once, after the upgrade:
     `docker exec <prefix>-clickhouse clickhouse-client --password "$CLICKHOUSE_PASSWORD" --query "DROP TABLE IF EXISTS system.trace_log SYNC"`
     (repeat for the other three).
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
  `127.0.0.1`; task containers reach it over the `trigger-tasks` network.
- **The datastore ports are published on a private address only.** `DBS_BIND_ADDRESS` is
  required on the DB server and must be its private network address; `DB_HOST` on the webapp is
  the same address. `ufw` does not filter ports that Docker publishes, see
  [`server-setup-dbs.md`](server-setup-dbs.md) section 6.
- Only ports 80/443 (Traefik) and SSH need to be open to the internet, on the webapp server.

## Architecture

```
[DB Server - Dokploy Remote]            [Webapp Server - Dokploy Swarm]         [Worker Servers x4 - Dokploy Remote]
trigger-dbs (Compose)                   trigger-webapp (Stack)                  trigger-worker (Compose)
Standalone Docker, exposed ports        Only Swarm component                    Standalone Docker
  postgres :5432 ──┐                      trigger:3000 (replicas)  <────────── supervisor:8020
  redis :6379 ─────┤  private IP          registry:5000 (1 replica)             docker-proxy
  clickhouse :8123 ┤  (DBS_BIND_          |                                     task containers
  electric :3000 ──┤   ADDRESS)           connects via DB_HOST:port:            (trigger-tasks bridge network)
  minio :9000      ┘                      ${DB_HOST}:5432 (postgres)
                                          ${DB_HOST}:6379 (redis)
                                          ${DB_HOST}:8123 (clickhouse)
                                          ${DB_HOST}:3000 (electric)
                                          ${DB_HOST}:9000 (minio)
```

**Deployment modes:**
- **Databases**: Dokploy remote server, **Compose** (`docker compose up`) — standalone Docker, exposed ports on host
- **Webapp**: Dokploy Swarm, **Stack** (`docker stack deploy`) — stateless, Swarm replicas, uses `dokploy-network` only for Traefik routing
- **Workers**: Dokploy remote servers, **Compose** (`docker compose up`) — standalone Docker, one per remote server, `trigger-tasks` bridge network for task containers

**Communication flow:**
- **Webapp -> DBs**: Via `DB_HOST:port`, the DB server's private network address (`DBS_BIND_ADDRESS` there)
- **Worker -> Webapp**: HTTPS via public `TRIGGER_API_URL` (no firewall issue)
- **Webapp -> Worker**: none. The supervisor pulls work from the webapp; port 8020 is for the task containers on the worker itself.
- **Worker -> Registry**: HTTPS via public `DOCKER_REGISTRY_URL` (pulls task images)

## Prerequisites

- 1 Dokploy server with **Swarm enabled** (webapp server)
- 1+ Dokploy **remote servers** for databases (standalone Docker, NOT in Swarm)
- 1+ Dokploy **remote servers** for workers (standalone Docker, NOT in Swarm)
- **Network**: Webapp server must be able to reach DB server ports: 5432 (postgres), 6379 (redis), 3000 (electric), 8123 (clickhouse), 9000 (minio)
- **Network**: a private network between the webapp server and the DB server (workers only need outbound HTTPS)
- DNS records:
  - `trigger.yourdomain.com` -> Webapp server IP
  - `registry.yourdomain.com` -> Webapp server IP

## Shared Secrets Reference

These secrets must be identical across env files:

| Secret | `trigger-dbs.env` | `trigger-webapp.env` | `trigger-worker.env` |
|--------|:--:|:--:|:--:|
| `POSTGRES_PASSWORD` | Yes | Yes | - |
| `REDIS_PASSWORD` | Yes | Yes | - |
| `CLICKHOUSE_PASSWORD` | Yes | Yes | - |
| `MINIO_PASSWORD` | Yes | Yes | - |
| `ELECTRIC_SECRET` | Yes | - | - |
| `MANAGED_WORKER_SECRET` | - | Yes | Yes |
| `REGISTRY_PASSWORD` | - | Yes | Yes |

The env files contain matching placeholders, not deployable secrets. For a fresh
deployment, generate each value and copy it to every env file marked `Yes`.

## Step 1: Prepare the Database Server

1. Run **[`../SERVER-SETUP.md`](../SERVER-SETUP.md)** first (system updates, Dokploy install, Docker daemon tuning, kernel params, file descriptors, swap, firewall, NTP).
2. Then run **`server-setup-dbs.md`** on the DB server for database-specific tuning: `vm.overcommit_memory=1` (Redis), high `fs.file-max` (ClickHouse), huge pages (PostgreSQL).

**Note:** set `DBS_BIND_ADDRESS` in `trigger-dbs.env` to the DB server's private network address before deploying. `server-setup-dbs.md` section 6 explains why a host firewall alone does not protect these ports.

Verify output shows all expected values.

## Step 2: Deploy Databases on Dokploy

### 2.1 Create Compose Project

1. In Dokploy UI, go to the **DB remote server**, then **Projects** -> **Create Project**
2. Name it `trigger-dbs` (or similar)
3. Inside the project, create a new **Compose** service
4. Set **Source** to "Raw" (paste compose directly)

### 2.2 Paste Compose File

Copy the entire contents of `trigger-dbs-docker-compose.yml` into the compose editor.

### 2.3 Configure Environment Variables

1. Go to the **Environment** tab of the compose service
2. Copy the contents of `trigger-dbs.env`
3. Paste into the environment variables section

### 2.4 Deploy

Click **Deploy**. Wait for all 6 services to become healthy (first deploy takes a few minutes as images are pulled). The minio-init container will run once and exit after configuring MinIO.

### 2.5 Verify Database Health

Check that all services are healthy:

```bash
docker ps --filter "name=trigger-dbs" --format "table {{.Names}}\t{{.Status}}"
```

Expected: 5 long-running containers showing `(healthy)` plus minio-init which exits after completion.

### 2.6 Verify Port Connectivity

From the **webapp server**, verify the DB server ports are reachable:

```bash
nc -zv <DB_HOST> 5432    # postgres
nc -zv <DB_HOST> 6379    # redis
nc -zv <DB_HOST> 3000    # electric
nc -zv <DB_HOST> 8123    # clickhouse
nc -zv <DB_HOST> 9000    # minio
```

Replace `<DB_HOST>` with the DB server's private network address. All should report "Connection succeeded" or "open". If any fail, check that `DBS_BIND_ADDRESS` on the DB server is the address you are testing and that both servers are on the same private network.

## Step 3: Prepare the Webapp Server

1. Run **[`../SERVER-SETUP.md`](../SERVER-SETUP.md)** first.
2. Then run **`server-setup-webapp.md`** — lighter tuning since no databases run here. **Includes NFS server setup** (§4) required for multi-node Swarm — the shared worker token volume uses NFS so trigger replicas can run on any Swarm node.

## Step 4: Deploy Webapp as Dokploy Stack

The webapp is deployed as a **Stack** (not Compose) to enable Docker Swarm replicas for high availability. It connects to the external databases via `DB_HOST:port` (the DB server's private network address).

### 4.1 Create Stack Project

1. In Dokploy UI **on the webapp server**, go to **Projects** -> **Create Project**
2. Name it `trigger-webapp` (or similar)
3. Inside the project, create a new **Stack** service (NOT Compose)
4. Set **Source** to "Raw"

### 4.2 Paste Compose File

Copy the entire contents of `trigger-webapp-docker-compose.yml` into the stack editor.

### 4.3 Configure Environment Variables

1. Go to the **Environment** tab
2. Copy the contents of `trigger-webapp.env`
3. Paste into the environment variables section

**Required env vars to set:**
- `DB_HOST` -- the DB server's private network address address (used to construct connection strings for postgres, redis, clickhouse, electric, minio)
- `REDIS_PASSWORD` -- must match the value in `trigger-dbs.env`
- All other shared secrets (`POSTGRES_PASSWORD`, `CLICKHOUSE_PASSWORD`, `MINIO_PASSWORD`) must also match `trigger-dbs.env`

### 4.4 First Deploy -- Single Replica

**Important:** For the first deploy, ensure `TRIGGER_REPLICAS=1` in the env vars. This is already the default in `trigger-webapp.env`.

The single-replica first deploy is required to:
1. Run Prisma database migrations (only one instance should run migrations)
2. Generate the bootstrap worker token
3. Write the token to the shared volume

Click **Deploy**. The trigger app will connect to the external databases via `DB_HOST:port`.

### 4.5 Verify First Deploy

Check the Swarm service status:

```bash
# List stack services
docker service ls --filter "name=trigger-webapp"

# Check trigger service logs
docker service logs trigger-webapp_trigger --tail 100

# Look for successful startup and worker token
docker service logs trigger-webapp_trigger 2>&1 | grep -A15 "Worker Token"
```

**Note:** If databases are not yet healthy when the webapp starts, the trigger container will restart automatically (via `deploy.restart_policy`). It will recover once DBs are reachable. Always deploy DBs first and verify they're healthy.

### 4.6 Secrets

The env file contains placeholders. For a fresh deployment, generate a unique value
for every required secret with:

```bash
openssl rand -hex 16
```

**Important:** Shared secrets (POSTGRES_PASSWORD, REDIS_PASSWORD, CLICKHOUSE_PASSWORD, MINIO_PASSWORD) must match `trigger-dbs.env`. See the Shared Secrets Reference table above.

## Step 5: Configure Domains

After the first deploy succeeds, add domains in the Dokploy UI.

### 5.1 Trigger Webapp Domain

1. In Dokploy, go to your stack service -> **Domains**
2. Click **Add Domain**
3. Configure:
   - **Domain**: `trigger.yourdomain.com`
   - **Service Name**: `trigger` (the service name in the compose file)
   - **Container Port**: `3000`
   - **HTTPS**: Enabled (Traefik auto-provisions SSL via Let's Encrypt)

### 5.2 Registry Domain

1. Click **Add Domain** again
2. Configure:
   - **Domain**: `registry.yourdomain.com`
   - **Service Name**: `registry`
   - **Container Port**: `5000`
   - **HTTPS**: Enabled

### 5.3 Update Environment Variables

Update these env vars to match your domains:

```
TRIGGER_DOMAIN=trigger.yourdomain.com
REGISTRY_DOMAIN=registry.yourdomain.com
```

### 5.4 Redeploy

Redeploy the stack service so the trigger app picks up the correct domain URLs.

### 5.5 Verify

- Visit `https://trigger.yourdomain.com` -- you should see the Trigger.dev login page
- Test registry: `curl -s -o /dev/null -w '%{http_code}' https://registry.yourdomain.com/v2/` should print `401`: the registry is up and asks for a password

## Step 6: Get Worker Token

After the webapp is running, retrieve the worker token from the Swarm service logs:

```bash
# Get the worker token from service logs
docker service logs trigger-webapp_trigger 2>&1 | grep -A15 "Worker Token"
```

Copy the `TRIGGER_WORKER_TOKEN` value (starts with `tr_wgt_`).

The token is printed only once, on the first start. If the log has already rotated, read it from the shared volume:

```bash
docker exec <trigger-container-name> cat /home/node/shared/worker_token
```

## Step 7: Scale Up Webapp Replicas

Now that the worker token is generated and migrations have run, scale up the webapp:

1. In the webapp env vars, change:
   ```
   TRIGGER_REPLICAS=3
   ```
2. Redeploy the stack.

Each replica runs a single Node.js process — scale horizontally by adding replicas. Replicas spread across all Swarm nodes (manager + workers) via the NFS-backed shared volume. Adjust the replica count and per-replica resource limits based on your **total Swarm capacity** (all nodes combined):

| Server Size | Replicas | TRIGGER_CPUS | TRIGGER_MEMORY | TRIGGER_CPUS_RESERVED | TRIGGER_MEMORY_RESERVED |
|-------------|----------|-------------|---------------|----------------------|------------------------|
| 4 vCPU / 16GB | 2 | 1.5 | 6G | 1 | 3G |
| 8 vCPU / 32GB | 3 | 2 | 5G | 1 | 2G |
| 16 vCPU / 64GB | 6 | 2 | 8G | 1 | 4G |

Verify replicas are running:

```bash
docker service ls --filter "name=trigger-webapp_trigger"
# Should show 3/3 replicas (or your configured count)

docker service ps trigger-webapp_trigger
# Shows each replica's node and status — replicas should be distributed across Swarm nodes
```

## Step 8: Prepare Worker Servers

Repeat this step for **each** of your 4 worker servers.

1. Run **[`../SERVER-SETUP.md`](../SERVER-SETUP.md)** first on each worker server.
2. Then run **`server-setup-worker.md`** on each worker server for worker-specific tuning: ephemeral port range expansion (`ip_local_port_range`).

## Step 9: Deploy Workers on Dokploy

Repeat this step for **each** of your 4 worker servers. Each worker gets its own Dokploy Compose project on its Dokploy remote server with the same compose file and env vars.

### 9.1 Create Compose Project

1. In Dokploy UI, go to the **worker remote server**, then **Projects** -> **Create Project**
2. Name it `trigger-worker` (or `trigger-worker-1`, `trigger-worker-2`, etc.)
3. Inside the project, create a new **Compose** service
4. Set **Source** to "Raw"

### 9.2 Paste Compose File

Copy the entire contents of `trigger-worker-docker-compose.yml` into the compose editor.

### 9.3 Configure Environment Variables

1. Go to the **Environment** tab
2. Copy the contents of `trigger-worker.env`
3. Paste into the environment variables section

### 9.4 Set Required Values

Update these values (same for all workers):

| Variable | Value | Source |
|----------|-------|--------|
| `TRIGGER_API_URL` | `https://trigger.yourdomain.com` | Your webapp domain from Step 5 |
| `TRIGGER_WORKER_TOKEN` | `tr_wgt_xxxxx` | From Step 6 |
| `DOCKER_REGISTRY_URL` | `https://registry.yourdomain.com` | Your registry domain from Step 5 |

**Note:** Copy `MANAGED_WORKER_SECRET` and `REGISTRY_PASSWORD` from the deployed
webapp environment. All workers use the same worker token and shared secrets.

### 9.5 Deploy

Click **Deploy** on each worker server. Check the supervisor logs:

```bash
docker logs <trigger-worker-supervisor-container> 2>&1 | tail -50
```

You should see it connect to the webapp and start polling for work.

### 9.6 Verify All Workers

From any server, check the Trigger.dev dashboard -> **Settings** -> **Workers**. All 4 workers should appear as connected.

## Step 10: Verify Cross-Service Connectivity

### 10.1 Webapp -> Databases (via DB_HOST:port)

From the webapp server, verify the trigger service can reach the databases:

```bash
# Check trigger service logs for successful DB connection
docker service logs trigger-webapp_trigger --tail 200 2>&1 | grep -i "prisma\|database\|connected"

# Verify port connectivity from webapp server to DB server
nc -zv <DB_HOST> 5432    # postgres
nc -zv <DB_HOST> 6379    # redis
nc -zv <DB_HOST> 3000    # electric
nc -zv <DB_HOST> 8123    # clickhouse
nc -zv <DB_HOST> 9000    # minio
```

Replace `<DB_HOST>` with the DB server's private network address.

### 10.2 Worker -> Webapp (HTTPS)

From each worker server, verify it can reach the webapp:

```bash
curl -s https://trigger.yourdomain.com/healthcheck
```

Should return a 200 response.

### 10.3 Supervisor Health (on each worker)

The webapp does not connect to the workers. Check the supervisor on each worker server itself:

```bash
curl -s http://127.0.0.1:8020/health
```

Should return a 200 response. If not, check that the supervisor container is running and healthy.

### 10.4 Worker -> Registry (HTTPS)

From each worker server:

```bash
curl -s -u trigger:<REGISTRY_PASSWORD> https://registry.yourdomain.com/v2/
```

Should return `{}`. Without the password it answers `401`.

### 10.5 Check Supervisor Logs

On each worker, the supervisor logs should show:

```
Connected to webapp at https://trigger.yourdomain.com
Polling for work...
```

## Step 11: Optional Configuration

### Email (Magic Link Login)

Set these in the **webapp** env:

```
WHITELISTED_EMAILS=user@yourdomain.com
EMAIL_TRANSPORT=resend
FROM_EMAIL=noreply@yourdomain.com
RESEND_API_KEY=re_xxxxxxxxxxxx
```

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

### Swarm service commands (webapp)

Since the webapp runs as a Stack, use `docker service` commands instead of `docker` commands:

```bash
# List services
docker service ls --filter "name=trigger-webapp"

# View logs (aggregated from all replicas)
docker service logs trigger-webapp_trigger --tail 100

# View logs from a specific replica
docker service ps trigger-webapp_trigger    # find task ID
docker service logs <task-id>

# Force redeploy (rolling update)
docker service update --force trigger-webapp_trigger

# Scale replicas
docker service scale trigger-webapp_trigger=3

# Inspect service config
docker service inspect trigger-webapp_trigger --pretty
```

### Webapp can't connect to databases

**Symptom:** Trigger service crash-loops with "connection refused" to postgres.

**Fix:**
- Verify `DB_HOST` is set correctly in `trigger-webapp.env` (should be the DB server's private network address)
- Verify DB compose is deployed and all services are healthy on the DB server
- Test port connectivity from the webapp server: `nc -zv <DB_HOST> 5432`
- Check that `DB_HOST` equals `DBS_BIND_ADDRESS` in `trigger-dbs.env` and that both servers are attached to the same private network
- Check shared secrets match between `trigger-dbs.env` and `trigger-webapp.env`

### DB ports not reachable from webapp

**Symptom:** `nc -zv <DB_HOST> 5432` times out or connection refused from the webapp server.

**Fix:**
- Verify the ports are published on the private address (`DBS_BIND_ADDRESS`), not on `127.0.0.1` or a public address: `docker ps --filter "name=trigger-dbs" --format "table {{.Names}}\t{{.Ports}}"`
- If the ports show but are unreachable, the two servers are not on the same private network, or a firewall between them (cloud firewall, `DOCKER-USER` rules from `server-setup-dbs.md` section 6) drops the webapp's address
- Test from the DB server itself: `nc -zv <DBS_BIND_ADDRESS> 5432` (if this fails, the container isn't publishing the port)

### Redis authentication failed

**Symptom:** Webapp logs show "NOAUTH Authentication required" or "ERR invalid password" for Redis connections.

**Fix:**
- Verify `REDIS_PASSWORD` in `trigger-webapp.env` matches `REDIS_PASSWORD` in `trigger-dbs.env` exactly
- Check for extra whitespace or special characters in the password
- Test from the webapp server: `redis-cli -h <DB_HOST> -p 6379 -a <password> ping` (should return `PONG`)

### Supervisor can't connect to webapp

**Symptom:** Supervisor logs show connection refused or timeout to TRIGGER_API_URL.

**Fix:**
- Verify `TRIGGER_API_URL` is correct and accessible from worker server
- Check DNS resolution: `nslookup trigger.yourdomain.com` from worker server
- Verify the webapp service is running: `docker service ls --filter "name=trigger-webapp_trigger"`
- Check service logs: `docker service logs trigger-webapp_trigger --tail 50`

### Tasks stay queued

**Symptom:** Tasks stay in "queued" state, never start executing.

**Fix:**
- Check the supervisor logs on **each** worker: it must be dequeuing from `TRIGGER_API_URL` without auth errors (`TRIGGER_WORKER_TOKEN`, `MANAGED_WORKER_SECRET`).
- From the worker, `curl -s -o /dev/null -w '%{http_code}' $TRIGGER_API_URL/healthcheck` must print 200.
- The worker must be able to pull from the registry (`DOCKER_REGISTRY_URL`, `REGISTRY_PASSWORD`).

### Worker token invalid

**Symptom:** Supervisor logs show authentication errors.

**Fix:**
- Re-check the token from webapp service logs: `docker service logs trigger-webapp_trigger 2>&1 | grep -A15 "Worker Token"`
- Ensure no extra whitespace in the env var
- The token is generated on first webapp boot -- if you recreated the database, you need a new token
- All 4 workers use the same token

### Task containers can't pull images

**Symptom:** Tasks fail with "image pull" errors.

**Fix:**
- Verify `DOCKER_REGISTRY_URL` matches the webapp's registry domain
- Verify `REGISTRY_USERNAME` and `REGISTRY_PASSWORD` match webapp values
- Test: `docker login registry.yourdomain.com -u trigger -p <password>`

### Replicas not starting

**Symptom:** `docker service ls` shows 1/2 or 0/2 replicas.

**Fix:**
- Check pending tasks: `docker service ps trigger-webapp_trigger --no-trunc`
- Look for resource constraint errors (insufficient CPU/memory)
- Adjust `TRIGGER_CPUS`, `TRIGGER_MEMORY` in webapp env if the server is smaller
- Check node availability: `docker node ls`

### ClickHouse not starting

**Symptom:** ClickHouse container exits or restarts repeatedly.

**Fix:**
- Check `ulimit -n` on the DB server is at least 262144
- Verify `fs.file-max` sysctl: `sysctl fs.file-max` (should be 2097152)
- Check ClickHouse logs: `docker logs <clickhouse-container>`

### PostgreSQL performance issues

**Symptom:** Slow queries, high CPU on database server.

**Fix:**
- Check shared_buffers: `docker exec <pg-container> psql -U postgres -c "SHOW shared_buffers;"`
- If using huge pages, verify: `sysctl vm.nr_hugepages`
- Monitor connections: `docker exec <pg-container> psql -U postgres -c "SELECT count(*) FROM pg_stat_activity;"`

### Redis warnings in logs

**Symptom:** Redis logs show "WARNING Memory overcommit must be enabled!"

**Fix:**
- Verify `vm.overcommit_memory=1` on the **DB server**: `sysctl vm.overcommit_memory`
- If not set, run: `sudo sysctl -w vm.overcommit_memory=1` and add to `/etc/sysctl.conf`

## File Reference

| File | Purpose |
|------|---------|
| `trigger-dbs-docker-compose.yml` | Database compose (postgres, redis, clickhouse, electric, minio) with exposed host ports |
| `trigger-dbs.env` | Database environment with shared secrets and tuning (8vCPU/32GB) |
| `trigger-webapp-docker-compose.yml` | Webapp **Stack** compose (trigger with replicas, registry) connecting to external DBs via `DB_HOST:port` |
| `trigger-webapp.env` | Webapp environment with shared secrets, domains, `DB_HOST`, Swarm deploy resource limits |
| `trigger-worker-docker-compose.yml` | Worker compose (supervisor, docker-proxy) -- deploy one per Dokploy remote worker server |
| `trigger-worker.env` | Worker environment with matching secrets and scaling settings |
| `server-setup-dbs.md` | Host kernel tuning + private-network setup for the dedicated database remote server |
| `server-setup-webapp.md` | Host tuning for webapp server (lighter, no DB tuning) |
| `server-setup-worker.md` | Host kernel tuning for worker remote server |
| `DEPLOY-GUIDE.md` | This guide |
