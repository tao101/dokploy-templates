# Brute-force protection for published database ports

When `DB_BIND_ADDRESS` is not `127.0.0.1`, the Postgres port and the two Supavisor ports can be reached from other machines, and the database password is the only thing in front of them. This kit bans an address after **3 wrong logins in 10 minutes**, for 1 hour, on the database ports only.

It is a second layer. Keeping the ports on `127.0.0.1` or a private address, or a firewall outside the server, is still the better protection (see [Database ports](../../README.md#database-ports)).

## What it installs

| Piece | Where | What it does |
|-------|-------|--------------|
| `supabase-db-authlog` | `/usr/local/sbin`, systemd service | Follows the logs of the `*-db` and `*-pooler` containers and writes one line per failed login to `/var/log/supabase-db-auth.log` |
| filter `supabase-db` | `/etc/fail2ban/filter.d` | Reads that file |
| jail `supabase-db` | `/etc/fail2ban/jail.d/supabase-db.local` | 3 failures in 10 minutes, ban for 1 hour in the `DOCKER-USER` chain, TCP ports 5432 and 6543 inside the containers (`--ports`) |
| logrotate rule | `/etc/logrotate.d` | Weekly, 8 files |
| fail2ban boot order | `/etc/systemd/system/fail2ban.service.d/supabase-db.conf` | Starts fail2ban after Docker, so bans still running at a reboot go back into `DOCKER-USER` |

One install covers every Supabase stack on the server. A stack deployed later is picked up within 10 seconds, and so is a container that was redeployed: the collector follows containers by name, not by id.

## Install

fail2ban itself comes from [`SERVER-SETUP.md`](../../../SERVER-SETUP.md#fail2ban). Then, on the server:

```bash
cd supabase/utils/fail2ban
sudo ./install.sh --ignoreip "203.0.113.10 203.0.113.11"
```

`--ignoreip` takes the public addresses that must never be banned: your other servers, CI, an office with a fixed address. The server itself, private networks and Docker networks are always ignored. Later changes go in `/etc/fail2ban/jail.d/supabase-db.local`, followed by `sudo fail2ban-client reload supabase-db`.

`--ports` takes the database ports a ban blocks, as they are **inside** the containers, not the published ones; the default is `5432,6543`. Postgres listens on the stack's `POSTGRES_PORT`, so 5432 only changes when `POSTGRES_PORT` was changed in the stack's env. A stack with another `POSTGRES_PORT` needs that port in the list, for example `--ports "5432,5433,6543"`, or direct logins to it are counted but never blocked. Like `--ignoreip`, it is only used when the jail file does not exist yet.

## Check that it works

From a machine that is **not** on the ignore list, enter a wrong password three times, a few seconds apart:

```bash
PGPASSWORD=wrong psql "host=YOUR_SERVER port=YOUR_DIRECT_PORT user=postgres dbname=postgres" -c "select 1"
```

The first three attempts answer `password authentication failed`. The fourth times out. On the server:

```bash
sudo fail2ban-client status supabase-db          # the address is under "Banned IP list"
sudo tail /var/log/supabase-db-auth.log          # one line per wrong login
sudo fail2ban-client set supabase-db unbanip ADDRESS
```

A ban only shows in `fail2ban-client status` and in a connection that times out. Do the test once after the install and again after an upgrade of Postgres or Supavisor: if their log format changes, the collector stops seeing failures and nothing else will tell you.

## What counts as a failed login

- Postgres: a wrong password, an unknown user, a connection that `pg_hba.conf` refuses.
- Supavisor: a wrong password, an unknown user, an unknown tenant, a user name without a tenant.

`psql` and other libpq clients try a password twice (with TLS, then without), which writes two log entries. The collector counts that pair once, so three wrong passwords are three failures whatever the client.

Lines written within 5 ms of each other are treated as one write. For Postgres one failure is counted per run of lines, for the first address the server wrote; for Supavisor a failure is counted only when the failure line is followed by a pause.

Failures from private and Docker addresses are not written: they come from other containers on the server.

## Limits

- **IPv6.** Docker publishes ports on IPv6 too, and for a container on an IPv4-only network it hides the client address behind the bridge gateway. Such a login cannot be attributed, so it is never banned. If the server has a public IPv6 address, close the published database ports for IPv6 (replace the ports with your published ones and make the rule persistent):

  ```bash
  sudo ip6tables -I INPUT -p tcp -m multiport --dports 5432,5433,6543 -j DROP
  ```

- **The ban covers the database ports of every stack on the server**, because the ports inside the containers are the same for every stack: 5432 and 6543, unless a stack changed its `POSTGRES_PORT` (see `--ports`). An address banned for wrong logins on a staging database cannot reach the production database either until the ban ends.
- **Log text is partly chosen by the client.** User, database and application names are written to the log as sent, line breaks included. The collector only takes the address from the part of an entry the server writes itself, and the tests in `tests/` cover the known ways to forge one. Treat the ignore list as the guarantee: an address on it cannot be banned whatever the log says.
- **Busy logs.** Two clients whose log lines fall within the same 5 ms are counted as one, for the first address (Postgres), and a Supavisor failure that is directly followed by another log line is not counted. A client that keeps the log busy without a 5 ms pause is counted once per run (Postgres) or not until the next pause (Supavisor). This is the price of never trusting text the client can put in the log.
- **Only the exact failure messages count.** A failure is recorded when the log line ends with the message in the form Postgres or Supavisor writes it. This keeps a logged-in client from faking a failure inside an error message or a logged statement. The price: a failed login for a role or database whose name contains a double quote is not recorded, and neither is a `pg_hba.conf` rejection whose database name contains a line break. A logged-in client that makes the server log a line ending with the exact failure text gets a record against its own address.
- **Clock set back.** The collector skips log lines that are not newer than the newest line it has read, so that a reconnect does not count old lines twice. If the server clock is set back, failed logins are not counted until the clock has passed the old time again.
- **Restarts.** Log lines written while the collector is stopped or restarting are not read.
- **Other databases are not covered.** The official `postgres` image does not log the client address by default, and MySQL, Redis and ClickHouse are not read at all. A container that matches the name pattern but does not log the client address at the start of each entry is followed but never produces a record.

## Tests

```bash
python3 -m unittest discover -s supabase/utils/fail2ban/tests
```

## Remove

```bash
sudo systemctl disable --now supabase-db-authlog
sudo rm /etc/systemd/system/supabase-db-authlog.service /usr/local/sbin/supabase-db-authlog \
        /etc/fail2ban/jail.d/supabase-db.local /etc/fail2ban/filter.d/supabase-db.conf \
        /etc/logrotate.d/supabase-db-auth /etc/systemd/system/fail2ban.service.d/supabase-db.conf
sudo systemctl daemon-reload && sudo fail2ban-client reload
```
