# -*- coding: utf-8 -*-
"""Round 119: offline tests for qa_heard.score() on real transcripts (no Whisper)."""
import random
import unittest

from qa_heard import norm, score

G4 = ("جذور نعناع بطول خمس سم بخمسة أيام. بدون ذرة تربة. تدخّل غصن النعناع في فتحة بإسفنجة مواعين، وتحطها فوق كوب موية. "
      "هالأيام الرطوبة تخلي الأغصان تجذر بسرعة. قولوا لي وش النبتة اللي نجذرها بعد النعناع.")
G4_HEARD = ("تذور نعناع بطول خمسة سانتي بخمسة أيام بدون ظر التربة الدخل غصنا النعناع في فتح بسفنجة موعين وتحطها فوق كوب موية "
            "هل يام الرتوبة خل الأغصان الجذر بسرعة؟ قروا لي وش النبتل اللي نجذرها بعد النعناع؟")


def words(t):
    return [norm(w) for w in t.split() if norm(w)]


class ScoreTests(unittest.TestCase):
    def test_clean_dialect_voice_passes_fifty(self):
        self.assertGreaterEqual(score(words(G4), words(G4_HEARD)), 80)   # exact matching gave 47.9

    def test_dropped_half_still_fails(self):
        heard = G4_HEARD.split()
        random.seed(1)
        self.assertLess(score(words(G4), words(" ".join(random.sample(heard, len(heard) // 2)))), 50)

    def test_silence_and_wrong_text_fail(self):
        self.assertEqual(score(words(G4), []), 0.0)
        self.assertLess(score(words(G4), words("شكرا للمشاهدة اشتركوا في القناة")), 20)

    def test_identical_is_hundred(self):
        self.assertEqual(score(words(G4), words(G4)), 100.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
