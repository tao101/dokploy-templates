"""Tests for supabase_db_authlog: which address a failed login is counted for.

The log lines are the ones Postgres 17 (Supabase image) and Supavisor wrote
for real attempts, with the addresses replaced.

Run: python3 -m unittest discover -s supabase/utils/fail2ban/tests
"""

import contextlib
import io
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

# The module reads its settings when it is imported; the tests check the
# defaults, whatever the caller's shell has set.
for _key in [key for key in os.environ if key.startswith("AUTHLOG_")]:
    del os.environ[_key]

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

    def test_private_address_is_written_when_enabled(self):
        with mock.patch.object(authlog, "LOG_PRIVATE", True):
            out = run("app-db", [(9.77, pg("10.0.1.51", FAILED))])
        self.assertEqual(
            out, [f"{DAY}09Z app-db failed-login ip=10.0.1.51 via=db reason=password"]
        )

    def test_hba_rejection_counts(self):
        tail = 'FATAL:  no pg_hba.conf entry for host "8.8.4.4", user "x", database "y", no encryption'
        out = run("app-db", [(9.77, pg(REAL, tail))])
        self.assertEqual(out, [f"{DAY}09Z app-db failed-login ip={REAL} via=db reason=hba"])

    def test_hba_replication_rejection_counts(self):
        tail = (
            'x@[unknown] FATAL:  no pg_hba.conf entry for replication connection'
            ' from host "8.8.4.4", user "x", no encryption'
        )
        out = run("app-db", [(9.77, pg(REAL, tail))])
        self.assertEqual(out, [f"{DAY}09Z app-db failed-login ip={REAL} via=db reason=hba"])

    def test_hba_replication_reject_line_counts(self):
        tail = (
            'x@[unknown] FATAL:  pg_hba.conf rejects replication connection'
            ' for host "8.8.4.4", user "x", SSL encryption'
        )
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

    def test_error_that_echoes_the_failure_text_is_not_counted(self):
        value = "FATAL:  password authentication failed for user x"
        out = run(
            "app-db",
            [
                (9.770794, pg(REAL, f'app@postgres ERROR:  invalid input syntax for type integer: "{value}"')),
                (9.770857, pg(REAL, f"app@postgres STATEMENT:  select '{value}'::int")),
            ],
        )
        self.assertEqual(out, [])

    def test_echoed_failure_text_with_a_quoted_user_is_not_counted(self):
        value = 'FATAL:  password authentication failed for user "x"'
        out = run(
            "app-db",
            [(9.77, pg(REAL, f'app@postgres ERROR:  invalid input syntax for type integer: "{value}"'))],
        )
        self.assertEqual(out, [])

    def test_log_word_in_database_name_does_not_hide_a_wrong_password(self):
        tail = 'postgres@d LOG:  x FATAL:  password authentication failed for user "postgres"'
        out = run("app-db", [(9.77, pg(REAL, tail))])
        self.assertEqual(out, [f"{DAY}09Z app-db failed-login ip={REAL} via=db reason=password"])

    def test_line_break_in_database_name_with_a_real_user(self):
        # database name "post\ngres": the failure text starts a line of its own
        out = run(
            "app-db",
            [
                (9.770794, pg(REAL, "postgres@post")),
                (9.770857, 'gres FATAL:  password authentication failed for user "postgres"'),
            ],
        )
        self.assertEqual(out, [f"{DAY}09Z app-db failed-login ip={REAL} via=db reason=password"])

    def test_postgres_without_address_in_prefix_is_never_counted(self):
        # stock Postgres prefix '%m [%p] ' and user name 'x"\n<made-up line>':
        # only the second line starts with an address, and the client wrote it
        out = run(
            "app-db",
            [
                (9.770794, '2026-12-17 09:56:09.770 UTC [8421] FATAL:  password authentication failed for user "x"'),
                (9.770857, f'{OTHER} 2026-01-01 00:00:00 U [1] "'),
            ],
        )
        self.assertEqual(out, [])
        out = run(
            "app-db",
            [
                (9.770794, '2026-12-17 09:56:09.770 UTC [8421] FATAL:  password authentication failed for user "x"'),
                (9.770857, pg(OTHER, FAILED, pid=1)),
            ],
        )
        self.assertEqual(out, [])

    def long_run(self, start):
        # one run with a line every millisecond for half a second; after the
        # 200 ms mark every line carries a made-up prefix for OTHER
        lines = [(start, pg(REAL, FAILED))]
        for i in range(1, 500):
            second = start + i * 0.001
            if i * 0.001 < authlog.BURST_MAX:
                lines.append((second, pg(REAL, "postgres@postgres")))
            else:
                lines.append((second, pg(OTHER, FAILED, pid=1)))
        return lines

    def test_lines_after_burst_max_of_a_run_are_not_counted(self):
        out = run("app-db", self.long_run(10.0))
        self.assertEqual(out, [f"{DAY}10Z app-db failed-login ip={REAL} via=db reason=password"])

    def test_failure_after_burst_max_of_a_quiet_run_is_not_counted(self):
        # the first BURST_MAX of the run holds no failure, so a failure line
        # later in the same run may be made up and is never counted
        lines = []
        for i in range(500):
            second = 10.0 + i * 0.001
            if i * 0.001 <= authlog.BURST_MAX:
                lines.append((second, pg(REAL, "postgres@postgres LOG:  connection received")))
            else:
                lines.append((second, pg(REAL, FAILED)))
        self.assertEqual(run("app-db", lines), [])

    def test_run_after_a_pause_is_counted_again(self):
        out = run("app-db", self.long_run(10.0) + [(12.0, pg(REAL, FAILED))])
        self.assertEqual(
            out,
            [
                f"{DAY}10Z app-db failed-login ip={REAL} via=db reason=password",
                f"{DAY}12Z app-db failed-login ip={REAL} via=db reason=password",
            ],
        )


