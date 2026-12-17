# Dokploy Templates

A collection of production-ready Docker Compose templates I use and open-source for anyone who wants to self-host **Supabase**, **Trigger.dev**, **Baserow** and **PostHog** using [Dokploy](https://dokploy.com).

Every template is **fully standalone** — config files are embedded inline in the compose file using Docker Compose `configs:`, so you just paste the compose + env into Dokploy and deploy. No external file mounts needed.

## What's Included

| Directory | What it deploys | Docs |
|---|---|---|
| [`supabase/`](supabase/) | Self-hosted Supabase (13 services: Postgres, Kong, Auth, REST, Realtime, Storage, Edge Functions, Studio, etc.) — standard and optimized (Hetzner CCX33) variants | [README](supabase/README.md) · [Deploy Guide](supabase/DEPLOY-GUIDE.md) · [Upgrade Guide](supabase/UPGRADE-GUIDE.md) |
| [`trigger/`](trigger/) | Trigger.dev webapp + worker on separate servers (all-in-one compose per server) | [Deploy Guide](trigger/DEPLOY-GUIDE.md) |
| [`trigger-external-dbs/`](trigger-external-dbs/) | Trigger.dev with a dedicated DB server — databases on a remote, webapp as a Swarm stack, workers on separate remotes | [Deploy Guide](trigger-external-dbs/DEPLOY-GUIDE.md) |
| [`baserow/`](baserow/) | Self-hosted Baserow (no-code database) | [README](baserow/README.md) · [Deploy Guide](baserow/DEPLOY-GUIDE.md) |
| [`posthog/`](posthog/) | Self-hosted PostHog (35 services) as one compose stack, tuned for a Hetzner CX43 (8 vCPU / 16GB / 160GB) | [README](posthog/README.md) · [Deploy Guide](posthog/DEPLOY-GUIDE.md) |

## Versions

Checked on 2026-12-17. Each directory's guide has the upgrade steps.

| Template | Application | Datastores and supporting images |
|---|---|---|
| `supabase/` | Supabase self-hosted 0.8.6 set: Studio 2026.11.30, GoTrue v2.199.0, PostgREST v14.18, Realtime v2.177.1, Storage v1.98.7, edge-runtime v1.79.2, Kong 3.9.5 | Postgres 17.12.0.002, Supavisor 2.10.2, imgproxy v4.0.25, postgres-meta v0.100.1, Logflare 1.56.0, Vector 0.62.0 |
| `trigger/` | Trigger.dev v4.8.10 (webapp and supervisor) | Postgres 14.25, Redis 7.4.12, ClickHouse 26.3.77.6, Electric 1.8.1, pgsty/silo 2026-12-07, registry 3.1.4, docker-socket-proxy v0.5.0 |
| `trigger-external-dbs/` | Trigger.dev v4.8.10 | Postgres 16.16, otherwise as above |
| `baserow/` | Baserow 3.0.1 | pgvector pg15, Redis 6, Caddy 2.11.7 |
| `posthog/` | rolling tags (`latest` / `master`); compose last synced with upstream on 2026-10-04, see its README | Postgres 15.12, ClickHouse 26.6.2.158, Redpanda v25.1.9, SeaweedFS 4.29, Caddy 2.11.9 |

Trigger.dev v4.9 exists upstream and is not used yet: it removes Electric from the self-hosting stack and needs its own migration.

## Security defaults

Every template follows the same rules:

- **Secrets ship blank and are required.** The compose files use `${VAR:?}`, so a deploy fails with a clear message until each secret is set. No example value works unchanged.
- **Only the reverse proxy is public.** Databases, caches, object storage and admin consoles are not published on the host. Where a port has to be reachable from another server (Supabase's Postgres and pooler, the external Trigger.dev databases) it binds to loopback or to a private address that you set.
- **Sign-up is closed where the application supports it.** Trigger.dev needs an email allowlist. Baserow and PostHog are closed in the UI after the first account (see their guides). Supabase is a backend for your own app, so email sign-up stays your decision (`DISABLE_SIGNUP`); phone and anonymous sign-up ship off, and Kong rate-limits the auth endpoints.
- **The firewall is 80, 443 and SSH.** See [`SERVER-SETUP.md`](SERVER-SETUP.md#12-firewall--security), including why `ufw` alone does not protect a port that Docker publishes.

## Key Features

- **Standalone templates** — paste compose + env into Dokploy, no extra files to mount
- **Production-tuned** — PostgreSQL, Redis, connection pooling, and resource limits sized for real workloads
- **Tiered resource configs** — env vars pre-configured for 4 server tiers (4–32 vCPU / 16–128GB RAM)
- **Required secrets** — every sensitive value ships blank with its generation command in a comment, and the deploy refuses to start until it is set
- **Comprehensive docs** — deploy guides, server setup scripts, and architecture diagrams per template

## Prerequisites

- A Linux server (tested on Hetzner Cloud dedicated vCPU instances, Ubuntu 24.04)
- [Dokploy](https://dokploy.com) installed (`curl -sSL https://dokploy.com/install.sh | sh`)
- DNS records pointing to your server

## Getting Started

1. **Prepare your server** — follow [`SERVER-SETUP.md`](SERVER-SETUP.md) for kernel tuning, firewall, Docker config, and security hardening
2. **Pick a template** — choose from the table above based on what you want to deploy
3. **Follow the deploy guide** — each directory has step-by-step instructions
4. **Generate secrets** — fill in every blank secret in the `.env` file (each has a comment showing the exact command); the deploy fails until they are set

## Directory Structure

```
├── SERVER-SETUP.md                          # Server prep (run first)
├── supabase/
│   ├── README.md                            # Full Supabase guide
│   ├── DEPLOY-GUIDE.md                      # Step-by-step deployment
│   ├── UPGRADE-GUIDE.md                     # In-place upgrade of existing deployments
│   ├── TEMPLATE-NOTES.md                    # What each part of the compose and env does
│   ├── kernel-tuning-notes.md               # Optional host tuning
│   ├── supabase-docker-compose.yml          # Standard deployment
│   ├── supabase.env                         # Standard env template
│   ├── optimized-supabase-docker-compose.yml # Tuned for Hetzner CCX33
│   ├── optimized-supabase.env               # Optimized env template
│   └── utils/minify-compose.py              # Shrinks a compose for Dokploy's deploy size limit
├── trigger/
│   ├── DEPLOY-GUIDE.md                      # Distributed deployment guide
│   ├── server-setup-webapp.md               # Webapp server tuning
│   ├── server-setup-worker.md               # Worker server tuning
│   ├── trigger-webapp-docker-compose.yml    # Webapp compose
│   ├── trigger-webapp.env                   # Webapp env template
│   ├── trigger-worker-docker-compose.yml    # Worker compose
│   └── trigger-worker.env                   # Worker env template
├── baserow/
│   ├── README.md                            # Overview and security checklist
│   ├── DEPLOY-GUIDE.md                      # Step-by-step deployment
│   ├── baserow-docker-compose.yml           # Whole stack
│   └── baserow.env                          # Env template
├── posthog/
│   ├── README.md                            # Overview and quick start
│   ├── DEPLOY-GUIDE.md                      # Step-by-step deployment
│   ├── server-setup.md                      # CX43 host prep (swap, disk plan)
│   ├── posthog-docker-compose.yml           # Whole stack, configs embedded inline
│   └── posthog.env                          # Env template with tiered tuning
└── trigger-external-dbs/
    ├── DEPLOY-GUIDE.md                      # Multi-server deployment guide
    ├── server-setup-dbs.md                  # DB server tuning + private network
    ├── server-setup-webapp.md               # Swarm webapp setup
    ├── server-setup-worker.md               # Worker server setup
    ├── trigger-dbs-docker-compose.yml       # Database services compose
    ├── trigger-dbs.env                      # DB env template
    ├── trigger-webapp-docker-compose.yml    # Webapp Swarm stack compose
    ├── trigger-webapp.env                   # Webapp env template
    ├── trigger-worker-docker-compose.yml    # Worker compose
    └── trigger-worker.env                   # Worker env template
```

## License

MIT
