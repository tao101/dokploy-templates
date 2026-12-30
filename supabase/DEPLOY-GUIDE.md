# Deploying Supabase to Dokploy — Step-by-Step Guide

This guide walks you through deploying a self-hosted Supabase instance on Dokploy from start to finish. Everything is standalone — just paste the compose YAML and env vars into Dokploy, no extra files needed.

## Prerequisites

- A server with [Dokploy](https://dokploy.com) installed
- A domain (or subdomain) you control, e.g. `supabase.yourdomain.com`
- SSH access to your server (for verification commands)

## Choose Your Variant

| Variant | File | Best for |
|---------|------|----------|
| **Standard** | `supabase-docker-compose.yml` + `supabase.env` | Dev, staging, or small production on any server |
| **Optimized** | `optimized-supabase-docker-compose.yml` + `optimized-supabase.env` | Production on Hetzner or similar 16-core/64GB dedicated servers |

If unsure, start with **Standard**. You can switch later by replacing the compose and env files.

Already running an older version of these templates? Use [`UPGRADE-GUIDE.md`](UPGRADE-GUIDE.md) instead of this guide.

---

## Step 1: Generate Secrets

You need unique secrets for your deployment. Run these commands on any machine with `openssl`:

```bash
# Generate POSTGRES_PASSWORD (hex only: the / and + of base64 break the connection URIs)
openssl rand -hex 16

# Generate JWT_SECRET (40 chars)
openssl rand -hex 20

# Generate DASHBOARD_PASSWORD
openssl rand -base64 24

# Generate SECRET_KEY_BASE (64-char hex)
openssl rand -hex 32

# Generate VAULT_ENC_KEY (exactly 32 chars)
openssl rand -hex 16

# Generate PG_META_CRYPTO_KEY (32 chars)
openssl rand -hex 16

# Generate S3_PROTOCOL_ACCESS_KEY_ID and S3_PROTOCOL_ACCESS_KEY_SECRET (Storage S3 endpoint)
openssl rand -hex 16
openssl rand -hex 32

# Generate LOGFLARE_PUBLIC_ACCESS_TOKEN and LOGFLARE_PRIVATE_ACCESS_TOKEN (one value each)
openssl rand -hex 16

# Generate REALTIME_DB_ENC_KEY (exactly 16 hex chars — optimized variant only)
openssl rand -hex 8
```

Save all generated values somewhere safe. You'll paste them into env vars in Step 4.

### Generate JWT Keys (ANON_KEY and SERVICE_ROLE_KEY)

These are JWTs signed with your `JWT_SECRET`. Use the [Supabase JWT Generator](https://supabase.com/docs/guides/self-hosting/docker#generate-api-keys) or generate them manually:

**ANON_KEY payload:**
```json
{
  "iat": 1700000000,
  "exp": 1893456000,
  "role": "anon",
  "iss": "supabase"
}
```

**SERVICE_ROLE_KEY payload:**
```json
{
  "iat": 1700000000,
  "exp": 1893456000,
  "role": "service_role",
  "iss": "supabase"
}
```

Sign both with HS256 using your `JWT_SECRET`. You can use [jwt.io](https://jwt.io) to create them:
1. Set Algorithm to **HS256**
2. Edit the payload with the JSON above
3. Paste your `JWT_SECRET` into the "Verify Signature" secret field
4. Copy the encoded token

---

## Step 2: Create a Compose Project in Dokploy

1. Log into your Dokploy dashboard
2. Click **Create Project**
3. Give it a name (e.g. "Supabase")
4. Inside the project, click **Create Service** > **Compose**
5. Give the service a name (e.g. "supabase-stack")

---

## Step 3: Paste the Compose YAML

1. Open the compose service you just created
2. Go to the **Compose** tab (or the compose editor)
3. Copy the **entire contents** of your chosen compose file:
   - Standard: `supabase-docker-compose.yml`
   - Optimized: `optimized-supabase-docker-compose.yml`
4. Paste it into the Dokploy compose editor
5. Save (don't deploy yet)

---

## Step 4: Configure Environment Variables

1. Go to the **Environment** tab of your compose service
2. Copy the **entire contents** of your chosen env file:
   - Standard: `supabase.env`
   - Optimized: `optimized-supabase.env`
3. Paste it into the environment variables section
4. **Replace the following values** with your generated secrets:

### Required Changes

| Variable | What to set |
|----------|-------------|
| `CONTAINER_PREFIX` | A unique prefix for your containers (e.g. `myapp-supabase`). Dokploy may auto-generate this. |
| `POSTGRES_PASSWORD` | Your generated password |
| `JWT_SECRET` | Your generated JWT secret |
| `ANON_KEY` | Your generated anon JWT |
| `SERVICE_ROLE_KEY` | Your generated service_role JWT |
| `DASHBOARD_USERNAME` | Your own user name (not `admin` or `supabase`) |
| `DASHBOARD_PASSWORD` | Your generated password |
| `SECRET_KEY_BASE` | Your generated 64-char hex string |
| `VAULT_ENC_KEY` | Your generated 32-char string |
| `PG_META_CRYPTO_KEY` | Your generated 32-char string |
| `S3_PROTOCOL_ACCESS_KEY_ID` / `S3_PROTOCOL_ACCESS_KEY_SECRET` | Your generated hex strings |
| `LOGFLARE_PUBLIC_ACCESS_TOKEN` | Your generated token (Vector -> Logflare) |
| `LOGFLARE_PRIVATE_ACCESS_TOKEN` | Your generated token (Studio -> Logflare) |
| `POOLER_TENANT_ID` | A unique identifier like `myproject-prod` |

### Domain Variables (set now or update after Step 6)

| Variable | Example |
|----------|---------|
| `SUPABASE_HOST` | `supabase.yourdomain.com` |
| `SUPABASE_PUBLIC_URL` | `https://supabase.yourdomain.com` |
| `API_EXTERNAL_URL` | `https://supabase.yourdomain.com/auth/v1` (note the `/auth/v1` suffix) |
| `SITE_URL` | `https://yourapp.com` (your frontend app URL) |
| `ADDITIONAL_REDIRECT_URLS` | `https://yourapp.com/auth/callback` (exact URLs of your app; never the Supabase host or `localhost`) |

### Optimized Variant Only

If using the optimized variant, also review these (defaults are tuned for 16 vCPU / 64GB):

| Variable | Default | Purpose |
|----------|---------|---------|
| `PG_SHARED_BUFFERS` | `16GB` | 25% of RAM |
| `PG_EFFECTIVE_CACHE_SIZE` | `48GB` | 75% of RAM |
| `PG_MAX_CONNECTIONS` | `500` | Max direct PG connections |
| `POOLER_DEFAULT_POOL_SIZE` | `300` | Backend connections per tenant |
| `POOLER_MAX_CLIENT_CONN` | `2000` | Max client connections via Supavisor |
| `REALTIME_DB_ENC_KEY` | (must generate) | 16-char hex string |

5. Save the environment variables

---

## Step 5: Deploy

1. Click **Deploy** in Dokploy
2. Watch the logs — all 13 long-running containers need to start and pass health checks. Three one-shot jobs (`db-init`, `db-jwt-reset`, `functions-init`) run and exit with code 0; that is expected.
3. This typically takes 1-3 minutes for all services to become healthy
4. The startup order is: vector > db-init > db > db-jwt-reset / analytics > (auth, rest, meta, realtime, storage, imgproxy, kong, studio, supavisor, functions)

If any container keeps restarting, check its logs in the Dokploy UI. Common issues:
- **db**: Wrong `POSTGRES_PASSWORD` or corrupted data directory
- **analytics**: Missing or wrong `LOGFLARE_PUBLIC_ACCESS_TOKEN` / `LOGFLARE_PRIVATE_ACCESS_TOKEN`
- **kong**: Config syntax error (usually a quoting issue)
- **supavisor**: `POOLER_TENANT_ID` still set to `your-tenant-id`

---

## Step 6: Add a Domain

### 6a. Create DNS Record

Create an A record pointing your subdomain to your server's IP:

```
supabase.yourdomain.com  →  YOUR_SERVER_IP
```

### 6b. Add Domain in Dokploy

1. Go to your Supabase compose project in the Dokploy dashboard
2. Navigate to the **Domains** tab
3. Click **Add Domain**:
   - **Domain**: `supabase.yourdomain.com`
   - **Service**: Select the **Kong** service (container name ending in `-kong`)
   - **Port**: `8000`
   - **HTTPS**: Enable (Dokploy auto-provisions a Let's Encrypt certificate)
4. Save and wait for the certificate to provision

### 6c. Update Environment Variables

Update these env vars to match your domain, then **redeploy**:

```env
SUPABASE_HOST=supabase.yourdomain.com
API_EXTERNAL_URL=https://supabase.yourdomain.com/auth/v1
SUPABASE_PUBLIC_URL=https://supabase.yourdomain.com
SITE_URL=https://yourapp.com
ADDITIONAL_REDIRECT_URLS=https://yourapp.com/auth/callback
```

---

## Step 7: Verify

### Check all containers are healthy

SSH into your server and run:

```bash
docker ps --format "table {{.Names}}\t{{.Status}}" | grep supabase
```

All 13 long-running containers should show `(healthy)`. The `db-jwt-reset` job log should end with `OK: app.settings.jwt_secret is not stored in the database`.

### Test direct database access

Run these two on the server: the database ports are bound to `127.0.0.1` by default ([Database ports](README.md#database-ports)). Use the port numbers from your env (`POSTGRES_DIRECT_PORT`, `POOLER_PROXY_PORT_TRANSACTION`).

```bash
psql "postgresql://postgres:YOUR_PASSWORD@127.0.0.1:5435/postgres" \
  -c "SELECT version();"
```

### Test pooler (Supavisor)

```bash
psql "postgresql://postgres.YOUR_TENANT_ID:YOUR_PASSWORD@127.0.0.1:6544/postgres?pgbouncer=true" \
  -c "SELECT 1 AS pooler_ok;"
```

### Access Studio

Open `https://supabase.yourdomain.com` in your browser. Log in with your `DASHBOARD_USERNAME` and `DASHBOARD_PASSWORD`.

### Test the API

```bash
# The OpenAPI root (/rest/v1/) is service-role only; use a table path with the anon key
curl -s "https://supabase.yourdomain.com/rest/v1/your_table?select=*" \
  -H "apikey: YOUR_ANON_KEY" \
  -H "Authorization: Bearer YOUR_ANON_KEY"
```

---

## Connecting Your App

### Supabase JS Client

```javascript
import { createClient } from '@supabase/supabase-js'

const supabase = createClient(
  'https://supabase.yourdomain.com',
  'YOUR_ANON_KEY'
)
```

### Prisma (External — from outside Dokploy)

The database ports are not reachable from the network by default. `DB_HOST` below is `localhost` through an SSH tunnel, or this server's private network address when you set `DB_BIND_ADDRESS` to it. See [Database ports](README.md#database-ports) before opening them any further.

```env
# Transaction mode pooler (runtime queries)
DATABASE_URL="postgresql://postgres.YOUR_TENANT_ID:YOUR_PASSWORD@DB_HOST:6544/postgres?pgbouncer=true"

# Direct DB (migrations only)
DIRECT_URL="postgresql://postgres:YOUR_PASSWORD@DB_HOST:5435/postgres?sslmode=require"
```

### Prisma (Internal — from another Dokploy service)

Use container names instead of server IP:

```env
# Transaction mode pooler (runtime queries)
DATABASE_URL="postgresql://postgres.YOUR_TENANT_ID:YOUR_PASSWORD@CONTAINER_PREFIX-pooler:6543/postgres?pgbouncer=true"

# Direct DB (migrations only)
DIRECT_URL="postgresql://postgres:YOUR_PASSWORD@CONTAINER_PREFIX-db:5432/postgres"
```

Replace `CONTAINER_PREFIX` with your actual container prefix value. Both the app and Supabase must be on the `dokploy-network`.

### API Endpoints

All available through your domain:

| Endpoint | URL |
|----------|-----|
| REST API | `https://supabase.yourdomain.com/rest/v1/` |
| Auth | `https://supabase.yourdomain.com/auth/v1/` |
| Storage | `https://supabase.yourdomain.com/storage/v1/` |
| Realtime | `wss://supabase.yourdomain.com/realtime/v1/` |
| GraphQL | `https://supabase.yourdomain.com/graphql/v1` |

---

## Production Hardening

The compose already limits sign-in and code attempts at Kong, sandboxes active content served from Storage and refuses to deploy with blank secrets. Read [Security hardening](README.md#security-hardening) in the README for what that does and for the parts that are yours: redirect URLs, bucket rules, function grants, Studio access.

### Tell Kong about your app servers

If your application calls Auth from its own servers (SSR, server actions, workers), set their public addresses and have them pass the end user's address:

```env
# IPv4 addresses and IPv6 /64 prefixes, comma separated
SB_OWN_EGRESS_IPS=203.0.113.7,2001:db8:1:2::/64
```

Details: [Calls from your own servers](README.md#calls-from-your-own-servers-x-forwarded-client-ip).

### Use longer email codes when your app allows it

```env
MAILER_OTP_LENGTH=8     # 6 to 10; your code-entry screens must accept the length
MAILER_OTP_EXP=3600     # seconds a code or link stays valid
```

### Configure SMTP (required for email auth)

Replace the placeholder SMTP values in your env:

```env
SMTP_HOST=smtp.youremailprovider.com
SMTP_PORT=587
SMTP_USER=your-smtp-user
SMTP_PASS=your-smtp-password
SMTP_ADMIN_EMAIL=noreply@yourdomain.com
SMTP_SENDER_NAME=YourApp
```

### Lock down signups

```env
DISABLE_SIGNUP=true              # Block new registrations
ENABLE_EMAIL_AUTOCONFIRM=false   # Require email verification
ENABLE_PHONE_SIGNUP=false        # Turn on only with an SMS provider configured
ENABLE_PHONE_AUTOCONFIRM=false
```

### Kernel tuning (optimized variant, dedicated servers)

For production on dedicated servers, run [`../SERVER-SETUP.md`](../SERVER-SETUP.md) first for base server tuning (kernel params, Docker daemon, swap, firewall, NTP). Then see [`kernel-tuning-notes.md`](kernel-tuning-notes.md) for Supabase-specific post-deployment validation (PostgreSQL settings, connection budget, Supavisor, Realtime tenant limits).

---

## Troubleshooting

| Problem | Solution |
|---------|----------|
| Container keeps restarting | Check logs: in Dokploy UI or `docker logs CONTAINER_NAME --tail 100` |
| Studio can't connect | Verify `SUPABASE_PUBLIC_URL` matches your domain with correct scheme (http/https) |
| Pooler connection refused | Ensure `POOLER_TENANT_ID` is not still `your-tenant-id`; check supavisor logs |
| Auth emails not sending | Configure real SMTP credentials (defaults use a fake mail server) |
| "too many connections" | Check connection usage with `SELECT usename, count(*) FROM pg_stat_activity GROUP BY usename;` |
| PostgREST fails on startup | Ensure all schemas in `PGRST_DB_SCHEMAS` exist (`public,graphql_public`) |
| GraphQL says `pg_graphql extension is not enabled` | Run `create extension pg_graphql;` (not installed by default on fresh databases since PG image 17.6.1.136) |
| Upgrading an existing deployment | Follow [`UPGRADE-GUIDE.md`](UPGRADE-GUIDE.md) (backup, env changes, JWT secret cleanup, verification, rollback) |
| Kong startup error | Usually a config quoting issue — check kong logs for YAML parse errors |

For detailed configuration reference and architecture diagrams, see [`README.md`](README.md).
