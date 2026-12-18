"""Exercise tag selection before building or publishing any assets."""
import unittest

from release import previous, validate


class ReleaseTest(unittest.TestCase):
    def test_valid(self):
        for tag in ("0.0.0", "0.0.1", "0.2.10", "10.20.300"):
            validate(tag, f"project(cpymacs VERSION {tag} LANGUAGES C)")

    def test_invalid(self):
        for tag in ("", "v0.2.10", "00.2.10", "0.02.10", "0.2.010", "0.2.10-1",
                    "0.2.10\n", " 0.2.10", "0.2.10+g", "0/2/10", "0.2.x", "0.2",
                    "0.2.10.0", "0.2.１０", "0.2.10$(false)"):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                validate(tag, f"project(cpymacs VERSION {tag} LANGUAGES C)")

    def test_mismatch(self):
        for source in ("", "project(cpymacs VERSION 0.2.9 LANGUAGES C)"):
            with self.assertRaises(ValueError):
                validate("0.2.10", source)

    def test_order(self):
        releases = ("0.2.9\tcpymacs_0.2.9-12_amd64.deb\tcpymacs_0.2.9-2_amd64.deb\n"
                    "0.2.8\tcpymacs_0.2.8-21_amd64.deb\n"
                    "0.2.10\tcpymacs_0.2.10-1_amd64.deb\n"
                    "0.3.0\tcpymacs_0.3.0-1_arm64.deb\n")
        self.assertEqual(previous("0.2.10", releases), ("0.2.9", "cpymacs_0.2.9-12_amd64.deb"))
        self.assertIsNone(previous("0.2.8", releases))


if __name__ == "__main__":
    unittest.main()
