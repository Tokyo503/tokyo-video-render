"""2026-11-29: a too-short free script gets one more try before it stays Idea."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(__file__))
import writer

SHORT = "قصير " * 20 + "|||كابشن|||عنوان طويل بما يكفي|||#وسم|||تابع"
LONG = "نص كامل " * 60 + "|||كابشن|||عنوان طويل بما يكفي|||#وسم|||تابع"


class ShortRetry(unittest.TestCase):
    def setUp(self):
        os.environ.pop("WRITER_SHORT_RETRY", None)
        self.calls = []

    def fake(self, answers):
        def call(prompt, **kw):
            self.calls.append(prompt)
            return answers.pop(0), "gemini"
        return call

    def test_long_answer_is_not_retried(self):
        out, _ = writer.retry_short(LONG, "gemini", "p", None, "s", call=self.fake([]))
        self.assertEqual(out, LONG); self.assertEqual(self.calls, [])

    def test_short_answer_retried_with_length_note(self):
        out, _ = writer.retry_short(SHORT, "gemini", "p", None, "s", call=self.fake([LONG]))
        self.assertEqual(out, LONG)
        self.assertIn("٩٠ إلى ١٢٠", self.calls[0])

    def test_reject_is_never_retried(self):
        out, _ = writer.retry_short("REJECT", "gemini", "p", None, "s", call=self.fake([]))
        self.assertEqual(out, "REJECT"); self.assertEqual(self.calls, [])

    def test_rollback_variable(self):
        os.environ["WRITER_SHORT_RETRY"] = "0"
        out, _ = writer.retry_short(SHORT, "gemini", "p", None, "s", call=self.fake([LONG]))
        self.assertEqual(out, SHORT); self.assertEqual(self.calls, [])

    def test_keeps_longest_when_retries_stay_short(self):
        shorter = "ق " * 5 + "|||a|||b|||c|||d"
        os.environ.pop("GROQ_API_KEY", None)   # groq leg returns None without a key
        out, _ = writer.retry_short(SHORT, "gemini", "p", None, "s", call=self.fake([shorter]))
        self.assertEqual(out, SHORT)


if __name__ == "__main__":
    unittest.main()
