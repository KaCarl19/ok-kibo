import json
from pathlib import Path
import tempfile
import unittest
import wave

import numpy as np

from tools.video import synth


def score_doc(tracks):
    return {
        "bpm": 120, "time_signature": "4/4",
        "sections": [{"start_bar": 0, "bars": 1, "energy": .4},
                     {"start_bar": 1, "bars": 1, "energy": 1}],
        "tracks": tracks,
    }


def track(name, events):
    return {"name": name, "volume": .8, "events": events}


class SynthTests(unittest.TestCase):
    def test_bar_origin_does_not_move_notes_or_extend_the_score(self):
        doc = score_doc([track("epiano", [[0, 1, "G4", .7], [7, 1, "D4", .8]])])
        zero_based = synth.parse_score(json.dumps(doc))
        for section in doc["sections"]:
            section["start_bar"] += 1
        one_based = synth.parse_score(json.dumps(doc))
        self.assertEqual(zero_based, one_based)
        self.assertEqual(one_based.beats, 8)
        self.assertEqual(one_based.skipped, 0)

    def test_fenced_json_accidentals_and_bad_events(self):
        doc = score_doc([track("lead", [[0, 1, "C#4", .7], [1, .5, "Db4", 1],
                                        [2, 1, "x", .2], [], [2, 0, "E5", 1],
                                        [8, 1, "A4", .8], [0, 1, "A4", 2]]),
                         track("kick", [[0, .25, "x", 1], [1, 1, "C4", 1]])])
        score = synth.parse_score("说明\n```json\n{}\n```\n\n```JSON\n"
                                  + json.dumps(doc) + "\n```\n尾注")
        self.assertEqual(score.skipped, 6)
        a, b = score.tracks[0].events
        self.assertAlmostEqual(a.hz, b.hz)
        self.assertAlmostEqual(synth.frequency("A4"), 440)
        self.assertEqual(len(score.tracks[1].events), 1)

    def test_ducking_follows_energy_and_recovers(self):
        doc = score_doc([track("kick", [[0, .25, "x", 1], [4, .25, "x", 1]])])
        score = synth.parse_score(json.dumps(doc))
        gain = synth.duck_curve(score, 8000, 32000)
        np.testing.assert_array_equal(gain[:16000], 1)
        self.assertEqual(gain[16000], 1)
        self.assertLess(gain[16120], .65)
        self.assertEqual(gain[20000], 1)

    def test_render_wav_and_levels(self):
        names = sorted(synth.PITCHED | synth.DRUMS)
        doc = score_doc([track(name, [[.5, .8, "Db4" if name in synth.PITCHED else "x", .7],
                                     [7.75, .25, "C4" if name in synth.PITCHED else "x", 1]])
                         for name in names])
        rate = 16000
        mix, levels = synth.render(synth.parse_score(json.dumps(doc)), rate)
        self.assertEqual(mix.shape, (4 * rate, 2))
        self.assertEqual(set(levels), set(names))
        self.assertTrue(all(np.isfinite(list(levels.values()))))
        self.assertGreater(synth.rms(mix[:, 0] - mix[:, 1]), .005)
        self.assertLess(np.max(np.abs(mix[:rate//4])), 1e-7)
        self.assertGreater(synth.rms(mix[rate//4:rate//2]), .04)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "music.wav")
            synth.write_wav(path, mix, rate)
            with wave.open(str(path), "rb") as wav:
                self.assertEqual(wav.getparams()[:4], (2, 2, rate, 4 * rate))
                pcm = np.frombuffer(wav.readframes(wav.getnframes()), "<i2")
            self.assertLessEqual(np.max(np.abs(pcm)) / 32768, 10 ** (-1 / 20))
            np.testing.assert_array_equal(pcm[-2:], 0)

    def test_limiter_catches_peaks_at_block_boundaries(self):
        mix = np.full((16001, 2), .02, dtype=np.float32)
        mix[63::128, 0] = -2
        mix[64::128, 1] = 3
        mix[-1] = 4
        synth.master(mix, 16000)
        self.assertLessEqual(np.abs(mix).max(), synth.PEAK_LIMIT + 1e-6)


if __name__ == "__main__":
    unittest.main()
