#!/usr/bin/env python3
"""Collect failed database logins of the Supabase containers on this host.

Postgres and Supavisor write a failed login to the container log together with
the client address. This program follows those container logs and writes one
line per failed login to AUTHLOG_FILE, in a fixed format that the fail2ban
filter `supabase-db` reads:

    2026-01-31T12:00:00Z <container> failed-login ip=<address> via=<db|pooler> reason=<word>

Why not point fail2ban at the container logs directly:

* the json log of a container lives under its id, which changes at every
  redeploy, so a jail would silently lose its log;
* the log text contains values the client chooses (user, database and
  application name, line breaks included), so a line cannot be trusted on its
  own. The rules in `db_failure` and `pooler_failure` decide which address a
  failed login belongs to.

Settings (environment):

    AUTHLOG_FILE          output file (default /var/log/supabase-db-auth.log)
    AUTHLOG_CONTAINERS    regex for the container names to follow
    AUTHLOG_PRIVATE       1 = also write failures from private addresses
    AUTHLOG_SCAN_SECONDS  how often to look for new containers (default 10)
"""

import datetime
import ipaddress
import os
import re
import select
import subprocess
import sys
import threading
import time

OUT_FILE = os.environ.get("AUTHLOG_FILE", "/var/log/supabase-db-auth.log")
CONTAINER_RE = re.compile(
    os.environ.get("AUTHLOG_CONTAINERS", r"(?:^|[-_.])(?:db|pooler)(?:-\d+)?$")
)
LOG_PRIVATE = os.environ.get("AUTHLOG_PRIVATE", "0") == "1"
SCAN_SECONDS = float(os.environ.get("AUTHLOG_SCAN_SECONDS", "10"))

# Lines that reach the log in one write carry almost the same Docker timestamp
# (tens of microseconds apart). Lines closer than BURST_GAP belong to one run,
# and only a pause longer than BURST_GAP is known to be the end of a write:
# lines the client makes up always sit inside one write of the server.
# A Postgres run is judged on its first BURST_MAX only, and its later lines are
# ignored until the next pause, because a line there may be made up and start
# with a prefix of the client's choosing. A Supavisor run is judged on its last
# line only, because made-up lines come before the line the server ends with.
BURST_GAP = 0.005
BURST_MAX = 0.2
# libpq clients with sslmode=prefer try twice per password (TLS, then plain).
# A second failure of the same address within PAIR_SECONDS is folded into the
# first, once, so one wrong password is one line.
PAIR_SECONDS = 1.0

# `docker logs -t` puts an RFC 3339 timestamp in front of every line.
DOCKER_TS_RE = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?Z ?")

# Supabase's Postgres uses log_line_prefix '%h %m [%p] %q%u@%d '. The address,
# the time and the process id come first and are written by the server.
PG_PREFIX_RE = re.compile(
    r"^(?P<ip>[0-9A-Fa-f:.]+) \d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d+)? \S+ \[\d+\] "
)
# The failure text must end the line in the exact form Postgres writes it. A
# value that an error message echoes is wrapped in double quotes and a logged
# statement goes on after it, so neither ends the line this way.
PG_FAILURE_RE = re.compile(
    r'(?:^| )FATAL:  (?:(?P<password>password authentication failed for user "[^"]*")'
    r"|(?P<hba>(?:(?:no pg_hba\.conf entry|pg_hba\.conf rejects connection)"
    r' for host "[^"]*", user "[^"]*", database "[^"]*"'
    r"|(?:no pg_hba\.conf entry for replication connection from"
    r"|pg_hba\.conf rejects replication connection for)"
    r' host "[^"]*", user "[^"]*")'
    r"(?:, (?:SSL|GSS|no) encryption)?))$"
)

