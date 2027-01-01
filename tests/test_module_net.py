"""只用假连接。"""
import io
import unittest
from unittest.mock import patch

from src.kibo import module_net as net

URL = "https://example.invalid/one"


class Reply(io.BytesIO):
    def __init__(self, data=b"", status=200, location=None):
        super().__init__(data)
        self.status, self.location = status, location

    def getheader(self, name):
        return self.location if name == "Location" else None


class Network(unittest.TestCase):
    def setUp(self):
        self.conn = self.enterContext(patch.object(net, "HTTPSConnection")).return_value

    def test_read_at_most_one_extra_and_progress(self):
        self.conn.getresponse.return_value = Reply(b"abc")
        got = []
        self.assertEqual(net.fetch(URL, 3, progress=got.append), b"abc")
        self.assertEqual(got[-1], 3)
        self.assertEqual(self.conn.request.call_args.kwargs["headers"], {"User-Agent": "ok-kibo"})
        reply = Reply(b"a"*100)
        with patch.object(reply, "close", return_value=None):
            self.conn.getresponse.return_value = reply
            with self.assertRaises(net.Bad):
                net.fetch(URL, 4)
            self.assertEqual(reply.tell(), 5)
        self.conn.close.assert_called()

    def test_each_redirect_is_https_and_five_at_most(self):
        for bad in ("http://example.invalid/", "file:///a", "https://x:y@example.invalid", "https://x:80"):
            self.conn.getresponse.return_value = Reply(status=302, location=bad)
            with self.assertRaises(net.Bad):
                net.fetch(URL, 10)
        self.conn.getresponse.side_effect = [Reply(status=302, location="/again") for _ in range(6)]
        with self.assertRaises(net.Bad):
            net.fetch(URL, 10)
        self.conn.getresponse.side_effect = [Reply(status=301, location="/other"), Reply(b"ok")]
        self.assertEqual(net.fetch(URL, 2), b"ok")

    def test_missing_cancel_timeout(self):
        self.conn.getresponse.return_value = Reply(status=404)
        with self.assertRaises(net.Missing):
            net.fetch(URL, 2)
        self.conn.reset_mock()
        with self.assertRaises(net.Cancelled):
            net.fetch(URL, 2, stop=lambda: True)
        self.conn.request.assert_not_called()
        with patch.object(net, "TOTAL", 0), self.assertRaises(net.Bad):
            net.fetch(URL, 2)
