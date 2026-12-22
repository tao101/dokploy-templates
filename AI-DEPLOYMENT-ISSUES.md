# Deployment issues: read this before you deploy

Problems that real deployments built from these templates ran into, what caused each one, how it was fixed, and how to check for it. It is written for AI coding agents that deploy or change a deployment on Dokploy, and it works as a checklist for people too.

Each entry has the same parts: **what happened**, **cause**, **fix**, **check**. The numbers are from measurements on those deployments.

## Rules in short

1. Never deploy an app with several replicas by plain `docker compose up -d`. Start the new containers beside the old ones, wait for their health check, then stop the old ones ([1](#1-every-deploy-served-errors-and-search-engines-indexed-them)).
2. `deploy.update_config` (`order: start-first`) does nothing under plain Compose. It works only when the file is deployed as a Swarm stack ([2](#2-the-rolling-update-setting-did-nothing)).
3. One host name, one router. A router you write in labels and the one the Domains tab creates must not compete without a priority ([3](#3-a-second-router-for-the-same-domain)).
4. Old and new builds must not answer side by side without a plan for their script files ([4](#4-old-and-new-builds-answering-together)).
5. Test a deploy with two builds that differ and several probes at once. A test between identical builds, or with one probe, shows nothing ([5](#5-a-deploy-test-that-could-not-fail)).
6. Treat auth, storage, redirect and sign-up settings of Supabase as part of the deployment and check them against the list in [Configuration found in a penetration test](#configuration-found-in-a-penetration-test).
7. Before you close a port or block addresses, log who uses it ([17](#17-closing-a-port-cut-off-a-writer-nobody-knew-about)).
8. Publish no port you do not need. `ports: - "4005"` publishes to every address of the host, IPv6 included, and Docker's rules come before the host firewall; use `expose` for anything reached through the proxy ([22](#22-a-backup-panel-on-a-random-public-port), [23](#23-database-ports-that-the-firewall-closed-only-over-ipv4)).
9. If a client can join a Realtime channel with the public key, anyone can. Use private channels with a policy on `realtime.messages` ([21](#21-anyone-could-publish-to-a-realtime-channel)).
10. Give admin rights to single addresses, never to a mail domain ([25](#25-a-whole-mail-domain-was-admin-in-triggerdev)), and mark every credential as secret where the tool offers it ([26](#26-production-secrets-were-readable-in-the-triggerdev-dashboard)).
11. On the panel server, keep app data that grows out of `/etc/dokploy` ([30](#30-the-nightly-backup-filled-the-disk)).

## Deploys that caused errors

### 1. Every deploy served errors, and search engines indexed them

**What happened.** Every production deploy of a web app with two replicas caused about 40 seconds of 503 and 404 answers, and pages that were already open lost their JavaScript files. Googlebot crawled during those windows, so search results picked up the error pages and had to be crawled again.

**Cause.** Dokploy deployed the Compose service with `docker compose up -d`. For a service whose image changed, Compose stops the old container before it starts the new one, and it does that for all replicas together. For a while no healthy container served the app: 503 while the old containers shut down, then 404 until the new ones were ready.

**Fix.** A rollout script replaced `up -d` as the last step of the Dokploy deploy command:

- Start the new containers next to the old ones: `docker compose up -d --no-deps --no-recreate --scale <service>=<old + new> <service>`.
- Wait until every new container passes its Docker health check. If one never does, remove the new containers and keep the old ones serving, so a broken build never goes live.
- Take the old containers out of rotation (their health check also fails once a marker file such as `/tmp/drain` exists, and Traefik skips containers that are not healthy), let in-flight requests finish, then stop them.
- Dokploy accepts a custom deploy command only when every chained step starts with `docker compose` (otherwise: "Chained commands must strictly start with 'docker compose '"). So the script runs as a one-off Compose service: `docker compose run --rm -T --no-deps rollout`, an image with the Docker CLI, the host's Docker socket and the checkout mounted read-only.
- The app's containers must have no fixed `container_name`, and the app needs a health check: Traefik sends requests to a container that has no health check at all, ready or not.

**Measured.** Before: 16 failed requests in 11 seconds on staging. After, with this rollout together with serving the previous build's script files from a shared volume (see [4](#4-old-and-new-builds-answering-together)), over two deploys each: 0 of 11,438 requests on staging and 0 of 16,356 on production. The very first switch in production dropped about 170 requests once, because the containers it replaced predated the fix and could not be drained. On three other Compose apps, the old `up -d` deploy failed every request for about 5 seconds; with the rollout, 0.

**Check.** Run a probe during a deploy (see [5](#5-a-deploy-test-that-could-not-fail)). Any 502, 503 or 404 on a page that normally answers 200 is this problem. The rollout alone still leaves the script-file gap of [4](#4-old-and-new-builds-answering-together); release windows can go only once both are fixed and measured.

### 2. The rolling-update setting did nothing

**What happened.** The compose file had `deploy.update_config.order: start-first`, which reads like a zero-downtime setting, and deploys still had the outage in [1](#1-every-deploy-served-errors-and-search-engines-indexed-them).

**Cause.** `deploy.update_config` (and the rest of the `deploy:` rolling-update keys) applies only to Docker Swarm (`docker stack deploy`, a Dokploy **Stack**, or a Dokploy application, which runs as a Swarm service). Plain Compose ignores it without a warning.

**Fix.** Use the rollout from [1](#1-every-deploy-served-errors-and-search-engines-indexed-them) for Compose services. Keep `update_config` only in files deployed as a Swarm stack, such as [`trigger-external-dbs/trigger-webapp-docker-compose.yml`](trigger-external-dbs/trigger-webapp-docker-compose.yml).

**Check.** If a compose file has `update_config` and Dokploy deploys it with plain `docker compose` (compose type Docker Compose, not Stack), the setting is decoration.

### 3. A second router for the same domain

**What happened.** The app's compose file declared its own Traefik router (with compression and the health-checked service). The Dokploy **Domains** tab created a second router for the same host, without a health check. Requests went to whichever router Traefik picked.

**Cause.** Two routers with the same rule and the same default priority: nothing defines which one answers.

**Fix.** Give your own router a `priority` above the default (the default is the length of the rule, a few dozen for a `Host(...)` rule). The Domains router becomes the fallback, which is also useful when your labels are missing. A related trap: two containers of one service that declare the same router with different settings (an old and a new container during a rollout, after a label was changed) make Traefik drop that router while both run.

**Check.** Traefik's dashboard or API lists the routers per host; one host should have one active router, or a clear priority order.

### 4. Old and new builds answering together

**What happened.** Even with the rollout, for about 15 seconds per deploy, 15 to 16 page loads got a 404 for a script file. On Swarm apps with a rolling update, 8 and 5 page loads per deploy did the same (11 to 13 second windows).

**Cause.** Each build names its script files after their content. While old and new containers both pass their health check, they share the router, so a page rendered by the new build can ask an old container for a file it does not have, and the other way round. A rolling update of a Swarm service (one copy at a time) has the same overlap.

**Fix.** Measured options:

- **One router per rollout (Compose).** Put a number that rises with every rollout (the time of the rollout) into the router, service and middleware names, and use it as the router `priority`. The new containers take every request the moment they are healthy; the old ones get none. Measured: 0 to 1 page loads per deploy (the page fetched in the instant of the switch).
- **Serve both builds' files.** Every container serves the files of both builds: from a shared volume that the release step fills before the rollout (all replicas on one server), or by asking the sibling containers of the service for a file it does not have (replicas on several servers, found through Swarm's `tasks.<service>` DNS name). Measured for the sibling lookup on a Swarm service with start-first updates, three probes, builds that differ: before, 31 of 2,601 and 77 of 741 page loads per deploy had a 404 script; with the lookup, 8 of 2,607 and 5 of 1,206. Every one of those was a page from the last old copy during the two seconds in which Swarm had already removed it from the `tasks.<service>` answer while Traefik still sent it pages. Once each copy kept asking an address for 30 seconds after it left the answer (and read the answer every two seconds), it was 1 of 2,595, 0 of 1,211 and 2 of 1,048: pages the last old copy served at the instant it was killed. Last, a stopping copy kept accepting connections for 3 seconds after SIGTERM (closing each one as it went idle, so the proxy moved on), so the others could still fetch the files of the pages it served last: 0 of 2,772, 0 of 1,209, 0 of 1,211 and 0 of 1,212. Three seconds plus the drain fits in Swarm's default 10-second stop grace period.
- **Update all Swarm copies at once.** For a Swarm service with start-first, set the update parallelism to 0 (all copies together). Measured with three probes at once: 5 of 2,371 page loads, all within about one second at the switch. This needs room for every copy twice; it is not possible when placement allows one copy per server and there are as many copies as servers (then start-first has nowhere to put the new copy, and the update must be stop-first).
- Sticky sessions in Traefik would keep a visitor on one container; not measured.

**Check.** See [5](#5-a-deploy-test-that-could-not-fail): the probe must report two different sets of script names, and none of them may answer 404.

### 5. A deploy test that could not fail

**What happened.** Several deploy tests reported "0 failed" while the problem in [4](#4-old-and-new-builds-answering-together) was there.

**Cause.**

- The two builds were identical, so every container had every file. A rebuild of unchanged code can be identical because of the Docker build cache or a fixed build id.
- One probe sent one request at a time. On a service with no other traffic, a single probe saw no failure during a deploy between two different builds; three probes at once on the next such deploy saw 31 of 2,601 page loads fail. Why the single probe missed it was not established; use several.

**Fix.** Probe on the server against the local proxy (`https://127.0.0.1` with the site's host name), so the CDN cache does not hide anything. Every 0.25 seconds fetch a page and **every** script file its HTML names, from three or more probes at once. Make the builds differ (change the letter case of a public build-time value such as a URL host, or set and clear a build id) and restore the value after the test.

**Check.** The probe's result must show two different sets of script names. If it shows one, the test proved nothing.

## Configuration found in a penetration test

A penetration test of an app running on the Supabase template (before these fixes were in it) found the problems below. They are settings, not application code, so they come with the deployment. The template now ships the fixes; existing deployments need them applied by hand.

### 6. Six-digit codes could be guessed without a limit

**Cause.** GoTrue (Supabase Auth) does no per-address rate limiting unless `GOTRUE_RATE_LIMIT_HEADER` names a header that carries the client address, and it skips the limit when that header is empty. Email codes also stayed valid for 24 hours (`GOTRUE_MAILER_OTP_EXP` unset). With a known email address, every code could be tried.

**Fix (in the template).** Kong runs one `pre-function` plugin that works out the client address and caps code checks per address and per account, plus a ceiling on failed link checks for the whole site, and passes the address to GoTrue as `X-Sb-Client-Ip` (`GOTRUE_RATE_LIMIT_HEADER: "X-Sb-Client-Ip"`). `MAILER_OTP_EXP` defaults to 3600 seconds. Behind Cloudflare, `CF-Connecting-IP` is believed only when the connection comes from an address in `KONG_TRUSTED_IPS`. Your own servers go in `SB_OWN_EGRESS_IPS`, so a server-side app does not exhaust one address's limit for all its users; such an app should send the end user's address in `x-forwarded-client-ip`.

**Check.** Too many wrong codes from one address, or for one account, must get 429.

### 7. The redirect allow-list let a login token leave the site

**Cause.** `ADDITIONAL_REDIRECT_URLS` (GoTrue's `GOTRUE_URI_ALLOW_LIST`) included the Supabase host itself and `localhost`. A password-reset link could therefore return to a file in public storage that an attacker had uploaded, and the token in the link went to that file's script.

**Fix.** List only the app's own pages. No storage host, no `localhost` in production, and no wildcard that covers either.

**Check.** A reset or magic link with `redirect_to` set to the storage host must fall back to the site URL.

**Also: app schemes.** A mobile app's own scheme (`myapp://auth/reset-password`) on the list is a second leak. Any app on the phone can register that scheme. A mobile client that uses PKCE gets only a one-time `?code=` in the link, which is useless without the verifier on the device that asked. But anyone can request a reset email without PKCE, and then Auth sends the session itself (`#access_token=…&refresh_token=…`) to the scheme. The app refusing such links does not help, because the other app receives them. **Fix (in the template):** Kong's global `header_filter` sends any 3xx redirect to a URL with a scheme other than http(s) that carries a `_token=` parameter to `SB_TOKEN_REDIRECT_FALLBACK` (default `SITE_URL`) instead, with no tokens. **Check:** generate a recovery link for a test user with the admin API (no PKCE), with `redirect_to` set to the app scheme. Following it must land on the site URL with no token in the address. A PKCE link to the app must still carry `?code=`.

### 8. Storage served active content from the API's own site

**Cause.** A public bucket accepted SVG uploads, and storage answered without `X-Content-Type-Options: nosniff` or a restrictive Content-Security-Policy, so an SVG (or HTML) file ran script on the API's site.

**Fix (in the template).** Kong adds `nosniff` to every storage answer and `Content-Security-Policy: sandbox` to everything that is not a passive type (images other than SVG, PDF, JSON, audio, video, fonts). Limit each bucket's allowed MIME types and file paths as well.

**Check.** Fetch an uploaded SVG: it must carry the sandbox policy.

### 9. Phone sign-up created accounts without verification

**Cause.** Phone sign-up was enabled with auto-confirm, and no SMS provider was configured, so anyone got a signed-in account with any phone number.

**Fix (in the template).** `ENABLE_PHONE_SIGNUP` and `ENABLE_PHONE_AUTOCONFIRM` default to false, as do anonymous users. Turn them on only with a working SMS provider and a reason.

### 10. Edge functions answered without a token

**Cause.** Token verification for edge functions was switched off.

**Fix (in the template).** `FUNCTIONS_VERIFY_JWT=true`. A function that must be public checks its own caller instead.

### 11. The admin screen was reachable from the internet

**Cause.** Studio (password protected) was published on a public host name next to the API.

**Fix.** Put Studio behind an access layer (Cloudflare Access, a VPN or an IP allow-list) in addition to its password. The API gateway has to stay public, but only the API paths.

### 12. The server answered around the CDN

**Cause.** The sites sat behind Cloudflare, but the server answered on ports 80 and 443 to anyone. A direct connection could send a made-up `CF-Connecting-IP` header, which matters wherever that header decides a rate limit.

**Fix.** Accept new connections on 80 and 443 only from Cloudflare's published ranges (`https://www.cloudflare.com/ips-v4` and `/ips-v6`) and from your own servers. On a Docker host:

- IPv4 traffic to a published port is forwarded to the container, so the rule belongs in the `DOCKER-USER` chain and must match the original port (`-m conntrack --ctorigdstport 443`). Never flush `DOCKER-USER`: fail2ban and other tools keep their jumps there. Use your own chain and jump to it.
- IPv6 traffic to a published port usually reaches `docker-proxy` on the host, so it needs a rule in `ip6tables INPUT`.
- Cover UDP 443 too (HTTP/3).
- Every host name on that server must then be proxied by Cloudflare; a DNS-only name, and its certificate, stop working.
- Log and count first, enforce later, and keep a timed automatic revert while you test.

**Check.** A direct `curl --resolve <host>:443:<server address>` from outside must fail; the same URL through Cloudflare must answer as before.

### 13. DNS, mail and TLS settings

Found missing on the domain: DMARC (and SPF was soft, `~all`), CAA, DNSSEC (signing on at the DNS provider but no DS record at the registrar), HSTS on subdomains and an HTTPS redirect on some host names. One record pointed to a server that no longer existed. Older TLS cipher suites were accepted; removing single suites needs a paid Cloudflare plan.

**Fix.** Strict SPF (`-all`), DMARC with reports, TLS reporting, MTA-STS, CAA, the DS record at the registrar, HSTS, and delete records that point at nothing.

### 14. The app's image optimiser fetched any URL

**Cause.** The web app's image optimiser accepted remote images from any host, so it could be used to fetch internal addresses. This is app configuration (`images.remotePatterns` in Next.js), but it ships with every deploy.

**Fix.** Allow only your own storage hosts.

## Found while fixing the deployments

### 15. Database ports open to the internet

Some tools outside the server need the database, so those deployments published the Postgres and pooler ports on a public address (`DB_BIND_ADDRESS`) instead of the template's loopback default. Nothing limited how often a password could be tried there.

**Fix.** [`supabase/utils/fail2ban/`](supabase/utils/fail2ban/): a collector reads failed logins from the database and pooler logs and bans an address after three wrong logins in ten minutes. Over IPv6, `docker-proxy` hides the client address, so a ban cannot work there; close those ports over IPv6. After an upgrade of Postgres or the pooler, repeat the three-wrong-passwords test: a changed log format makes the collector blind without an error.

### 16. The pooler logged in to another app's database

**Cause.** On a server with several Supabase stacks on `dokploy-network`, the name `db` answers for every stack's database. The pooler looked up `db` and sometimes reached the wrong one; logins failed at random, and each database logged failed logins from the other stacks' poolers.

**Fix (in the template).** The pooler uses `${CONTAINER_PREFIX}-db`. On an existing stack also update the pooler's stored tenant (`update _supavisor.tenants set db_host = '<prefix>-db' where db_host = 'db'`), because it is written only on first start, then recreate only the pooler.

### 17. Closing a port cut off a writer nobody knew about

**What happened.** A database port was restricted to the addresses of the only known reader. A website on another host also wrote to that database through the port; its writes were refused for 28 minutes before a log rule showed the refused connections.

**Fix.** Before you close a port, add a rule that logs and counts new connections, and read who connects over at least a day. Keep the log rule after you restrict the port. A table's "last updated" time in MySQL `information_schema` can be cached for 24 hours; read it after `set session information_schema_stats_expiry=0`.

### 18. Config changes that do not take effect

- **Kong.** Compose does not recreate Kong when only its inline config changes. Change `SB_KONG_CONFIG_REV` with every config change.
- **Dokploy's own server.** Dokploy passes compose and environment base64-encoded in one argument, which the kernel caps at 131,072 bytes; past that a deploy fails with `spawn E2BIG`. Keep the two encoded together under about 118,000 bytes, roughly 88 KB of plain text. Shorten the file (for example with [`supabase/utils/minify-compose.py`](supabase/utils/minify-compose.py)). Remote servers have a limit too, on the compose alone: Dokploy writes its own copy of the file there (with a Traefik label set and a network added to every service, about 7 KB more for the Supabase stack) base64-encoded inside one shell command of about 10 KB, and past 131,072 bytes the deploy stops right after `File 'docker-compose.yml' created` with `/bin/bash: Argument list too long` in the panel log. The environment does not count there. Keep a Supabase compose for a remote server under about 83 KB: the templates fit only after `minify-compose.py --target remote`, which checks that limit.
- **Database function rights.** Supabase's default privileges grant `EXECUTE` to `anon` and `authenticated` by name, so `revoke ... from public` does not remove them, and a function that is dropped and created again gets them back. Check the grants after every migration that recreates functions.
- **CDN cache.** Cloudflare keeps storage answers with the old headers until they expire; test header changes at the origin.

## Found in the second penetration test

A later test of another app on the same template found these. Two are fixed in the template's gateway; the others are app or deployment choices that the template cannot make for you.

### 19. AI assistant tokens worked as the user's full session

**What happened.** The app let users connect AI assistants through Auth's OAuth server. A token issued to an assistant, approved for the `email` scope only, was accepted by PostgREST and by the app's own dashboard as if the user had signed in.

**Cause.** Auth signs OAuth client tokens with the same key and `aud` as a sign-in; the only difference is a `client_id` claim. Scopes are enforced only by the resource server that asks for them.

**Fix (in the template).** Kong refuses tokens with a `client_id` claim in the `Authorization` or `apikey` header everywhere except the OAuth endpoints, logout and reads of `/auth/v1/user` (README, "What Kong enforces"). In the app, refuse a validated token that carries `client_id` wherever you accept a session (cookie or bearer).

**Fix (app, Realtime).** Kong cannot see the token Realtime receives inside the websocket messages; a client token still joined private channels and received database changes there. Refuse it in the database: in the private-channel policy on `realtime.messages`, and with a restrictive `SELECT` policy on every table Realtime publishes.

**Check.** A token with a `client_id` claim (a forged one is enough, Kong decides before the signature is checked) must get `403 oauth_client_token_not_allowed` on `/rest/v1/`, and a normal sign-in must still read data. For Realtime you need a correctly signed token with a `client_id` claim: it must not join a private channel or receive database changes.

### 20. One sign-in code opened several sessions

**What happened.** Eight simultaneous checks of one emailed code returned up to seven sessions. Auth (v2.199, still in v2.200) marks the code used only after it has issued a session.

**Fix (in the template).** Kong passes the first `/auth/v1/verify` of a code or link and refuses repeats for 10 seconds.

**Check.** Send the same valid code eight times at once: exactly one `200`.

**Follow-up: the refusal must suit a browser.** Email links open `GET /auth/v1/verify` in a browser. A JSON `403` for the second click left people on an error page on the API host. A repeated GET now gets a `303` to the site URL with `#error=access_denied&error_code=otp_expired`, as Auth itself does. The target is the server's own `SB_SITE_URL`, never the request's `redirect_to`, which would be an open redirect. This needs `SITE_URL` to be an https URL without spaces, a query or a fragment; any other value keeps the JSON `403`. Check: open one link twice within 10 seconds. The second visit lands on the site with that fragment.

### 21. Anyone could publish to a Realtime channel

**What happened.** The app subscribed to public channels named after a team. With only the public anon key, anyone could join such a channel and broadcast messages to every member listening on it.

**Cause.** Public channels have no access check. Row security filters database changes, not the channel.

**Fix (app).** Join with `supabase.channel(name, { config: { private: true } })` and add a `SELECT` policy on `realtime.messages` that checks `realtime.topic()` against what the user may read (for example a function under the user's own row security). Add no `INSERT` policy unless clients must broadcast. The `postgres` role can create these policies.

**Watch out.** Private channels need today's partition of `realtime.messages`. Realtime creates partitions when it connects to the tenant; an instance that has been idle for days can lack them, and the first join then fails with `MissingPartition` until the client retries. Clients should retry a failed join.

**Check.** A signed-in user outside the team and an anon-key client must get `Unauthorized` when joining; a member must still receive database changes.

### 22. A backup panel on a random public port

**What happened.** A backup tool's compose had `ports: - "4005"`. Docker published it on a random high port on every address of the host, next to the proxied host name. The panel's unauthenticated endpoints answered there, with `Access-Control-Allow-Origin: *`, and its sign-in told apart unknown emails.

**Cause.** A port entry without an address binds to `0.0.0.0`, and Docker's rules run before UFW.

**Fix.** Use `expose` for anything the proxy reaches. Put admin panels (backup tools, Studio, database consoles) behind an access layer as well as their own login.

**Check.** `docker ps --format '{{.Names}} {{.Ports}}'` lists no `0.0.0.0` mapping except the ones you meant to publish.

### 23. Database ports that the firewall closed only over IPv4

**What happened.** A database server published its ports on a public address and kept them private with `DOCKER-USER` rules, for IPv4 and IPv6. From an outside IPv6 address, Postgres, Redis, ClickHouse, MinIO and Electric still answered.

**Cause.** A port published on `0.0.0.0` is also published on `[::]`. With IPv6 forwarding off, Docker serves the IPv6 side through `docker-proxy`, a host process: the packets go through `INPUT`, which had no rules, and never reach `DOCKER-USER`.

**Fix.** Publish on a private address. Where that is not possible, apply the same allow-list in `ip6tables` `INPUT` for the published ports (`trigger-external-dbs/server-setup-dbs.md`, section 6).

**Check.** `ss -ltnp | grep docker-proxy` shows what listens on `[::]`; probe each port with `nc -6` from an address outside the allow-list.

### 24. Database functions that trusted a NULL

**What happened.** A `SECURITY DEFINER` function read the caller's team role into a variable and refused the call with `IF v_role NOT IN ('owner', 'administrator')`. For a caller with no row on the team the role is `NULL`, `NULL NOT IN (...)` is `NULL` and not true, so the check passed and any signed-in user could change roles in any team.

**Fix.** Write such checks as `IF v_role IS NULL OR v_role NOT IN (...)`, or raise on `NOT FOUND` right after the `SELECT ... INTO`. Test every guarded function with a caller who has no row.

**Also.** Never decide access from `user_metadata`: users can change it themselves with their own token. Use `app_metadata` or a table.

## Found in the third penetration test

A test of a company's servers that run Dokploy with these Supabase and Trigger.dev templates. The first entry was the way in; most of the serious findings followed from it.

### 25. A whole mail domain was admin in Trigger.dev

**What happened.** The tester had a mailbox on the company's domain, signed in to the self-hosted Trigger.dev with it, and was admin. An admin can act as any user of the instance. That gave access to every project, and with it the production database password, API keys and tokens stored as environment variables.

**Cause.** `ADMIN_EMAILS` and `WHITELISTED_EMAILS` were set to `.*@company\.com`, as the template's own example suggested. Every mailbox and alias on the domain matched, old and new.

**Fix (in the template).** The examples and guides name single addresses: `(you|colleague)@yourcompany\.com`. The webapp (checked in v4.8.10) compares the pattern with the whole address, so it needs no `^` and `$`. On an existing deployment change both variables, and then check who is admin already: the pattern is read only when an account is created, so taking an address out demotes nobody. `select email from "User" where admin;` lists them; set `admin` to false for the others.

**Check.** Ask for a sign-in link with an address on the domain that is not on the list. It must be refused.

### 26. Production secrets were readable in the Trigger.dev dashboard

**What happened.** Of about 100 production variables, two were marked as secret. All others could be read in plain text in the dashboard.

**Cause.** A variable created without "Secret value" stays readable for everyone with access to the project. Runs and deploys get the value either way, so nothing shows that the setting is missing.

**Fix.** Mark every key, token, password and connection string as secret. For an existing deployment with many variables, set `"isSecret"` to true on their rows in `"EnvironmentVariableValue"`, and save the list of ids first. Then replace the values that were readable: hiding a leaked secret does not make it safe again.

**Check.** The dashboard shows no value for any credential, and a new run still works.

### 27. Metrics answered without a login

**What happened.** `/metrics` of the Trigger.dev webapp was open on the public domain and showed queue names, load and internal details.

**Cause.** The route checks a token only when `TRIGGER_METRICS_AUTH_PASSWORD` is set.

**Fix (in the template).** The variable is required now. A scraper sends it as `Authorization: Bearer <value>`.

**Check.** `curl -s -o /dev/null -w '%{http_code}' https://<trigger-domain>/metrics` prints 401.

### 28. A Postgres extension turned the API into a proxy

**What happened.** The `http` extension was installed in the `public` schema. PostgREST publishes every function in that schema, so `POST /rest/v1/rpc/http_get` made the database server fetch any address, including the cloud provider's metadata service and containers that are not reachable from outside.

**Cause.** `create extension http` without a schema puts its functions in `public`, and Supabase's default privileges let `anon` run them. On this template the public anon key was enough to reach another container.

**Fix.** Drop the extension if nothing uses it. Otherwise keep it outside the schemas listed in `PGRST_DB_SCHEMAS`: `drop extension http; create extension http with schema extensions;` (it cannot be moved with `alter extension`). Callers then write `extensions.http_get(...)`. `pg_net` keeps its functions in the `net` schema, which the API does not publish.

**Check.** `select extname, extnamespace::regnamespace from pg_extension;` lists nothing in `public` that can open files or connections, and `POST /rest/v1/rpc/http_get` answers 404.

### 29. Dokploy signed its sessions with a published secret

**What happened.** A Dokploy installed some time ago signed its login cookies with the default value from its public source code.

**Cause.** Without `BETTER_AUTH_SECRET` or `BETTER_AUTH_SECRET_FILE`, Dokploy falls back to that default and only writes a warning to its log. New installs get their own secret; an update does not add one.

**Fix.** Run Dokploy's own migration, `curl -sSL https://dokploy.com/security/0.29.3.sh | bash` (read the script first). Everyone has to sign in again.

**Check.** `docker service inspect dokploy --format '{{.Spec.TaskTemplate.ContainerSpec.Env}}'` contains `BETTER_AUTH_SECRET_FILE`, and the log has no `DEPRECATED AUTH CONFIG` line.

### 30. The nightly backup filled the disk

**What happened.** The panel's server ran out of disk space. An app had written 64 GB of data into its own folder, and Dokploy copied that to the same disk every night.

**Cause.** Dokploy's web-server backup first copies all of `/etc/dokploy` to a temporary folder and then zips it there, so it needs the space twice. A relative path such as `./data` in a compose file lands in `/etc/dokploy/compose/<app>/code/`, and `../files/` in the `files` folder next to it. The `code` folder is also replaced on a deploy from Git, so data there can be lost.

**Fix.** Use a named volume or an absolute path outside `/etc/dokploy` for anything that grows. The Supabase template keeps its database and storage in `../files/volumes`: run it on a remote server, whose folders are not part of this backup, or keep enough free space on the panel server. That copy is taken while Postgres is writing, so it does not replace a database backup. On a server with a Trigger.dev registry, delete old task images too: every deploy adds one and nothing removes them.

**Check.** On the panel server, `du -xsh /etc/dokploy/compose/*/code /etc/dokploy/compose/*/files | sort -h | tail` shows what each app adds, and `df -h /` has at least twice the total free.

### 31. Security headers and version headers

**What happened.** Panels and web apps answered without HSTS, `nosniff` or a framing policy, so an approval page could be framed by another site on the same domain. Kong sent its exact version with every answer.

**Fix (Kong, in the template).** `KONG_HEADERS: "off"`.

**Fix (Traefik).** Define a `headers` middleware in `/etc/dokploy/traefik/dynamic/` (`stsSeconds`, `contentTypeNosniff`, `customFrameOptionsValue: SAMEORIGIN`) and list it under the `websecure` entry point in `traefik.yml`, so it covers every site. Set `Content-Security-Policy: frame-ancestors 'self'` only on the routers of web pages: Supabase Storage sends a policy of its own, which a global one would replace.

**Check.** `curl -sI https://<host>/` for each host name.

### 32. A port scan from inside showed ports that were closed outside

**What happened.** The report listed Postgres, Redis, ClickHouse and Swarm ports as open to the internet. They were not: the scan ran on a server inside the private network.

**Fix.** Nothing to close, but look at it from both sides. The scan is right that any machine on the private network reaches all of them, so one compromised container host is enough. Limit the ports to the hosts that need them there as well.

**Check.** Probe the public addresses from a machine outside your network, over IPv4 and IPv6 ([23](#23-database-ports-that-the-firewall-closed-only-over-ipv4)).

## Before and after a deploy

- [ ] The deploy starts new containers beside the old ones, or the service runs one container and you deploy in a quiet period.
- [ ] Every web container has a health check.
- [ ] One router per host name, or a clear priority.
- [ ] A plan for the other build's script files during the overlap.
- [ ] Probed with two different builds and three or more probes at once.
- [ ] Auth settings: rate-limit header, code lifetime, redirect list, phone and anonymous sign-up, edge-function tokens.
- [ ] Storage answers carry `nosniff` and the sandbox policy.
- [ ] Admin screens are not public; the origin answers only the CDN.
- [ ] Ports you close were logged first.
- [ ] No published port you did not mean to publish; admin panels sit behind an access layer.
- [ ] OAuth client tokens are refused outside their resource server; one code gives one session.
- [ ] Realtime channels that carry private data are private, with a policy on `realtime.messages`.
- [ ] Admin and sign-in lists name people, not a domain; credentials are marked secret.
- [ ] `/metrics` and similar pages ask for a token; no extension in `public` can open connections.
- [ ] Dokploy runs with its own auth secret, and no app on the panel server keeps growing data in `/etc/dokploy`.
