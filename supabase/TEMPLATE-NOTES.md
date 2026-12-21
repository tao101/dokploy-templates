# Notes on the Supabase compose and env files

The compose files and env files carry almost no comments. The explanations that used to sit next to each line are collected here, in the order the lines appear in the files.

## Why the files have no comments: Dokploy's deploy size limit

Dokploy writes the compose file and the env file to the server with one shell command that contains both, base64-encoded. On the server that runs the Dokploy panel itself, that command is passed as a single process argument, and Linux limits one argument to 131072 bytes. A stack whose `base64(compose) + base64(env)` goes past that fails to deploy with:

```
spawn E2BIG
```

The error shows in the Dokploy deployment log before any container is touched, so the running stack is not affected. Stacks deployed to a remote server are sent over SSH, where the env file does not count but Dokploy's own copy of the compose does: keep the compose under about 83 KB there (`utils/minify-compose.py --target remote` checks it).

The compose embeds every config file (Kong routes, Vector, SQL, the edge runtime main worker), so it is large to begin with. Rules for keeping it deployable:

- Keep `base64(compose) + base64(env)` under 118000 bytes. Check with:

  ```bash
  python3 utils/minify-compose.py supabase-docker-compose.yml --env supabase.env
  ```

- Put explanations in this file, not in the compose or the env file.
- If you customised the compose and it grew past the limit, `utils/minify-compose.py your-compose.yml -o small.yml` removes YAML comments and, inside the embedded configs, every line that starts like a comment (`#` except `#!`, `-- `, `// `), which also hits a heredoc or multiline-string line that only looks like one; it prints how many embedded lines it dropped and `-v` lists them, so check them before you deploy `small.yml`.

## Compose file

### Healthchecks

Every long-running service is probed every 5 seconds during its first 60 seconds (`start_period` with `start_interval`, needs Docker Engine 25 or newer) and every 30 seconds after that. Fast probes at start keep a deploy quick; slow probes afterwards keep a dozen containers from spawning a probe process every 5 seconds for as long as the stack runs.

The `db` check does two things: `pg_isready` on localhost, then a real query against the `_supabase` database over the container's network address. The second part only passes once the init scripts have finished and Postgres accepts connections from other containers, which is what the services that wait for `db` to be healthy need.

`supavisor` reaches the database by its container name, `${CONTAINER_PREFIX}-db`, and not by `POSTGRES_HOST`. The pooler is on `dokploy-network` so that other apps on the server can use it, and on that network the name `db` answers for the database of every Supabase stack on the server. With `db` the pooler logged in to another stack's database every few connections and clients got `password authentication failed`. `supavisor` also waits for the database before it seeds its tenant, and `POOLER_DEFAULT_POOL_SIZE` / `POOLER_MAX_CLIENT_CONN` fall back to 20 / 100 when the env file does not set them.

### Embedded configs (`configs:`)

| Config | Mounted in | What it is |
|--------|------------|------------|
| `kong_config` | kong | Declarative Kong config (`kong.yml`): consumers, ACLs, dashboard basic-auth, all API routes. |
| `kong_entrypoint` | kong | Builds the Lua expressions for the request-transformer plugin, substitutes `$VARIABLES` in `kong.yml`, starts Kong. |
| `vector_config` | vector | Collects container logs and ships them to Logflare. |
| `db_*_sql` | db | First-start SQL: `_supabase` database, realtime and logs schemas, pooler schema, webhooks (`pg_net`, `supabase_functions`), role passwords, JWT expiry setting. |
| `functions_*` | functions-init | Upstream main worker (JWT verification, HS256 and ES256), shared `deno.jsonc` import map, hello example. |
| `pooler_config` | supavisor | Creates the Supavisor tenant on start. |

Inside a compose file, `$` must be written `$$` in these blocks. Compose turns it back into `$` when it mounts the config.

### Kong routes (`kong_config`)

Routes in order: open auth routes (`/auth/v1/verify`, `/callback`, `/authorize`, JWKS, SAML SSO), secured auth (`/auth/v1/`), the OpenAPI root at `/rest/v1/` (service role only), PostgREST, GraphQL, Realtime (websocket and REST), Storage, Edge Functions, OAuth authorization-server metadata, `pg-meta`, MCP, and the Studio catch-all protected by basic-auth.

