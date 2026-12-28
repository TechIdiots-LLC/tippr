# The contents of this file are subject to the Common Public Attribution
# License Version 1.0; see r2/r2/lib/page_text.py.
import unittest
from unittest.mock import MagicMock, patch

from r2.lib import page_text
from r2.lib.page_text import PageUnread

LOOKS = "Try a smoky eye with silver liner for the party. " * 20


class TestExtract(unittest.TestCase):
    def test_article_without_the_rest(self):
        page = page_text.extract((
            "<html><head><title> 10 Looks </title>"
            "<meta name='description' content='Party  makeup'></head><body>"
            "<nav>Menu</nav><script>track()</script><article><h1>Ten</h1>"
            "<p>%s</p><p style='display: none'>Say it isn't spam</p>"
            "<div hidden><span hidden>Or this</span></div></article>"
            "<footer>Legal</footer></body></html>" % LOOKS).encode())
        self.assertEqual((page["title"], page["description"]),
                         ("10 Looks", "Party makeup"))
        self.assertTrue(page["text"].startswith("Ten Try a smoky eye"))
        for left_out in ("Menu", "track", "isn't spam", "Or this", "Legal"):
            self.assertNotIn(left_out, page["text"])

    def test_text_is_cut(self):
        page = page_text.extract(b"<body><p>%s</p></body>" % (b"word " * 5000))
        self.assertEqual(len(page["text"]), page_text.MAX_TEXT)

    def test_too_little(self):
        with self.assertRaisesRegex(PageUnread, "no text"):
            page_text.extract(b"<body><div id=app></div></body>")

    def test_paywalled(self):
        with self.assertRaisesRegex(PageUnread, "paywall"):
            page_text.extract((
                "<meta property='article:content_tier' content='locked'>"
                "<body>%s</body>" % LOOKS).encode())


class TestRead(unittest.TestCase):
    def response(self, kind, body=b""):
        r = MagicMock()
        r.headers = {"Content-Type": kind}
        r.read1.side_effect = [body, b""]
        r.geturl.return_value = "https://elsewhere.example/b"
        return r

    def test_redirect(self):
        r = self.response("text/html; charset=utf-8",
                          ("<body>%s</body>" % LOOKS).encode())
        with patch.object(page_text.safe_fetch, "urlopen", return_value=r):
            page = page_text.read("https://site.example/a")
        self.assertEqual(page["url"], "https://elsewhere.example/b")
        self.assertTrue(r.close.called)

    def test_not_a_page(self):
        with patch.object(page_text.safe_fetch, "urlopen",
                          return_value=self.response("image/png")):
            with self.assertRaisesRegex(PageUnread, "image/png"):
                page_text.read("https://site.example/a.png")

    def test_inside_address(self):
        with self.assertRaises(PageUnread):
            page_text.read("http://127.0.0.1/")
        with self.assertRaises(PageUnread):
            page_text.read("file:///etc/passwd")
