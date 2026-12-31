"""Self-check without Whisper or a browser: python3 -X utf8 test_helper.py"""
import io
import json
import os
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

os.environ["HOME"] = os.environ["USERPROFILE"] = tempfile.mkdtemp()  # never touch real notes
import helper  # noqa: E402

CODE = "abc-defg-hij"


class Helper(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), helper.H)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    def ask(self, path, body=None, **headers):
        req = urllib.request.Request(f"http://127.0.0.1:{self.server.server_port}{path}",
                                     json.dumps(body).encode() if body else None,
                                     {k.replace("_", "-"): v for k, v in headers.items()})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, ""

    def test_only_the_extension_may_talk_to_it(self):
        self.assertEqual(self.ask("/status")[0], 200)
        self.assertEqual(self.ask("/status", Origin="chrome-extension://abc")[0], 200)
        self.assertEqual(self.ask("/status", Origin="https://example.com")[0], 403)
        self.assertEqual(self.ask("/status", Host="example.com")[0], 403)
        self.assertEqual(self.ask("/meeting", {"code": CODE}, Origin="https://example.com")[0], 403)
        self.assertEqual(self.ask("/files/../../../name.txt")[0], 404)

    def test_meeting_is_saved_and_shown_in_any_script(self):
        m = {"code": CODE, "title": "会議 बैठक", "startedAt": "2026-01-05T01:00:00Z", "participants": ["山田太郎", "सीता"], "inCall": True}
        self.assertEqual(self.ask("/meeting", m)[0], 200)
        key = helper.find_key(CODE, m["startedAt"])
        self.assertEqual(helper.load(key)["meeting"]["participants"], m["participants"])
        page = self.ask(f"/m/{key}")[1]
        self.assertIn("会議 बैठक", page)

    def test_faint_voice_is_not_dropped(self):
        t0 = helper.parse("2026-01-05T01:00:00Z")
        ms = t0.timestamp() * 1000
        talk = [{"n": "A", "a": ms + 1000, "b": ms + 5000}, {"n": "B", "a": ms + 10000, "b": ms + 14000}]
        # A was heard already; B spoke too softly to be found by loudness
        self.assertEqual([[round(x, 1) for x in u] for u in helper.add_quiet([[1.2, 5.1]], 60, t0, talk)], [[1.2, 5.1], [9.6, 14.4]])

    def test_words_after_the_sound_are_dropped(self):
        said = [{"start": 0, "text": "a"}, {"start": 10.4, "text": "a"}]
        reply = io.BytesIO(json.dumps({"segments": said}).encode())
        wav = os.path.join(helper.BASE, "x.wav")
        open(wav, "wb").close()
        with mock.patch.object(helper.urllib.request, "urlopen", return_value=reply):
            self.assertEqual(len(helper.ask_whisper(wav, "ja", False, 10.8)["segments"]), 1)

    def test_repeated_phrase_is_found(self):
        said = lambda *t: [{"text": x} for x in t]
        self.assertEqual(helper.repeats_at(said("The UN hopes to help.", " Yes.", " Yes.", " The UN hopes to help.")), 3)
        self.assertIsNone(helper.repeats_at(said("Yes.", "Yes.", "Friday is okay.")))

    def test_bad_input_is_refused(self):
        self.assertEqual(self.ask("/meeting", {"code": "../../x"})[0], 400)
        self.assertEqual(self.ask("/audio", {"code": CODE, "audio": "AAAA"})[0], 400)


if __name__ == "__main__":
    unittest.main()