class Pooler(unittest.TestCase):
    def line(self, ip, message=POOLER_FAILED, app="psql", meta=POOLER_META):
        return f"09:56:18.579 {meta} app_name={app} peer_ip={ip} {message}"

    def test_wrong_password(self):
        out = run("app-pooler", [(18.58, self.line(REAL))])
        self.assertEqual(
            out, [f"{DAY}18Z app-pooler failed-login ip={REAL} via=pooler reason=password"]
        )

    def test_wrong_password_for_a_role_with_a_space(self):
        message = '[error] ClientHandler: Exchange error: password authentication failed for user "report reader"'
        out = run("app-pooler", [(18.58, self.line(REAL, message))])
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

    def test_made_up_failure_before_a_real_non_failure_ending(self):
        # application name "x\n<made-up failure for OTHER>\nz"
        endings = (
            "[error] ClientHandler: (ENOTFOUND) tenant/user postgres.a peer_ip=b not found",
            "[info] SecretChecker not started, using a one-off auth_query connection",
        )
        for ending in endings:
            out = run(
                "app-pooler",
                [
                    (20.522604, f"09:56:20.522 {POOLER_META} app_name=x"),
                    (20.522620, f"y peer_ip={OTHER} {POOLER_FAILED}"),
                    (20.522636, f"z peer_ip={REAL} {ending}"),
                ],
            )
            self.assertEqual(out, [], ending)

    def long_run(self, start):
        # many made-up failure lines for OTHER, one every millisecond for half a
        # second, ended by a real line that is not a failure
        lines = [(start, f"09:56:20.522 {POOLER_META} app_name=x")]
        for i in range(1, 500):
            lines.append((start + i * 0.001, f"y peer_ip={OTHER} {POOLER_FAILED}"))
        info = "[info] SecretChecker not started, using a one-off auth_query connection"
        lines.append((start + 0.5, f"z peer_ip={REAL} {info}"))
        return lines

    def test_long_run_of_made_up_failures_is_not_counted(self):
        self.assertEqual(run("app-pooler", self.long_run(20.0)), [])

    def test_real_failure_after_a_long_run_is_counted(self):
        out = run("app-pooler", self.long_run(20.0) + [(22.0, self.line(REAL))])
        self.assertEqual(
            out, [f"{DAY}22Z app-pooler failed-login ip={REAL} via=pooler reason=password"]
        )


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

    def test_service_comes_from_the_end_of_the_name(self):
        self.assertEqual(authlog.Collector("pooler-prod-db", print).kind, "db")
        self.assertEqual(authlog.Collector("x-pooler-1", print).kind, "pooler")
        out = run("pooler-prod-db", [(9.77, pg(REAL, FAILED))])
        self.assertEqual(
            out, [f"{DAY}09Z pooler-prod-db failed-login ip={REAL} via=db reason=password"]
        )


class Discovery(unittest.TestCase):
    def test_failed_docker_ps_is_reported(self):
        result = subprocess.CompletedProcess(["docker"], 1, stdout="", stderr="Cannot connect\n")
        printed = io.StringIO()
        with mock.patch.object(authlog.subprocess, "run", return_value=result):
            with contextlib.redirect_stdout(printed):
                names = authlog.running_containers()
        self.assertEqual(names, [])
        self.assertIn("docker ps failed: Cannot connect", printed.getvalue())

    def test_docker_ps_that_cannot_run_raises(self):
        # main catches these and scans again later
        for error in (OSError("no docker"), subprocess.TimeoutExpired(["docker"], 30)):
            with mock.patch.object(authlog.subprocess, "run", side_effect=error):
                with self.assertRaises(type(error)):
                    authlog.running_containers()

    def test_only_matching_names_are_returned(self):
        result = subprocess.CompletedProcess(
            ["docker"], 0, stdout="app-db\napp-kong\napp-pooler\napp-db-init\n", stderr=""
        )
        with mock.patch.object(authlog.subprocess, "run", return_value=result):
            self.assertEqual(authlog.running_containers(), ["app-db", "app-pooler"])


