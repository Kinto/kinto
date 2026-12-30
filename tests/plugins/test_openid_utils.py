import unittest

from kinto.plugins.openid.utils import is_trusted_callback


class IsTrustedCallbackEncodedSeparatorsTest(unittest.TestCase):
    def test_encoded_slash_and_backslash_dot_segments_are_rejected(self):
        trusted = ["https://trusted.com/*"]
        for callback in (
            "https://trusted.com/admin/..%2fother/",
            "https://trusted.com/admin/..%2Fother/",
            "https://trusted.com/admin/%2e%2e%2fother/",
            "https://trusted.com/admin/.%2fother/",
            "https://trusted.com/admin/..%5cother/",
            "https://trusted.com/admin/..%5Cother/",
            "https://trusted.com/admin/%2e%2e%5cother/",
            "https://trusted.com/admin/%2e%5Cother/",
        ):
            self.assertFalse(is_trusted_callback(callback, trusted), callback)

    def test_valid_paths_with_encoded_separators_or_dots_are_allowed(self):
        trusted = ["https://trusted.com/*"]
        for callback in (
            "https://trusted.com/admin/v1..2/file.html",
            "https://trusted.com/admin/foo%2fbar",
            "https://trusted.com/admin/callback?next=/home",
        ):
            self.assertTrue(is_trusted_callback(callback, trusted), callback)
