import os
import subprocess
import unittest

INSTALL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "install.sh")

FIFTEEN = ",".join(str(5432 + i) for i in range(15))
SIXTEEN = ",".join(str(5432 + i) for i in range(16))


def run_install(ports):
    return subprocess.run(
        ["bash", INSTALL, "--ports", ports],
        capture_output=True,
        text=True,
        timeout=30,
    )


# As root the script would get past validation and really install.
@unittest.skipIf(os.geteuid() == 0, "must run as a non-root user")
class PortValidationTest(unittest.TestCase):
    def test_rejects_invalid_lists(self):
        for ports in ("0", "65536", SIXTEEN, "", "5432,,6543", "5432;rm"):
            with self.subTest(ports=ports):
                result = run_install(ports)
                self.assertEqual(result.returncode, 2)
                self.assertIn("--ports", result.stderr)
                self.assertNotIn("run as root", result.stderr)
                self.assertEqual(result.stdout, "")

    def test_accepts_valid_lists(self):
        for ports in ("1", "65535", "5432,6543", FIFTEEN):
            with self.subTest(ports=ports):
                result = run_install(ports)
                self.assertEqual(result.returncode, 1)
                self.assertIn("run as root", result.stderr)


if __name__ == "__main__":
    unittest.main()