# Supavisor writes `key=value` metadata, then `peer_ip=<address> [level] text`.
# The messages below end the line, and the first three hold no text chosen by
# the client, so the last `peer_ip=` in front of them is the real one.
POOLER_FIXED_RE = re.compile(
    r"^.* peer_ip=(?P<ip>[0-9A-Fa-f:.]+) \[error\] ClientHandler: (?:"
    r'(?P<password>Exchange error: password authentication failed for user "[^"]*")'
    r"|(?P<user>\(EAUTHQUERY\) user not found in the database)"
    r"|(?P<tenant>\(ENOIDENTIFIER\) no tenant identifier provided"
    r" \(external_id or sni_hostname required\))"
    r")$"
)
# This message repeats the name the client sent, so it is only used when the
# line holds a single `peer_ip=`.
POOLER_NOTFOUND_RE = re.compile(
    r"^.* peer_ip=(?P<ip>[0-9A-Fa-f:.]+) \[error\] ClientHandler: "
    r"\(ENOTFOUND\) tenant/user .* not found$"
)

# The service is the last part of the container name; the prefix in front of
# it is free to choose and may contain the word pooler.
POOLER_NAME_RE = re.compile(r"(?:^|[-_.])pooler(?:-\d+)?$")


def parse_docker_line(raw):
    """Split a `docker logs -t` line into (unix time, iso seconds, text)."""
    match = DOCKER_TS_RE.match(raw)
    if not match:
        return None
    seconds = datetime.datetime.strptime(match.group(1), "%Y-%m-%dT%H:%M:%S").replace(
        tzinfo=datetime.timezone.utc
    )
    fraction = float("0." + match.group(2)) if match.group(2) else 0.0
    return seconds.timestamp() + fraction, match.group(1) + "Z", raw[match.end():]


def db_failure(lines):
    """Failed login in a run of Postgres log lines, as (ip, reason) or None.

    Only the first BURST_MAX of a run is passed in. The user and database name of a login are part of the log prefix and may
    contain line breaks, so every line after the first can be made up by the
    client. The start of the first line of a run that began after a pause
    cannot: it is the prefix the server writes before any client text. A run
    that reports a failed login is therefore counted once, for the first
    address the server wrote. When the first line does not start with an
    address, as with a Postgres that does not log it, nothing is counted.

    A client that is already logged in and can make the server log a line
    that ends with the exact failure text still gets a record for its own
    address.
    """
    reason = None
    for text in lines:
        match = PG_FAILURE_RE.search(text)
        if match:
            reason = "password" if match.group("password") else "hba"
            break
    if reason is None:
        return None
    prefix = PG_PREFIX_RE.match(lines[0])
    if prefix:
        return prefix.group("ip"), reason
    return None


def pooler_failure(lines):
    """Failed login in a run of Supavisor log lines, as (ip, reason) or None.

    The application name is client text in front of the real `peer_ip=` and
    may contain line breaks, so made-up lines can only come before the line
    the server ends the message with. Only the last line of a run that ended
    with a pause is the server's own; when it is not a failure, an earlier
    line that looks like one is client text and nothing is counted.
    """
    text = lines[-1]
    match = POOLER_FIXED_RE.match(text)
    if match:
        reason = "password" if match.group("password") else (
            "user" if match.group("user") else "tenant"
        )
        return match.group("ip"), reason
    if text.count(" peer_ip=") == 1:
        match = POOLER_NOTFOUND_RE.match(text)
        if match:
            return match.group("ip"), "tenant"
    return None


