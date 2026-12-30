# Self-Hosted Supabase on Dokploy

Standalone Docker Compose templates for deploying Supabase on [Dokploy](https://dokploy.com). All configuration files (Kong routes, Vector logging, SQL init scripts, Supavisor pooler config) are embedded inline via Docker Compose `configs` -- just paste the compose YAML and env vars into Dokploy and deploy.

## Files

| File | Description |
|------|-------------|
| `supabase-docker-compose.yml` | Standard Supabase deployment. Works on any server. |
| `supabase.env` | Environment variables for the standard deployment. |
| `optimized-supabase-docker-compose.yml` | Production-optimized for Hetzner CCX33 (8 vCPU, 32GB RAM, NVMe SSD). Adds PostgreSQL tuning, `shm_size`, Docker log rotation, explicit service pool sizes. |
| `optimized-supabase.env` | Environment variables for the optimized deployment. Includes PG tuning params, Supavisor pool sizing for 2000 connections, Realtime scaling, and service connection budgets. |
| `kernel-tuning-notes.md` | Optional host-level kernel tuning (sysctl, hugepages, swap). Includes a full post-deployment verification checklist. |
| `TEMPLATE-NOTES.md` | What each part of the compose and env files does. The files themselves carry almost no comments, see [Deploy size limit](#deploy-size-limit-spawn-e2big). |
| `utils/minify-compose.py` | Checks a compose + env pair against Dokploy's deploy size limit and strips comments from a customised compose. |
| `UPGRADE-GUIDE.md` | Step-by-step in-place upgrade of an existing deployment, including the JWT-secret-in-database fix, backups, verification and rollback. |

**Which variant to use:**
- **Standard** -- Development, staging, or small production on any server.
- **Optimized** -- Production on Hetzner CCX33 or similar 8-core/32GB dedicated servers with NVMe storage. Targets 800 pooled connections, 500 concurrent Realtime users, and 300-1000 queries/sec.

## Quick Start (Standard)

1. In Dokploy, create a new **Compose** project.
2. Paste the contents of `supabase-docker-compose.yml` into the compose editor.
3. Paste the contents of `supabase.env` into the environment variables section.
4. Update these env vars at minimum:
   - `POSTGRES_PASSWORD` -- Strong random password
   - `JWT_SECRET` -- Strong random secret (min 32 chars)
   - `ANON_KEY` / `SERVICE_ROLE_KEY` -- Generate new JWTs signed with your `JWT_SECRET`
   - `S3_PROTOCOL_ACCESS_KEY_ID` / `S3_PROTOCOL_ACCESS_KEY_SECRET` -- Random hex strings for the Storage S3 endpoint
   - `SUPABASE_HOST` -- Your domain (e.g., `supabase.example.com`)
   - `SUPABASE_PUBLIC_URL` -- Full URL with scheme (e.g., `https://supabase.example.com`)
   - `API_EXTERNAL_URL` -- `SUPABASE_PUBLIC_URL` plus the `/auth/v1` prefix (e.g., `https://supabase.example.com/auth/v1`)
   - `POOLER_TENANT_ID` -- Unique identifier for your tenant (e.g., `my-project-prod`)
5. Deploy. All 13 long-running containers should become healthy (the three `*-init` / `db-jwt-reset` jobs exit 0).

## Quick Start (Optimized for CCX33)

Same steps as above, but use `optimized-supabase-docker-compose.yml` and `optimized-supabase.env`.

Additional env vars to review:

| Variable | Default | Purpose |
|----------|---------|---------|
| `PG_SHARED_BUFFERS` | `6GB` | PostgreSQL shared memory (25% of RAM) |
| `PG_EFFECTIVE_CACHE_SIZE` | `18GB` | Planner hint for OS cache (75% of RAM) |
| `PG_MAX_CONNECTIONS` | `500` | Max direct PG connections |
| `POOLER_DEFAULT_POOL_SIZE` | `300` | Backend connections per Supavisor tenant |
| `POOLER_MAX_CLIENT_CONN` | `2000` | Max client connections through Supavisor |
| `RT_MAX_CONCURRENT_USERS` | `1000` | Realtime concurrent user ceiling |
| `PGRST_DB_POOL` | `15` | PostgREST connection pool |
| `GOTRUE_DB_POOL` | `15` | GoTrue (Auth) connection pool |

After deploying, optionally apply kernel tuning from [`kernel-tuning-notes.md`](kernel-tuning-notes.md).

## Adding a Domain (Studio + API Access)

After deploying, you need to add a domain to access Studio and the Supabase API.

### 1. DNS

Create an A record pointing to your server:

```
supabase.yourdomain.com  →  YOUR_SERVER_IP
```

### 2. Add domain in Dokploy

1. Go to your Supabase compose project in the Dokploy dashboard.
2. Navigate to the **Domains** tab.
3. Add a new domain:
   - **Domain**: `supabase.yourdomain.com`
   - **Service**: select the **Kong** service (container name ending in `-kong`)
   - **Port**: `8000`
   - **HTTPS**: Enable (Dokploy auto-provisions a Let's Encrypt certificate)
4. Save and wait for the certificate to provision.

### 3. Update env vars to match the domain

Update these environment variables in Dokploy, then redeploy:

```env
SUPABASE_HOST=supabase.yourdomain.com
API_EXTERNAL_URL=https://supabase.yourdomain.com/auth/v1
SUPABASE_PUBLIC_URL=https://supabase.yourdomain.com
ADDITIONAL_REDIRECT_URLS=https://yourapp.com/auth/callback
```

Once DNS propagates and the certificate is ready, access Studio at `https://supabase.yourdomain.com` (login with `DASHBOARD_USERNAME` / `DASHBOARD_PASSWORD`).

All Supabase APIs are also available through this domain (e.g., `https://supabase.yourdomain.com/rest/v1/`, `/auth/v1/`, `/storage/v1/`, `/realtime/v1/`).

## Security: Env Vars You Must Change

The `.env` files ship with blank secrets. **Fill in every one before deploying**: the deploy fails while one of them is blank.

| Variable | What to do |
|----------|------------|
| `POSTGRES_PASSWORD` | Generate a strong random password (32+ chars). Used by all internal services to connect to PostgreSQL. |
| `JWT_SECRET` | Generate a strong random secret (32+ chars). Used to sign and verify all JWTs. |
| `ANON_KEY` | Generate a new JWT with `role: anon`, signed with your new `JWT_SECRET`. See [Supabase JWT generator](https://supabase.com/docs/guides/self-hosting/docker#generate-api-keys). |
| `SERVICE_ROLE_KEY` | Generate a new JWT with `role: service_role`, signed with your new `JWT_SECRET`. **This key bypasses RLS** -- never expose it client-side. |
| `DASHBOARD_USERNAME` | Your own user name, not `admin` or `supabase`. |
| `DASHBOARD_PASSWORD` | Generate a strong random password. This protects access to Supabase Studio. |
| `SECRET_KEY_BASE` | Generate a random 64-char hex string. Used by Supavisor for encryption. |
| `VAULT_ENC_KEY` | Generate a random 32-char string. Used for Vault encryption. |
| `PG_META_CRYPTO_KEY` | Generate a random 32-char string. Used by Studio and Meta for metadata encryption. |
| `S3_PROTOCOL_ACCESS_KEY_ID` / `S3_PROTOCOL_ACCESS_KEY_SECRET` | Generate random hex strings (`openssl rand -hex 16` / `-hex 32`). Credentials for the S3-compatible endpoint at `/storage/v1/s3`. |
| `LOGFLARE_PUBLIC_ACCESS_TOKEN` | Generate a random string. Used by Vector to ship logs into Logflare. |
| `LOGFLARE_PRIVATE_ACCESS_TOKEN` | Generate a random string. Used by Studio for the Logs UI. |
| `POOLER_TENANT_ID` | A unique identifier (e.g., `myproject-prod`). |
| `REALTIME_DB_ENC_KEY` | Generate a random **16-char** hex string. Must be exactly 16 bytes (AES-128). Used by Realtime for encryption. |

**Also update for production:**

| Variable | What to do |
|----------|------------|
| `SITE_URL` | Your application URL (e.g., `https://myapp.com`), never the Supabase host. Used for auth redirects. |
| `ADDITIONAL_REDIRECT_URLS` | Comma-separated exact redirect URLs of your app. No Supabase host, no `localhost`, no wildcard hosts. See [Security hardening](#security-hardening). |
| `SMTP_*` | Your SMTP provider's credentials. Auth mail is not sent until they are set. |
| `ENABLE_EMAIL_AUTOCONFIRM` | Set to `false` for production (requires email verification). |
| `DISABLE_SIGNUP` | Set to `true` if you want to restrict new user registration. |
| `SB_OWN_EGRESS_IPS` | Public egress addresses of your app servers that call Auth. See [Security hardening](#calls-from-your-own-servers-x-forwarded-client-ip). |
| `MAILER_OTP_LENGTH` | 6 by default. Raise to 8 to 10 once your sign-in screens accept longer codes. |

You can generate random secrets with:

```bash
# 32-char random string (hex, so it is safe in POSTGRES_PASSWORD and connection URIs)
openssl rand -hex 16

# 64-char random hex string
openssl rand -hex 32
```

### The JWT secret is never stored in the database

Older versions of these templates (and of the upstream Supabase compose) wrote
`JWT_SECRET` into Postgres twice: as the database setting
`app.settings.jwt_secret` (via the `99-jwt.sql` init script) and again on every
PostgREST request through `PGRST_APP_SETTINGS_JWT_SECRET`. Any database role,
including `anon` from inside a SQL function called over the REST API, could read
it with `select current_setting('app.settings.jwt_secret')` and mint its own
`service_role` tokens. This is [supabase/supabase#43513](https://github.com/supabase/supabase/issues/43513),
fixed upstream in [#45003](https://github.com/supabase/supabase/pull/45003).

Both templates now:

- only store the non-secret `app.settings.jwt_exp` at init time,
- do not set `PGRST_APP_SETTINGS_JWT_SECRET` on PostgREST,
- run a one-shot `db-jwt-reset` container on every deploy that executes
  `ALTER DATABASE postgres RESET "app.settings.jwt_secret"` (a no-op once the
  setting is gone), so existing databases are cleaned up by simply redeploying.

If you have SQL functions that read `current_setting('app.settings.jwt_secret')`,
move the secret into [Supabase Vault](https://supabase.com/docs/guides/database/vault)
(`select vault.create_secret('<secret>', 'jwt_secret')` and read it back from
`vault.decrypted_secrets` inside a `security definer` function that only
privileged roles can execute).

## Security hardening

The compose ships with protections that upstream self-hosted Supabase leaves to you. This section says what they do, what they cost, and what stays your job.

### What Kong enforces

One global Kong plugin (`pre-function` in `kong_config`) runs on every request.

**Client address.** Kong works out who is calling and passes it to Auth in `X-Sb-Client-Ip`; a header of that name sent by a client is removed first. `GOTRUE_RATE_LIMIT_HEADER` points GoTrue at it, which is what switches GoTrue's own per-address limits on (without a header GoTrue v2.199 limits nothing by address).

- Traefik overwrites `X-Real-IP` with the peer it saw; Kong trusts that header only from private ranges.
- `CF-Connecting-IP` is believed only when the peer is in `KONG_TRUSTED_IPS`, which holds the private ranges and Cloudflare's published ranges. A request sent straight to your server cannot pick its own address this way.
- IPv6 callers are counted per `/64`, since one subscriber owns a whole `/64`.

**Attempt limits on Auth.** Counted in Kong's memory; over the limit the answer is `429` with `error_code: over_request_rate_limit`.

| Variable | Default | Applies to |
|----------|---------|------------|
| `SB_RL_VERIFY_PER_IP_10M` | 30 | `/auth/v1/verify` calls per address in 10 minutes (CORS preflights are not counted) |
| `SB_RL_VERIFY_PER_ACCOUNT_10M` | 10 | Code verifications per email or phone in 10 minutes |
| `SB_RL_VERIFY_FAILED_GLOBAL_1H` | 300 | Failed token-hash verifications in one hour, whole instance |
| `SB_RL_SIGNIN_PER_IP_1M` | 150 | `/auth/v1/token` calls per address in one minute (token refresh is not counted) |
| `SB_RL_PASSWORD_PER_ACCOUNT_10M` | 100 | Password sign-ins per email or phone in 10 minutes |
| `SB_RL_OTP_PER_ACCOUNT_1H` | 10 | `/otp`, `/recover`, `/resend`, `/magiclink` per email or phone in one hour |

Accounts are compared without case, spaces or `+`. On these endpoints a JSON body that cannot be decoded, that repeats a field in different letter case, or whose email or phone is present but not a string (`null` included) is refused with `400`: it would otherwise slip past the per-account counters. A `/token` request whose query string has more than 100 arguments or repeats `grant_type` is refused with `400` too. Kong reads Auth bodies up to 1 MB (`KONG_NGINX_HTTP_CLIENT_BODY_BUFFER_SIZE`); a larger one is refused with `413` and `error_code: request_too_large`.

**Storage responses.** Every `/storage/v1` response gets `X-Content-Type-Options: nosniff`. Unless the content type is passive (`image/*`, `video/*`, `audio/*`, `font/*`, `application/pdf`, `application/json`, never a type ending in `+xml` such as `image/svg+xml`), it also gets `Content-Security-Policy: sandbox; script-src 'none'; object-src 'none'; base-uri 'none'`. An uploaded HTML or SVG file opened from your API host can then no longer run script in that origin. SVGs in `<img>` tags still render. Hosting a website out of a storage bucket stops working; serve sites from somewhere else.

**One code, one session.** GoTrue v2.199 and v2.200 let simultaneous checks of the same email code or link all succeed, so one code could open several sessions at once. Kong lets the first `/auth/v1/verify` of a code or token hash through and refuses repeats of it for 10 seconds with `403` and `error_code: otp_expired`, the answer Auth gives for a used code. A wrong code is a different code and is not affected.

**OAuth client tokens stay with their client.** When the OAuth server is on (`GOTRUE_OAUTH_SERVER_ENABLED`), Auth signs the tokens it issues to third-party clients like any session token, so PostgREST, Storage, GraphQL, Realtime and Edge Functions would accept them as the user, whatever scope the user approved. Kong refuses any token with a `client_id` claim in the `Authorization` or `apikey` header with `403` and `error_code: oauth_client_token_not_allowed`, except on `/auth/v1/oauth/*`, `/auth/v1/logout` and reads of `/auth/v1/user` (which a resource server uses to validate the token). Ordinary sign-in tokens carry no `client_id` and are not affected. Your app's own sign-in check should refuse such tokens too, so a client token cannot act as a web session.

Realtime is not covered: it reads the access token from the websocket messages, which Kong never sees. With the OAuth server on, refuse client tokens in the database, where Realtime authorises: in the `SELECT` policy on `realtime.messages` for private channels, and with a restrictive `SELECT` policy such as `USING (coalesce(auth.jwt() ->> 'client_id', '') = '')` on every table in the `supabase_realtime` publication.

### Trade-offs

- **An account can be locked out of code verification for 10 minutes.** Anyone who knows a user's email can use up that user's 10 attempts. That is the price of a 6-digit code not being guessable: at 10 tries per 10 minutes an attacker gets 60 guesses out of 1,000,000 during the hour a code lives.
- **The global cap can block email links for everyone.** A token hash is derived from the email and the code, so someone who knows an email can compute all possible hashes and try them on `/verify?token_hash=...`, a request that names no account. The only place left to stop this is a cap on failed token-hash verifications for the whole instance. Once it is reached, token-hash verification is refused for everyone until the hour ends, legitimate email links included. The per-address limit means an attacker needs several addresses to get there.
- **Longer codes are the real fix.** `MAILER_OTP_LENGTH` accepts 6 to 10. At 8 to 10 digits guessing stops being practical and the caps become a backstop. Raise it as soon as your sign-in screens accept longer codes, then raise `SB_RL_VERIFY_FAILED_GLOBAL_1H`. `MAILER_OTP_EXP` (default 3600 seconds) is how long a code or link is valid; do not lengthen it while codes are 6 digits.
- **Counters are in memory.** They reset when Kong restarts and windows are fixed (a burst across a window boundary can reach twice the limit).

### Calls from your own servers: `x-forwarded-client-ip`

When your app server (SSR, server actions, workers) calls Auth for a user, Kong sees the server's address, and all your users would share one per-address bucket. So:

1. List the public egress addresses of your servers in `SB_OWN_EGRESS_IPS`: IPv4 addresses and IPv6 `/64` prefixes in any valid notation (`2001:db8::/64` works), comma separated with or without spaces, for example `203.0.113.7, 2001:db8:1:2::/64`. Callers on the Docker network count as your own servers without being listed.
2. Requests from those addresses get **no per-address limit** unless they carry the end user's address in the `x-forwarded-client-ip` header. Send it on every Auth call made on behalf of a user:

   ```ts
   createClient(url, anonKey, { global: { headers: { 'x-forwarded-client-ip': clientIp } } })
   ```

3. Take `clientIp` from what your own proxy reports (`CF-Connecting-IP` behind Cloudflare, otherwise the address your reverse proxy sets), never from a value the browser controls.

From any other caller the header is ignored, and it is never forwarded to Auth. Per-account limits apply to your servers like to everyone else.

### Keeping the Cloudflare ranges current

`KONG_TRUSTED_IPS` on the `kong` service is a fixed list: loopback, the private ranges, and the ranges from <https://www.cloudflare.com/ips/>. Cloudflare changes them rarely. When it does, update the list and redeploy. A missing range means callers arriving through it are all counted as one address (limits trip early); a wrong extra range would let that network choose its own address. Do not add anything else to this list, and if you do not use Cloudflare you can cut it down to the private ranges.

### Editing `kong_config`

Compose does not recreate the Kong container when only the embedded config text changes, so an edit can be deployed and silently not applied. Change `SB_KONG_CONFIG_REV` on the `kong` service (any new value) whenever you touch `kong_config` or `kong_entrypoint`.

### Auth settings

| Setting | Default here | Why |
|---------|--------------|-----|
| `SITE_URL`, `ADDITIONAL_REDIRECT_URLS` | your app, exact URLs | Auth redirects users, with their tokens, to any URL on this list. Never list the Supabase host itself, `localhost`, or a wildcard host in production: a page an attacker can put on a listed origin (a file in a public bucket, a local port) receives the session. |
| `SB_TOKEN_REDIRECT_FALLBACK` | `SITE_URL` | Where Kong sends an auth redirect to a non-http(s) URL (a mobile app scheme) that would carry tokens. Any app can register a scheme. Mobile apps must use PKCE: their `?code=` links pass unchanged. |
| `ENABLE_PHONE_SIGNUP`, `ENABLE_PHONE_AUTOCONFIRM` | `false` | Phone sign-up without an SMS provider, with autoconfirm, creates confirmed accounts for anyone. Turn on only with a provider configured. |
| `FUNCTIONS_VERIFY_JWT` | `true` | With `false` every edge function is public. A function that must be called without a JWT (a webhook) needs its own check of a shared secret or signature. |
| `ENABLE_EMAIL_AUTOCONFIRM` | `false` | Keep it off: with it on, anyone can register an address they do not own. |
| Secrets | required | The deploy fails when a secret in the env file is blank, instead of starting with an empty password. |

### Storage buckets

- Give every bucket `allowed_mime_types` and a `file_size_limit`. Do not allow `image/svg+xml`, `text/html`, `application/xhtml+xml` or XML types in a public bucket.
- A public bucket needs no `SELECT` policy on `storage.objects` to serve files by URL. A `SELECT` policy for `anon` on a public bucket lets anyone list every file in it.

### Database grants

Supabase's default privileges give `anon` and `authenticated` `EXECUTE` on every new function in `public`, so a function is callable through `/rest/v1/rpc/` the moment it is created. For each function that is not meant to be called by clients, revoke by name:

```sql
revoke execute on function public.my_function(uuid) from public, anon, authenticated;
grant execute on function public.my_function(uuid) to service_role;
```

List what `anon` can call today:

```sql
select p.oid::regprocedure
from pg_proc p join pg_namespace n on n.oid = p.pronamespace
where n.nspname = 'public' and has_function_privilege('anon', p.oid, 'execute');
```

The same goes for tables: row level security on every table in an exposed schema, and no grants to `anon` beyond what the app needs.

### Studio

Studio can do anything to the project. It is served through Kong's catch-all route behind basic-auth (`DASHBOARD_USERNAME` / `DASHBOARD_PASSWORD`): use a long random password and a user name that is not `admin` or `supabase`. If you do not need Studio from the internet, remove the `dashboard` service from `kong_config` (and change `SB_KONG_CONFIG_REV`); reach it through an SSH tunnel to the Studio container instead.

## Configuration Reference

### Secrets (must change before production)

| Variable | Description |
|----------|-------------|
| `POSTGRES_PASSWORD` | PostgreSQL superuser password |
| `JWT_SECRET` | JWT signing secret (min 32 chars) |
| `ANON_KEY` | Anonymous role JWT (generate with your JWT_SECRET) |
| `SERVICE_ROLE_KEY` | Service role JWT (generate with your JWT_SECRET) |
| `DASHBOARD_USERNAME` / `DASHBOARD_PASSWORD` | Supabase Studio login |
| `SECRET_KEY_BASE` | Supavisor encryption key |
| `VAULT_ENC_KEY` | Vault encryption key |
| `PG_META_CRYPTO_KEY` | Metadata encryption key (min 32 chars) |

### Domain and URLs

| Variable | Example | Description |
|----------|---------|-------------|
| `SUPABASE_HOST` | `supabase.example.com` | Hostname for Traefik routing |
| `API_EXTERNAL_URL` | `https://supabase.example.com/auth/v1` | Public URL of the Auth service, including `/auth/v1`. Used as the JWT `iss` claim and for OAuth callback URLs. |
| `SUPABASE_PUBLIC_URL` | `https://supabase.example.com` | Public API / Studio URL |
| `SITE_URL` | `https://myapp.com` | Your application URL (for auth redirects) |
| `ADDITIONAL_REDIRECT_URLS` | `https://myapp.com/auth/callback` | Comma-separated allowed redirect URLs of your app (exact URLs) |

### SMTP (required for email auth)

| Variable | Description |
|----------|-------------|
| `SMTP_HOST` | SMTP server hostname |
| `SMTP_PORT` | SMTP port (587 for TLS) |
| `SMTP_USER` | SMTP username |
| `SMTP_PASS` | SMTP password |
| `SMTP_ADMIN_EMAIL` | Sender email address |
| `SMTP_SENDER_NAME` | Display name for emails |

### Connection Pooling (Supavisor)

| Variable | Standard | Optimized | Description |
|----------|----------|-----------|-------------|
| `POOLER_DEFAULT_POOL_SIZE` | `20` | `300` | Backend PG connections per tenant |
| `POOLER_MAX_CLIENT_CONN` | `100` | `2000` | Max client connections |
| `POOLER_TENANT_ID` | `my-supabase` | `my-supabase` | Unique tenant identifier |
| `POOLER_SESSION_PORT` | `5434` | `5433` | Session mode host port |
| `POOLER_PROXY_PORT_TRANSACTION` | `6546` | `6544` | Transaction mode host port |
| `POSTGRES_DIRECT_PORT` | `48215` | `5435` | Direct DB host port (migrations) |
| `DB_BIND_ADDRESS` | `127.0.0.1` | `127.0.0.1` | Address the three host ports are published on. See [Database ports](#database-ports). |

### Logging

| Variable | Default | Description |
|----------|---------|-------------|
| `LOGFLARE_PUBLIC_ACCESS_TOKEN` | (generated) | Used by Vector and services to send logs |
| `LOGFLARE_PRIVATE_ACCESS_TOKEN` | (generated) | Used by Studio for analytics queries |
| `LOG_MAX_SIZE` | `10m` | Docker log file max size (optimized only) |
| `LOG_MAX_FILE` | `3` | Docker log file count (optimized only) |

## Architecture

### Services (13 long-running containers + 3 one-shot init jobs)

Image versions track the upstream self-hosted release
[v0.8.7 (2026-12-21)](https://github.com/supabase/supabase/blob/master/docker/CHANGELOG.md).

| Service | Image | Role |
|---------|-------|------|
| **db** | `supabase/postgres:17.12.0.002` | PostgreSQL 17 database |
| **kong** | `kong/kong:3.9.5` | API gateway / reverse proxy |
| **auth** | `supabase/gotrue:v2.200.0` | Authentication (GoTrue) |
| **rest** | `postgrest/postgrest:v14.18` | RESTful API (PostgREST) |
| **realtime** | `supabase/realtime:v2.190.20` | WebSocket subscriptions |
| **storage** | `supabase/storage-api:v1.112.8` | File storage API |
| **imgproxy** | `ghcr.io/imgproxy/imgproxy:v4.0.25` | Image transformation |
| **meta** | `supabase/postgres-meta:v1.1.1` | Database metadata API |
| **studio** | `supabase/studio:2026.12.21-sha-0ceff90` | Dashboard UI |
| **analytics** | `supabase/logflare:1.56.0` | Log analytics |
| **vector** | `timberio/vector:0.62.0-alpine` | Log collection |
| **functions** | `supabase/edge-runtime:v1.82.0` | Deno Edge Functions |
| **supavisor** | `supabase/supavisor:2.10.6` | Connection pooler |

One-shot jobs that run on every deploy and exit: **db-init** (copies Postgres
config + generates the self-signed TLS cert on first run), **db-jwt-reset**
(removes `app.settings.jwt_secret` from existing databases) and
**functions-init** (seeds the edge functions folder on first run).

### Connection Flow

```
Client App (Prisma, Supabase JS, etc.)
  │
  ├─ API requests ──→ Kong (:8000) ──→ auth / rest / storage / realtime / meta / functions
  │
  ├─ Pooled DB ────→ Supavisor (:6543 transaction mode) ──→ PostgreSQL (:5432)
  │                  (800 clients → 60 backend connections)
  │
  └─ Direct DB ────→ PostgreSQL (:5432, or the published port through a tunnel)
                     (for migrations only)
```

### Connection Budget (Optimized, max_connections=500)

| Consumer | Connections |
|----------|-------------|
| Supavisor pool | ~300 |
| PostgREST | ~15 |
| GoTrue (Auth) | ~15 |
| Realtime | 10-30 |
| Other services | 10-30 |
| **Headroom** | **~110** |

### Port Mapping

| Port | Service | Protocol |
|------|---------|----------|
| `8000` | Kong (HTTP API) | HTTP |
| `8443` | Kong (HTTPS API) | HTTPS |
| `3000` | Studio (Dashboard) | HTTP |
| `POOLER_SESSION_PORT` | Supavisor (session mode) | PostgreSQL, published on `DB_BIND_ADDRESS` |
| `POOLER_PROXY_PORT_TRANSACTION` | Supavisor (transaction mode) | PostgreSQL, published on `DB_BIND_ADDRESS` |
| `POSTGRES_DIRECT_PORT` | PostgreSQL (direct access) | PostgreSQL, published on `DB_BIND_ADDRESS` |

Kong and Studio are not published on the host; Traefik reaches Kong on the Docker network.

### Database ports

The three database ports are published on `DB_BIND_ADDRESS`, which defaults to `127.0.0.1`: reachable from the server itself, not from the network. A Postgres port open to the internet gets password-guessing traffic within minutes, and a host firewall does not help, because Docker publishes ports ahead of `ufw` rules.

How to connect:

| From | Use |
|------|-----|
| Another service on the same Dokploy server | The Docker network, no published port: `<prefix>-db:5432` (direct) and `<prefix>-pooler:6543` (transaction mode) or `:5432` (session mode). The service must be on `dokploy-network`. |
| Your laptop (migrations, psql, a GUI) | An SSH tunnel: `ssh -N -L 5435:127.0.0.1:<POSTGRES_DIRECT_PORT> root@<server>`, then connect to `localhost:5435`. |
| Another server | Set `DB_BIND_ADDRESS` to this server's private network address (Hetzner private network, WireGuard, Tailscale) and connect to that address. |

Setting `DB_BIND_ADDRESS=0.0.0.0` publishes the ports on every interface. Do that only together with a firewall outside the server (for example a Hetzner Cloud Firewall) that allows the ports from named source addresses only, and connect with `sslmode=require`.

Whenever the ports are reachable from other machines, also install the database jail from [`utils/fail2ban`](utils/fail2ban/README.md). It bans an address after 3 wrong logins on the Postgres or Supavisor ports, which the password alone does not.

## Kernel Tuning (Optional)

For production on dedicated servers, host-level kernel optimizations can further improve performance. See [`kernel-tuning-notes.md`](kernel-tuning-notes.md) for:

- **sysctl settings** -- `vm.swappiness`, `vm.overcommit_memory`, `net.core.somaxconn`, `fs.file-max`
- **Huge pages** -- Pre-allocate for PostgreSQL shared_buffers
- **Swap** -- Recommended to disable on dedicated DB servers

These are optional. The compose files work without them.

## Post-Deployment Verification

After deploying, verify your setup works correctly. See [`kernel-tuning-notes.md`](kernel-tuning-notes.md) for the full checklist with SQL queries, including:

1. All 13 long-running containers healthy
2. PostgreSQL tuning parameters applied correctly
3. Connection usage within budget
4. Supavisor pooler accepting connections
5. Realtime tenant limits configured
6. Prisma connection strings (external and Dokploy-internal)

Quick smoke test:

```bash
# Check all containers are healthy
docker compose ps

# On the server (the ports are bound to 127.0.0.1 by default): PostgreSQL version
psql "postgresql://postgres:YOUR_PASSWORD@127.0.0.1:POSTGRES_DIRECT_PORT/postgres" -c "SELECT version();"

# Test pooler
psql "postgresql://postgres.YOUR_TENANT:YOUR_PASSWORD@127.0.0.1:POOLER_PROXY_PORT_TRANSACTION/postgres?pgbouncer=true" -c "SELECT 1;"
```

## PostgreSQL 17 Upgrade Notes

These templates use PostgreSQL 17 (`supabase/postgres:17.12.0.002`). Moving between 17.x image versions (for example 17.6.1.136 to 17.12.0.002) is a minor upgrade: the data directory is reused as it is.

### New deployments

Just deploy as-is. PG17 initializes a fresh data directory.

### Upgrading from PG15

PG15 and PG17 data formats are **incompatible**. You cannot just change the image tag.

**Option 1: pg_dump/restore** (simplest for small databases)

```bash
# Dump from PG15
pg_dump -Fc "postgresql://postgres:PASSWORD@SERVER:5435/postgres" > backup.dump

# Remove old data directory
rm -rf /path/to/pgdata

# Start PG17 container (fresh init)
# Restore
pg_restore -d "postgresql://postgres:PASSWORD@SERVER:5435/postgres" backup.dump
```

**Option 2: pg_upgrade** (faster for large databases)

Requires both PG15 and PG17 binaries. See [Supabase upgrade docs](https://supabase.com/docs/guides/platform/upgrading).

### PG17 breaking changes

- **Authentication**: Supabase prefers `scram-sha-256` over `md5`. Custom roles may need password reset.
- **Logical replication**: Slots are NOT preserved during major version upgrades.
- **Expression indexes**: May need explicit `search_path` on referenced functions.
- **pg_graphql is not installed on fresh databases** (upstream change since `17.6.1.136`). `/graphql/v1` answers `pg_graphql extension is not enabled` until you run `create extension pg_graphql;`. Databases that already have it keep it.

## Upgrading an existing deployment

Deployments created from an older version of these templates can be upgraded in
place: paste the new compose file, update the env vars listed below, and
redeploy. The Postgres image stays on major version 17, so the data
directory is reused as-is. **[`UPGRADE-GUIDE.md`](UPGRADE-GUIDE.md) walks through
this step by step**, with backups, verification, optional JWT secret rotation and
rollback; the table below is the summary.

| Change | What to do |
|--------|------------|
| JWT secret removed from the database | Nothing. The `db-jwt-reset` job runs on deploy and resets `app.settings.jwt_secret`. Check its log for `OK: app.settings.jwt_secret is not stored in the database`. If you prefer to do it by hand: `docker exec <prefix>-db psql -U supabase_admin -d postgres -c 'ALTER DATABASE postgres RESET "app.settings.jwt_secret"'`. |
| `API_EXTERNAL_URL` now ends with `/auth/v1` | Append `/auth/v1` to the existing value, unless it already ends with it. New tokens get this value as their `iss` claim, so update any client that validates `iss`, and update OAuth provider callback URLs if you use social login. |
| Studio and postgres-meta connect as `postgres` (was `supabase_admin`) | Objects created from Studio before the upgrade are owned by `supabase_admin`, and `postgres` cannot alter them. Either run the SQL below once, or set `STUDIO_DB_USER=supabase_admin` to keep the old behaviour. |
| `PGRST_DB_SCHEMAS` default is `public,graphql_public` | `storage` is a protected schema and is no longer exposed over REST by upstream. Add it back only if your app queries `storage.objects` through the REST API. |
| `IMGPROXY_ENABLE_WEBP_DETECTION` renamed | Use `IMGPROXY_AUTO_WEBP=true`. |
| `LOGFLARE_LOGGER_BACKEND_API_KEY` removed | Only `LOGFLARE_PUBLIC_ACCESS_TOKEN` and `LOGFLARE_PRIVATE_ACCESS_TOKEN` are used now. |
| New required `S3_PROTOCOL_ACCESS_KEY_ID` / `S3_PROTOCOL_ACCESS_KEY_SECRET` | Generate them; they protect the S3-compatible endpoint at `/storage/v1/s3`. |
| Kong: `/rest/v1/` OpenAPI root is service-role only, Realtime `/api/tenants` and `/api/openapi` are blocked | Upstream security hardening. Normal `/rest/v1/<table>` and Realtime websocket access are unaffected. |
| Realtime v2.177 | Nothing: the compose now starts Realtime through its own entrypoint with a random Erlang cookie per start, and replaces `DNS_NODES` with `GEN_RPC_SOCKET_IP` / `CLUSTER_STRATEGIES` (single node). Realtime runs its tenant migrations on first start. |
| imgproxy v4 (`ghcr.io/imgproxy/imgproxy`, was `darthsim/imgproxy` v3) | Nothing for the default setup. The compose sets `IMGPROXY_MAX_SRC_FILE_SIZE` (50 MB) and `IMGPROXY_MAX_ANIMATION_FRAMES` (150). If you added your own `IMGPROXY_*` variables, check them against the imgproxy v4 documentation. |
| Vector 0.62 | Nothing: the compose sets `VECTOR_DANGEROUSLY_ALLOW_ENV_VAR_INTERPOLATION=true`, which newer Vector needs to keep reading `${LOGFLARE_PUBLIC_ACCESS_TOKEN}` in the embedded config. |
| Edge functions main worker | `functions-init` only seeds files that do not exist. To pick up the new upstream worker (hybrid HS256/ES256 verification, `deno.jsonc` import map), delete `files/volumes/functions/main/index.ts` before redeploying. |

Reassign Studio-created objects in `public` to `postgres` (adapted from upstream
`utils/reassign-owner.sh`, run once as `supabase_admin`):

```sql
DO $$
DECLARE rec record;
BEGIN
  FOR rec IN SELECT c.relname FROM pg_class c
    WHERE c.relnamespace = 'public'::regnamespace AND c.relowner = 'supabase_admin'::regrole
      AND c.relkind IN ('r','v','S','m','p')
      AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid='pg_class'::regclass AND d.objid=c.oid AND d.deptype='e')
  LOOP EXECUTE format('ALTER TABLE public.%I OWNER TO postgres', rec.relname); END LOOP;
  FOR rec IN SELECT p.proname, pg_get_function_identity_arguments(p.oid) AS args FROM pg_proc p
    WHERE p.pronamespace = 'public'::regnamespace AND p.proowner = 'supabase_admin'::regrole
      AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid='pg_proc'::regclass AND d.objid=p.oid AND d.deptype='e')
  LOOP EXECUTE format('ALTER ROUTINE public.%I(%s) OWNER TO postgres', rec.proname, rec.args); END LOOP;
  FOR rec IN SELECT t.typname FROM pg_type t
    WHERE t.typnamespace = 'public'::regnamespace AND t.typowner = 'supabase_admin'::regrole AND t.typrelid = 0
      AND NOT EXISTS (SELECT 1 FROM pg_type el WHERE el.oid = t.typelem AND el.typarray = t.oid)
      AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid='pg_type'::regclass AND d.objid=t.oid AND d.deptype='e')
  LOOP EXECUTE format('ALTER TYPE public.%I OWNER TO postgres', rec.typname); END LOOP;
END $$;
```

Custom schemas need the same treatment by hand. Verify with `select current_user;`
in the Studio SQL editor, which should return `postgres`.

## Deploy size limit (`spawn E2BIG`)

Dokploy sends the compose file and the env file to the server in one command, base64-encoded. On the server that runs the Dokploy panel itself, that command is a single process argument and Linux caps it at 131072 bytes. Past that, the deployment fails with `spawn E2BIG` in the Dokploy log before any container is touched. On a remote server the env file does not count, but Dokploy's own copy of the compose (about 7 KB larger, with its Traefik labels and networks) goes into one command of the same size limit; past it the deploy fails with `/bin/bash: Argument list too long`. Keep the compose under about 83 KB there. `utils/minify-compose.py --target remote` checks it.

This compose embeds all of its config files, so it is close to the limit by nature. That is why the compose and env files have almost no comments (they are in [`TEMPLATE-NOTES.md`](TEMPLATE-NOTES.md)). Keep `base64(compose) + base64(env)` under 118000 bytes:

```bash
# report the size of a compose + env pair
python3 utils/minify-compose.py supabase-docker-compose.yml --env supabase.env

# strip comment-only lines from a compose you customised
python3 utils/minify-compose.py my-compose.yml --env my.env -o my-compose.min.yml
```

The script only removes comment lines (YAML, and the comments inside the embedded kong.yml, shell, SQL, Lua and TypeScript). Long env values count too: keep notes out of the env editor.

## Troubleshooting

### Containers keep restarting

Check logs for the failing container:

```bash
docker compose logs <service-name> --tail 100
```

Common causes:
- **db**: Wrong `POSTGRES_PASSWORD` or corrupted data directory
- **analytics**: Token errors -- ensure `LOGFLARE_PUBLIC_ACCESS_TOKEN` and `LOGFLARE_PRIVATE_ACCESS_TOKEN` are set
- **meta**: Missing `PG_META_CRYPTO_KEY`
- **kong**: Config syntax error in inline kong.yml

### Studio can't connect

- Verify `SUPABASE_PUBLIC_URL` matches your actual domain with correct scheme (http/https)
- Check Kong is healthy and routing correctly
- Ensure `PG_META_CRYPTO_KEY` is set in the env

### Pooler connection refused

- Verify `POOLER_TENANT_ID` is set to a real value (not `your-tenant-id`)
- Check Supavisor logs: `docker compose logs supavisor`
- Ensure the pooler init script ran successfully (check for `_supavisor` schema in the database)

### Pooler logins fail now and then with `password authentication failed`

This happens on a server with more than one Supabase stack when the pooler looks up its database as `db`: on `dokploy-network` that name answers for every stack's database, so some connections land on another stack's database and are refused there. The templates now give the pooler the unique name `${CONTAINER_PREFIX}-db`.

A stack that was first deployed with an older template also keeps the old name in the pooler's own tenant record, which is written only once. After replacing the compose file and deploying, fix the record and restart the pooler. Replace `<PREFIX>` with your `CONTAINER_PREFIX` value:

```bash
docker exec -i <PREFIX>-db psql -U supabase_admin -d _supabase \
  -c "update _supavisor.tenants set db_host = '<PREFIX>-db' where db_host = 'db'"
docker restart <PREFIX>-pooler
```

The restart drops open pooled connections; clients reconnect. Check afterwards that this stays at 0:

```bash
docker logs --since 10m <PREFIX>-pooler 2>&1 | grep -c invalid_password
```

### PostgREST schema errors

PostgREST v14 validates schemas on startup. If `PGRST_DB_SCHEMAS` references a schema that doesn't exist, it will fail. Default is `public,graphql_public` which both exist in a standard Supabase setup.

### GraphQL returns "pg_graphql extension is not enabled"

Fresh Postgres databases (image `17.6.1.136` and later) no longer install `pg_graphql` by default. Run `create extension pg_graphql;` as `supabase_admin` (or from the Studio SQL editor) and it works immediately.

### Realtime hitting connection limits

If Realtime shows "too many connections":
1. Check connection usage: `SELECT usename, count(*) FROM pg_stat_activity GROUP BY usename;`
2. Reduce other service pools if needed
3. Consider increasing `PG_MAX_CONNECTIONS` (requires restart)
