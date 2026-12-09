import os
import tempfile
import unittest
from pathlib import Path
from crawl_key_store import generate_key, read_key, write_key


class KeyTests(unittest.TestCase):
    def test_private_keys(self):
        with tempfile.TemporaryDirectory() as base:
            d = Path(base) / "source"
            d.mkdir(mode=0o700)
            dest = Path(base) / "dest"
            dest.mkdir(mode=0o700)
            a = generate_key(d, "session-a")
            b = generate_key(d, "session-b")
            self.assertNotEqual(read_key(d, "session-a"), read_key(d, "session-b"))
            self.assertEqual(a.stat().st_mode & 0o777, 0o600)
            write_key(dest, "session-a", read_key(d, "session-a"))
            self.assertEqual(read_key(dest, "session-a"), read_key(d, "session-a"))
            with self.assertRaises(FileExistsError):
                generate_key(d, "session-a")
            with self.assertRaises(ValueError):
                read_key(d, "../other")
            (d / "link.key").symlink_to(b)
            with self.assertRaises(OSError):
                read_key(d, "link")
            a.chmod(0o644)
            with self.assertRaises(ValueError):
                read_key(d, "session-a")
            d.chmod(0o755)
            with self.assertRaises(ValueError):
                read_key(d, "session-b")


if __name__ == "__main__":
    unittest.main()
