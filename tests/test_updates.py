import io
import json
import unittest

import _support  # noqa: F401
import updates


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def opener_for(payload, seen=None):
    def opener(req, timeout=None):
        if seen is not None:
            seen.append(req)
        return FakeResponse(json.dumps(payload).encode())
    return opener


class UpdateTests(unittest.TestCase):
    def test_parse_version(self):
        self.assertEqual(updates.parse_version("v1.2.3"), (1, 2, 3))
        self.assertEqual(updates.parse_version("1.0"), (1, 0))
        self.assertEqual(updates.parse_version("release-2.10.1-beta"), (2, 10, 1))
        self.assertEqual(updates.parse_version("nightly"), ())
        self.assertEqual(updates.parse_version(None), ())

    def test_is_newer(self):
        self.assertTrue(updates.is_newer("v1.2.0", "1.1.0"))
        self.assertTrue(updates.is_newer("v1.10", "1.9.9"))
        self.assertFalse(updates.is_newer("v1.1", "1.1.0"))
        self.assertFalse(updates.is_newer("v1.0", "1.1.0"))
        self.assertFalse(updates.is_newer("garbage", "1.1.0"))

    def test_check_reports_update(self):
        seen = []
        kind, info = updates.check(current="1.1.0", opener=opener_for(
            {"tag_name": "v1.2.0", "html_url": "https://example.invalid/r", "name": "1.2"}, seen))
        self.assertEqual(kind, "update")
        self.assertEqual(info["tag"], "v1.2.0")
        self.assertEqual(info["url"], "https://example.invalid/r")
        self.assertIn("/releases/latest", seen[0].full_url)
        self.assertTrue(seen[0].get_header("User-agent").startswith("Switch2ProBridge/"))

    def test_check_reports_current(self):
        kind, _ = updates.check(current="1.1.0", opener=opener_for({"tag_name": "v1.1.0"}))
        self.assertEqual(kind, "current")

    def test_check_never_raises(self):
        def boom(req, timeout=None):
            raise OSError("offline")
        kind, message = updates.check(opener=boom)
        self.assertEqual(kind, "error")
        self.assertIn("offline", message)
        self.assertEqual(updates.check(opener=opener_for({}))[0], "error")


if __name__ == "__main__":
    unittest.main()
