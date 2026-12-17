"""Tests for supabase_db_authlog: which address a failed login is counted for.

The log lines are the ones Postgres 17 (Supabase image) and Supavisor wrote
for real attempts, with the addresses replaced.

Run: python3 -m unittest discover -s supabase/utils/fail2ban/tests
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import supabase_db_authlog as authlog  # noqa: E402

REAL = "8.8.4.4"
OTHER = "1.1.1.1"
DAY = "2026-12-17T09:56:"


def run(name, lines):
    """Feed (seconds, text) pairs to a collector and return what it wrote."""
    out = []
    collector = authlog.Collector(name, out.append)
    for seconds, text in lines:
        stamp, iso, rest = authlog.parse_docker_line(f"{DAY}{seconds:012.9f}Z {text}")
        collector.feed(stamp, iso, rest)
    collector.flush()
    return out


def pg(ip, tail, pid=8421):
    return f"{ip} 2026-12-17 09:56:09.770 UTC [{pid}] {tail}"


FAILED = 'postgres@postgres FATAL:  password authentication failed for user "postgres"'
DETAIL = 'postgres@postgres DETAIL:  Connection matched file "/etc/postgresql/pg_hba.conf" line 94'
POOLER_META = "project=t1 user=postgres region=local mode=session type=single"
POOLER_FAILED = '[error] ClientHandler: Exchange error: password authentication failed for user "postgres"'


class DockerLine(unittest.TestCase):
    def test_timestamp_and_text(self):
        stamp, iso, text = authlog.parse_docker_line("2026-12-17T09:56:09.770794026Z hello world")
        self.assertEqual(iso, "2026-12-17T09:56:09Z")
        self.assertAlmostEqual(stamp % 60, 9.770794026, places=5)
        self.assertEqual(text, "hello world")

    def test_line_without_timestamp(self):
        self.assertIsNone(authlog.parse_docker_line("no timestamp here"))


class Postgres(unittest.TestCase):
    def test_wrong_password_is_one_record(self):
        out = run("app-db", [(9.770794, pg(REAL, FAILED)), (9.770857, pg(REAL, DETAIL))])
        self.assertEqual(
            out, [f"{DAY}09Z app-db failed-login ip={REAL} via=db reason=password"]
        )

    def test_libpq_double_attempt_counts_once(self):
        out = run("app-db", [(9.77, pg(REAL, FAILED)), (9.95, pg(REAL, FAILED, pid=8422))])
        self.assertEqual(len(out), 1)

    def test_three_separate_guesses_are_three_records(self):
        lines = []
        for second in (10.0, 10.2, 20.0, 20.2, 30.0, 30.2):
            lines.append((second, pg(REAL, FAILED)))
        self.assertEqual(len(run("app-db", lines)), 3)

    def test_fast_guessing_is_not_folded_away(self):
        lines = [(10.0 + i * 0.05, pg(REAL, FAILED, pid=9000 + i)) for i in range(10)]
        self.assertEqual(len(run("app-db", lines)), 5)

    def test_private_and_docker_addresses_are_skipped(self):
        for address in ("10.0.1.51", "172.19.0.1", "192.168.1.5", "127.0.0.1"):
            self.assertEqual(run("app-db", [(9.77, pg(address, FAILED))]), [])

    def test_hba_rejection_counts(self):
        tail = 'FATAL:  no pg_hba.conf entry for host "8.8.4.4", user "x", database "y", no encryption'
        out = run("app-db", [(9.77, pg(REAL, tail))])
        self.assertEqual(out, [f"{DAY}09Z app-db failed-login ip={REAL} via=db reason=hba"])

    def test_other_log_lines_are_ignored(self):
        out = run("app-db", [(9.77, pg(REAL, "postgres@postgres LOG:  statement: select 1"))])
        self.assertEqual(out, [])

    def test_line_break_in_database_name_counts_for_the_real_address(self):
        # database name "postgres\n<made-up line>": the server prefix is cut by the
        # line break and the client text starts a line of its own
        forged = f"{OTHER} 2026-12-17 09:56:09.770 UTC [1] a@b"
        out = run(
            "app-db",
            [
                (9.770794, pg(REAL, "postgres@postgres")),
                (9.770857, f'{forged} FATAL:  password authentication failed for user "postgres"'),
                (9.770867, pg(REAL, "postgres@postgres")),
                (9.770877, f"{forged} DETAIL:  Connection matched file"),
            ],
        )
        self.assertEqual(out, [f"{DAY}09Z app-db failed-login ip={REAL} via=db reason=password"])

    def test_made_up_complete_line_does_not_hide_the_real_address(self):
        # database name 'd LOG:  hi\n<made-up line>': the first line looks complete
        out = run(
            "app-db",
            [
                (9.770794, pg(REAL, "postgres@d LOG:  hi")),
                (9.770857, pg(OTHER, FAILED, pid=1)),
            ],
        )
        self.assertEqual(out, [f"{DAY}09Z app-db failed-login ip={REAL} via=db reason=password"])


class Pooler(unittest.TestCase):
    def line(self, ip, message=POOLER_FAILED, app="psql", meta=POOLER_META):
        return f"09:56:18.579 {meta} app_name={app} peer_ip={ip} {message}"

    def test_wrong_password(self):
        out = run("app-pooler", [(18.58, self.line(REAL))])
        self.assertEqual(
            out, [f"{DAY}18Z app-pooler failed-login ip={REAL} via=pooler reason=password"]
        )

    def test_three_error_lines_of_one_attempt_count_once(self):
        other = "[error] ClientHandler: Auth secrets check error: %Supavisor.Errors.AuthQueryError{}"
        out = run(
            "app-pooler",
            [
                (20.5220, self.line(REAL, "[error] One-off user secret fetch failed: x")),
                (20.5225, self.line(REAL, other)),
                (20.5226, self.line(REAL)),
            ],
        )
        self.assertEqual(len(out), 1)

    def test_unknown_user_and_missing_tenant(self):
        user = "[error] ClientHandler: (EAUTHQUERY) user not found in the database"
        tenant = (
            "[error] ClientHandler: (ENOIDENTIFIER) no tenant identifier provided"
            " (external_id or sni_hostname required)"
        )
        missing = "[error] ClientHandler: (ENOTFOUND) tenant/user postgres.nosuch not found"
        self.assertIn("reason=user", run("app-pooler", [(1.0, self.line(REAL, user))])[0])
        self.assertIn(
            "reason=tenant",
            run("app-pooler", [(1.0, self.line(REAL, tenant, meta="user=postgres region=local"))])[0],
        )
        self.assertIn("reason=tenant", run("app-pooler", [(1.0, self.line(REAL, missing))])[0])

    def test_info_lines_are_ignored(self):
        info = "[info] SecretChecker not started, using a one-off auth_query connection"
        self.assertEqual(run("app-pooler", [(1.0, self.line(REAL, info))]), [])

    def test_made_up_peer_ip_in_application_name(self):
        app = f"app peer_ip={OTHER} {POOLER_FAILED}"
        out = run("app-pooler", [(18.58, self.line(REAL, app=app))])
        self.assertEqual(
            out, [f"{DAY}18Z app-pooler failed-login ip={REAL} via=pooler reason=password"]
        )

    def test_line_break_in_application_name(self):
        # application name "app\n<made-up complete line>\nrest"
        out = run(
            "app-pooler",
            [
                (20.522604, f"09:56:20.522 {POOLER_META} app_name=app"),
                (20.522620, self.line(OTHER)),
                (20.522636, f"rest peer_ip={REAL} {POOLER_FAILED}"),
            ],
        )
        self.assertEqual(
            out, [f"{DAY}20Z app-pooler failed-login ip={REAL} via=pooler reason=password"]
        )

    def test_made_up_peer_ip_in_unknown_tenant_name_is_not_counted(self):
        name = f"a peer_ip={OTHER} [error] ClientHandler: (ENOTFOUND) tenant/user b"
        message = f"[error] ClientHandler: (ENOTFOUND) tenant/user {name} not found"
        self.assertEqual(run("app-pooler", [(1.0, self.line(REAL, message))]), [])


class Names(unittest.TestCase):
    def test_default_container_pattern(self):
        for name in (
            "runday-supabase-prod-db",
            "runday-supabase-prod-pooler",
            "project-supabase-abc123-supabase-db-1",
            "supabase-pooler",
            "db",
        ):
            self.assertTrue(authlog.CONTAINER_RE.search(name), name)
        for name in ("app-db-init", "app-db-jwt-reset", "app-kong", "mydb", "app-studio"):
            self.assertFalse(authlog.CONTAINER_RE.search(name), name)


if __name__ == "__main__":
    unittest.main()