- **Global plugin.** The `plugins:` block ahead of the services holds one `pre-function` plugin with an `access` and a `header_filter` script. It derives the client address, caps Auth attempts and adds the Storage response headers; README, "Security hardening" explains it. The Lua is written without double quotes, backslashes or `$` (other than the `$SB_*` placeholders the entrypoint fills in), so it survives Compose interpolation and the entrypoint's substitution unchanged. `KONG_UNTRUSTED_LUA: on` and the `sb_rl` shared dictionary (`KONG_NGINX_HTTP_LUA_SHARED_DICT`) exist for it.
- `/realtime/v1/api/openapi` and `/realtime/v1/api/tenants` are blocked with `request-termination`.
- **Storage route.** It has no `key-auth` plugin because S3 protocol requests carry no `apikey` header. The request-transformer translates opaque API keys into asymmetric JWTs and passes existing `Authorization` headers through (user JWTs, AWS SigV4). When a request has neither header (S3 presigned URLs), the Lua expression is `nil`, which Kong renders as an empty header; the `post-function` on the route removes that empty header so Storage's signature check falls through to the query parameters.
- **Analytics routes** are not defined. Studio and Vector reach Logflare over the Docker network. If you need Logflare from outside, add a service for `http://analytics:4000/` with `key-auth`/`basic-auth` in front of it; do not expose it bare.
- **`/api/mcp`** is blocked. **`/mcp`** (the Studio MCP endpoint) is blocked by default with `request-termination` (403). To allow it from specific addresses, replace that plugin on the `mcp` route with:

  ```yaml
  plugins:
    - name: cors
    - name: ip-restriction
      config:
        allow:
          - 127.0.0.1
          - ::1
        deny: []
  ```

  The MCP endpoint can run SQL. Only allow addresses you control.

### Kong entrypoint (`kong_entrypoint`)

Kong 3.9 runs as a non-root user (uid 1001) with no home directory, so the config template and the entrypoint live in `/usr/local/kong`.

The script builds the expressions that turn an `apikey` into what the upstream service expects. When the opaque keys (`SUPABASE_PUBLISHABLE_KEY`, `SUPABASE_SECRET_KEY`) are set:

1. An `Authorization` header that is not an `sb_` key is passed through (a user session JWT).
2. `apikey` equal to the secret key becomes the `service_role` asymmetric JWT.
3. `apikey` equal to the publishable key becomes the `anon` asymmetric JWT.
4. Anything else is passed through as is (legacy HS256 JWT).

For the Realtime websocket the key is read from the `apikey` query parameter (that is where supabase-js sends it) and written to the `x-api-key` header. When the opaque keys are blank, `apikey` is passed through unchanged, and the empty `key-auth` credentials are removed from the config.

Variables are substituted with `awk`, not `eval`/`echo`: `eval` strips double quotes, which breaks values like `"Header: value"` that YAML would then read as a mapping.