def is_bannable(address):
    """True for a public address. Private, loopback and Docker addresses are
    other containers or the Docker proxy and must never reach the jail."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return LOG_PRIVATE or ip.is_global


class Collector:
    """Turns the log lines of one container into failed-login records."""

    def __init__(self, name, emit):
        self.name = name
        self.kind = "pooler" if POOLER_NAME_RE.search(name) else "db"
        self.emit = emit
        self.burst = []
        self.burst_first = 0.0
        self.burst_last = 0.0
        self.burst_iso = ""
        self.judged = False
        self.last_counted = {}

    def feed(self, stamp, iso, text):
        if stamp - self.burst_last > BURST_GAP:
            self.flush()
            self.judged = False
        elif self.kind == "db" and self.burst and stamp - self.burst_first > BURST_MAX:
            self.flush()
        self.burst_last = stamp
        if self.kind == "pooler":
            # Only the last line of a run is ever judged, so it is all we keep.
            self.burst = [text]
            self.burst_first = stamp
            self.burst_iso = iso
            return
        # A Postgres run is judged once; what follows up to the next pause may
        # start with a made-up prefix and is never counted.
        if self.judged:
            return
        if not self.burst:
            self.burst_first = stamp
            self.burst_iso = iso
        self.burst.append(text)

    def flush(self):
        if not self.burst:
            return
        lines, stamp, iso = self.burst, self.burst_first, self.burst_iso
        self.burst = []
        self.judged = True
        found = db_failure(lines) if self.kind == "db" else pooler_failure(lines)
        if not found:
            return
        address, reason = found
        if not is_bannable(address):
            return
        previous = self.last_counted.get(address)
        if previous and not previous[1] and 0 <= stamp - previous[0] <= PAIR_SECONDS:
            self.last_counted[address] = (previous[0], True)
            return
        self.last_counted[address] = (stamp, False)
        if len(self.last_counted) > 10000:
            self.last_counted.clear()
        self.emit(f"{iso} {self.name} failed-login ip={address} via={self.kind} reason={reason}")


_write_lock = threading.Lock()


def write_record(record):
    with _write_lock:
        with open(OUT_FILE, "a", encoding="ascii", errors="replace") as handle:
            handle.write(record + "\n")
    print(record, flush=True)


def follow(name, since, last_seen):
    """Follow one container until its log stream ends."""
    collector = Collector(name, write_record)
    process = subprocess.Popen(
        ["docker", "logs", "--follow", "--timestamps", "--since", since, name],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    descriptor = process.stdout.fileno()
    pending = b""
    # Container output always carries a Docker timestamp, so a line without
    # one is Docker's own message, kept to say why the stream ended.
    untimed = ""
    killed = False
    ended = False
    # Set once an oversized line was cut off: the rest of it, up to its line
    # break, is client text and may start with a made-up Docker timestamp.
    discarding = False
    try:
        while True:
            readable, _, _ = select.select([descriptor], [], [], 0.1)
            if not readable:
                collector.flush()
                continue
            # The stream has ended only when the pipe is closed and empty. A
            # Docker process that has exited may still have output waiting in
            # the pipe, so its exit is never taken as the end.
            chunk = os.read(descriptor, 65536)
            if chunk:
                pending += chunk
                *complete, pending = pending.split(b"\n")
            else:
                # A last line without a line break is still a whole line.
                ended = True
                complete, pending = [pending], b""
            if discarding and complete:
                complete = complete[1:]
                discarding = False
            for raw in complete:
                line = raw.decode("utf-8", "replace").rstrip("\r")
                parsed = parse_docker_line(line)
                if not parsed:
                    if line:
                        untimed = re.sub(r"[\x00-\x1f\x7f]", "?", line[:200])
                    continue
                stamp, iso, text = parsed
                if stamp <= last_seen.get(name, 0.0):
                    continue
                last_seen[name] = stamp
                collector.feed(stamp, iso, text)
            if ended:
                break
            if len(pending) > 1 << 20:
                pending = b""
                discarding = True
    finally:
        collector.flush()
        # The stream can close a moment before Docker has exited, so a stream
        # that ended on its own gets a short wait before being treated as stuck.
        if ended:
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        if process.poll() is None:
            process.kill()
            killed = True
        process.wait()
        process.stdout.close()
    if not killed and process.returncode != 0:
        print(f"docker logs {name} ended with status {process.returncode}: {untimed}", flush=True)
    print(f"stopped following {name}", flush=True)


def running_containers():
    result = subprocess.run(
        ["docker", "ps", "--format", "{{.Names}}"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if result.returncode != 0:
        print(f"docker ps failed: {result.stderr.strip()[:200]}", flush=True)
        return []
    return [name for name in result.stdout.split() if CONTAINER_RE.search(name)]


def main():
    started = time.time()
    last_seen = {}
    threads = {}
    print(f"writing failed logins to {OUT_FILE}", flush=True)
    while True:
        try:
            names = running_containers()
        except (OSError, subprocess.SubprocessError) as error:
            print(f"docker ps failed: {error}", flush=True)
            names = []
        for name in names:
            thread = threads.get(name)
            if thread and thread.is_alive():
                continue
            since = f"{last_seen.get(name, started):.6f}"
            thread = threading.Thread(target=follow, args=(name, since, last_seen), daemon=True)
            thread.start()
            threads[name] = thread
            print(f"following {name}", flush=True)
        time.sleep(SCAN_SECONDS)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