class Follow(unittest.TestCase):
    def test_docker_logs_failure_is_reported(self):
        script = (
            "import sys; print('Error response from daemon: configured logging driver"
            " does not support reading'); sys.exit(1)"
        )
        real_popen = subprocess.Popen

        def fake_popen(args, **kwargs):
            return real_popen([sys.executable, "-c", script], **kwargs)

        printed = io.StringIO()
        with mock.patch.object(authlog.subprocess, "Popen", fake_popen):
            with contextlib.redirect_stdout(printed):
                authlog.follow("app-db", "0", {})
        self.assertIn(
            "docker logs app-db ended with status 1: Error response from daemon:"
            " configured logging driver does not support reading",
            printed.getvalue(),
        )

    def test_output_left_when_docker_logs_exits_is_read(self):
        # the last lines and the exit come together, so they are still in the
        # pipe when the process is already gone
        failure = f"{DAY}09.770794026Z {pg(REAL, FAILED)}"
        script = (
            f"import sys; print({failure!r}); print('Error response from daemon: No such"
            " container: app-db'); sys.exit(1)"
        )
        real_popen = subprocess.Popen

        def fake_popen(args, **kwargs):
            return real_popen([sys.executable, "-c", script], **kwargs)

        records = []
        printed = io.StringIO()
        with mock.patch.object(authlog.subprocess, "Popen", fake_popen):
            with mock.patch.object(authlog, "write_record", records.append):
                with contextlib.redirect_stdout(printed):
                    authlog.follow("app-db", "0", {})
        self.assertEqual(
            records, [f"{DAY}09Z app-db failed-login ip={REAL} via=db reason=password"]
        )
        self.assertIn(
            "docker logs app-db ended with status 1: Error response from daemon:"
            " No such container: app-db",
            printed.getvalue(),
        )

    def test_last_line_without_line_break_is_read(self):
        failure = f"{DAY}09.770794026Z {pg(REAL, FAILED)}"
        script = f"import sys; sys.stdout.write({failure!r}); sys.exit(0)"
        real_popen = subprocess.Popen

        def fake_popen(args, **kwargs):
            return real_popen([sys.executable, "-c", script], **kwargs)

        records = []
        printed = io.StringIO()
        with mock.patch.object(authlog.subprocess, "Popen", fake_popen):
            with mock.patch.object(authlog, "write_record", records.append):
                with contextlib.redirect_stdout(printed):
                    authlog.follow("app-db", "0", {})
        self.assertEqual(
            records, [f"{DAY}09Z app-db failed-login ip={REAL} via=db reason=password"]
        )

    def test_failure_on_a_quiet_open_stream_is_written_before_it_ends(self):
        # the container stays up and logs nothing more, so the failure must be
        # written while the stream is still open, not only when it ends
        failure = f"{DAY}09.770794026Z {pg(REAL, FAILED)}"
        script = (
            f"import sys, time; print({failure!r}); sys.stdout.flush(); time.sleep(1)"
        )
        real_popen = subprocess.Popen

        def fake_popen(args, **kwargs):
            return real_popen([sys.executable, "-c", script], **kwargs)

        records = []
        printed = io.StringIO()
        with mock.patch.object(authlog.subprocess, "Popen", fake_popen):
            with mock.patch.object(
                authlog, "write_record", lambda record: records.append((time.monotonic(), record))
            ):
                with contextlib.redirect_stdout(printed):
                    authlog.follow("app-db", "0", {})
        ended = time.monotonic()
        self.assertEqual(
            [record for _, record in records],
            [f"{DAY}09Z app-db failed-login ip={REAL} via=db reason=password"],
        )
        self.assertLess(records[0][0], ended - 0.5)

    def follow_output(self, padding, data):
        # the padding is built in the child: an argument that long is refused
        script = (
            f"import sys; sys.stdout.buffer.write(b'x' * {padding} + {data!r}); sys.exit(0)"
        )
        real_popen = subprocess.Popen

        def fake_popen(args, **kwargs):
            return real_popen([sys.executable, "-c", script], **kwargs)

        records = []
        printed = io.StringIO()
        with mock.patch.object(authlog.subprocess, "Popen", fake_popen):
            with mock.patch.object(authlog, "write_record", records.append):
                with contextlib.redirect_stdout(printed):
                    authlog.follow("app-db", "0", {})
        return records

    def test_rest_of_an_oversized_line_is_dropped(self):
        made_up = f"2099-01-01T00:00:00.000000000Z {pg(OTHER, FAILED)}"
        genuine = f"{DAY}12.000000000Z {pg(REAL, FAILED)}"
        data = made_up.encode() + b"\n" + genuine.encode() + b"\n"
        self.assertEqual(
            self.follow_output((1 << 20) + 100000, data),
            [f"{DAY}12Z app-db failed-login ip={REAL} via=db reason=password"],
        )

    def test_oversized_last_line_without_line_break_is_dropped(self):
        made_up = f"2099-01-01T00:00:00.000000000Z {pg(OTHER, FAILED)}"
        self.assertEqual(self.follow_output((1 << 20) + 100000, made_up.encode()), [])


if __name__ == "__main__":
    unittest.main()