`KONG_ROUTER_FLAVOR: expressions` is required for the `/rest/v1/` OpenAPI root route (supabase/cli#14).

### Vector (`vector_config`)

Each service has its own parser: Kong (nginx errors only; other lines are Kong starting up), GoTrue (structured JSON), PostgREST (timestamp split from the message), Realtime (healthcheck lines dropped, severity parsed), Edge Functions (plain stderr), Storage (JSON when present), Postgres (stderr mapped to warning). Postgres logs go straight to Logflare like the other sinks, with retries to cover the start-up window in which Logflare is not ready yet.

### JWT secret and the database (`db_jwt_sql`, `db-jwt-reset`, PostgREST)

Only the JWT expiry is stored as a database setting. Older versions of this template also stored the signing secret as `app.settings.jwt_secret`, which any database role could read with `current_setting()` and use to mint `service_role` tokens (supabase/supabase#43513, fixed upstream in #45003). Three things keep it out:

- `db_jwt_sql` no longer writes it.
- The one-shot `db-jwt-reset` service removes it from databases created by older versions. It connects as `supabase_admin` (the `postgres` role may not reset custom settings) and is a no-op once the setting is gone.
- `PGRST_APP_SETTINGS_JWT_SECRET` is not set on PostgREST. With it, PostgREST ran `SET LOCAL app.settings.jwt_secret` on every request.

See [UPGRADE-GUIDE.md](UPGRADE-GUIDE.md) for upgrading a deployment that still has the setting.

### Studio and postgres-meta: `STUDIO_DB_USER`

Studio and postgres-meta run SQL as `STUDIO_DB_USER`, by default the non-superuser `postgres`, as upstream does ([remove superuser access](https://supabase.com/docs/guides/self-hosting/remove-superuser-access)). A deployment created when Studio ran as `supabase_admin` has objects owned by that role: reassign them (README, "Upgrading an existing deployment") or set `STUDIO_DB_USER=supabase_admin` to keep the old behaviour.

`init: true` on `studio` and `meta` puts a small init process in front of Node, so signals are forwarded and the containers stop cleanly.

Kong does not publish ports: Dokploy's Traefik reaches it on the Docker network. Logflare (`analytics`) does not publish port 4000 either.

### Auth (GoTrue)

- `GOTRUE_JWT_ISSUER` is `API_EXTERNAL_URL`, which must end in `/auth/v1`.
- `GOTRUE_DB_MAX_IDLE_POOL_SIZE` keeps idle connections below `GOTRUE_DB_MAX_POOL_SIZE` (`GOTRUE_DB_POOL`).
- For Google Sign In on mobile with ID tokens you may need `GOTRUE_EXTERNAL_SKIP_NONCE_CHECK: true`. Other optional settings you can add to the `auth` service: `GOTRUE_MAILER_SECURE_EMAIL_CHANGE_ENABLED`, `GOTRUE_SMTP_MAX_FREQUENCY`.

### Realtime

The container name `realtime-dev.<prefix>-realtime` looks odd but is required: Realtime takes the tenant id from the first label of its host name.

The stack runs one Realtime node:

- The image ships with one fixed Erlang distribution cookie. The `entrypoint` generates a random `RELEASE_COOKIE` on every start, then hands over to the image's own `/app/run.sh`. Set `RELEASE_COOKIE` yourself (same value on all nodes) only if you run several Realtime nodes that must cluster.
- `GEN_RPC_SOCKET_IP: 127.0.0.1` binds the internal gen_rpc listener to loopback; nothing else on the Docker network needs it.
- `CLUSTER_STRATEGIES: ""` turns peer discovery off (it replaces the old `DNS_NODES`).

### Storage

Files are stored on disk (`STORAGE_BACKEND: file`). `GLOBAL_S3_BUCKET` is the directory name in that mode and the bucket name with an S3 backend. The `S3_PROTOCOL_*` variables are the credentials of the S3-compatible endpoint at `/storage/v1/s3`.

### imgproxy, Logflare, Vector

- imgproxy v4 is pulled from `ghcr.io/imgproxy/imgproxy`. `IMGPROXY_MAX_SRC_FILE_SIZE` (50 MB) and `IMGPROXY_MAX_ANIMATION_FRAMES` (150) bound the work one transformation request can cause, next to `IMGPROXY_MAX_SRC_RESOLUTION`.
- `LOGFLARE_SHUTDOWN_WITHDRAWAL_TIMEOUT_MS: "0"` lets Logflare stop immediately on a redeploy instead of waiting to be drained from a cluster it is not part of.
- `VECTOR_DANGEROUSLY_ALLOW_ENV_VAR_INTERPOLATION: "true"` keeps Vector expanding `${LOGFLARE_PUBLIC_ACCESS_TOKEN}` in the embedded config. The config is part of this compose file, not user input.

### Postgres (`db-init`, `db`)

- `db-init` runs once per deploy and copies the image's default config files into the bind mount on the first deploy. Bind mounts hide the files the image has in `/etc/postgresql-custom/`, which named volumes would have copied automatically.
- `db-init` also creates a self-signed TLS certificate so Postgres can run with `ssl=on`; clients connect with `sslmode=require`. The `supabase/postgres` image is built with Nix, so `openssl` is not on `PATH`; the script finds it under `/nix/store/*openssl*-bin/`, which keeps working when the image version changes.
- `ssl=on` makes TLS available, it does not reject plaintext connections. To force TLS add `hostssl ... ` and `hostnossl ... reject` rules to `pg_hba.conf`.
- The data directory and the pgsodium key are bind mounts under `../files/volumes/db/`, so they survive a redeploy.
- The `-c` flags on the `db` command are grouped as memory, WAL and checkpoints, NVMe settings, connections, parallelism, misc and TLS. Each one reads a `PG_*` variable from the env file.

**External Postgres.** Remove the `db`, `db-init` and `db-jwt-reset` services and every `depends_on` entry that names `db`, point `POSTGRES_HOST`/`POSTGRES_PORT` at your server, and set `POSTGRES_HOST` and `DATABASE_URL` on `supavisor` to your server too (they name the `db` container, not `POSTGRES_HOST`).

### Edge functions (`functions-init`, `functions`)

`functions-init` seeds `../files/volumes/functions` on the first deploy and never overwrites existing files. The `functions` service gets the legacy HS256 secret (`JWT_SECRET`), the legacy API keys and, when configured, the opaque keys. The `deno-cache` volume keeps downloaded modules between restarts.

## Env files

- **`DATABASE_URL_DIRECT` / `_SESSION` / `_TRANSACTION`** are examples for your application, the compose does not read them. Direct is for migrations (Prisma, Drizzle), DDL and long sessions; session mode is for persistent app connections through Supavisor; transaction mode is for serverless and other short-lived connections. Replace `<POSTGRES_PASSWORD>`, `<POOLER_TENANT_ID>` and `<DB_HOST>`. `<DB_HOST>` is `localhost` through an SSH tunnel or the private address in `DB_BIND_ADDRESS`; other services on the same Dokploy server use the container names instead (`<prefix>-db:5432`, `<prefix>-pooler:6543`). Never use a Cloudflare-proxied name: Cloudflare only proxies HTTP.
- **`CONTAINER_PREFIX`** is part of every container name, and Supabase uses the names in its own configuration (Vector routes, Realtime tenant). Choose it once.
- **Secrets.** Generation commands are in [DEPLOY-GUIDE.md](DEPLOY-GUIDE.md), Step 1. The compose marks them required (`${VAR:?}`), so a blank one stops the deploy. `POSTGRES_PASSWORD` must be hex only, because base64 characters break the connection URIs.
- **Opaque API keys** (`SUPABASE_PUBLISHABLE_KEY`, `SUPABASE_SECRET_KEY`, `ANON_KEY_ASYMMETRIC`, `SERVICE_ROLE_KEY_ASYMMETRIC`): optional, see [self-hosted auth keys](https://supabase.com/docs/guides/self-hosting/self-hosted-auth-keys). Leave all four blank to use `ANON_KEY`/`SERVICE_ROLE_KEY` only.
- **`POOLER_*` timeouts.** `POOLER_CLIENT_IDLE_TIMEOUT` (ms) closes idle client connections; Prisma opens connections on demand, so stale ones only take up client slots. `POOLER_CLIENT_HEARTBEAT_INTERVAL` (s) detects dead connections. `POOLER_POOL_CHECKOUT_TIMEOUT` (ms) fails fast when the pool is exhausted; 10 s covers bursts. `POOLER_DB_POOL_SIZE` is Supavisor's own metadata pool, not the client-facing one.
- **`DB_BIND_ADDRESS`** is the address the three database host ports are published on, `127.0.0.1` by default. README, "Database ports".
- **`POSTGRES_DIRECT_PORT`, `POOLER_SESSION_PORT`, `POOLER_PROXY_PORT_TRANSACTION`** are host ports. Change them when another Postgres or Supavisor on the same host uses them. A high, non-default port for the direct connection keeps mass scanners away, but it is not a security control.
- **`PGRST_DB_SCHEMAS`.** `storage` is a protected schema and is not exposed through REST (upstream self-hosted v0.7.0).
- **`API_EXTERNAL_URL`** is the public URL of the Auth service including `/auth/v1`. It is the `iss` claim of issued tokens and the base of OAuth callback URLs (`<API_EXTERNAL_URL>/callback`). Changing it on a running deployment changes the `iss` of new tokens: update clients that validate `iss` at the same time.
- **`SITE_URL` / `ADDITIONAL_REDIRECT_URLS`**: your application and its exact redirect URLs, comma separated. Mobile deep links go here too (`myapp://auth-callback`). Kong never lets a redirect to such a scheme carry tokens (it goes to `SB_TOKEN_REDIRECT_FALLBACK`, default `SITE_URL`), so the app must use PKCE (`flowType: 'pkce'`) and exchange the `?code=`. Not the Supabase host, not `localhost`.
- **`MAILER_OTP_EXP` / `MAILER_OTP_LENGTH`**: lifetime in seconds and length (6 to 10) of email codes.
- **`SB_OWN_EGRESS_IPS`, `SB_RL_*`**: README, "Security hardening".
- **`SMTP_*`**: your own provider (SES, Postmark, Mailgun, ...). Auth mail is not sent without it.
- **`REALTIME_DB_ENC_KEY`** must be exactly 16 characters (AES-128).
- **`LOGFLARE_PUBLIC_ACCESS_TOKEN`** is used by Vector to ship logs, **`LOGFLARE_PRIVATE_ACCESS_TOKEN`** by Studio to read them. `GOOGLE_PROJECT_ID`/`GOOGLE_PROJECT_NUMBER` belong to Logflare's BigQuery backend; this compose uses the Postgres backend and does not read them.
- **`OPENAI_API_KEY`** enables the Studio SQL assistant. Leave it blank if you do not use it.
- **`FUNCTIONS_VERIFY_JWT`** applies to all functions; per-function settings are not supported by the self-hosted edge runtime. Keep it `true` and let a function that must be public check its own secret.
- **`FILE_SIZE_LIMIT`** is the maximum upload size in bytes.
- **`LOG_MAX_SIZE` / `LOG_MAX_FILE`** set Docker's log rotation for every service.
