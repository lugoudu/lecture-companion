"""Opt-in local-model checks: LC_TEST_REAL_ASR=1 python -m unittest discover -s tests -p test_asr_real.py."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest

from asr_two_pass import TwoPassASR

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.environ.get('LC_TEST_REAL_ASR') == '1', 'requires local SenseVoice, VAD and MLX models')
class RealTwoPassTests(unittest.TestCase):
    def run_case(self, mode):
        spec = importlib.util.spec_from_file_location('real_two_pass_engine', ROOT/'companion.py')
        c = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(c)
        with tempfile.TemporaryDirectory(prefix='lecture-real-check-') as tmp:
            c.DATA_DIR = Path(tmp)
            c.NOTES_DIR = Path(tmp)/'notes'
            c.REC_DIR = Path(tmp)/'recordings'
            c.SAVE['flag'] = False
            c.GLOSSARY = []
            runner = TwoPassASR({}, 4)
            worker = runner.refiner.proc
            if mode == 'worker_failure':
                worker.kill(); worker.wait()
            def audio():
                for index, chunk in enumerate(c.gen_file(ROOT/'fixtures/pauses.wav')):
                    if mode == 'pause':
                        c.PAUSE['flag'] = 25 <= index < 35
                    if mode == 'stop' and index >= 50:
                        c.STOP['flag'] = True
                    yield chunk
            runner.run(audio(), c)
            snap = c.STATE.snapshot()
            self.assertTrue(snap['lines'])
            self.assertTrue(all(not line['provisional'] for line in snap['lines']))
            self.assertEqual([l['id'] for l in snap['lines']], list(range(1, len(snap['lines'])+1)))
            self.assertIsNotNone(worker.poll(), 'refinement process must be released')
            if mode == 'pause':
                self.assertEqual(len(snap['lines']), 3)
                self.assertIn('transformer', snap['lines'][-1]['text'].lower())
            elif mode == 'stop':
                self.assertEqual(len(snap['lines']), 2)
                self.assertNotIn('transformer', ''.join(l['text'] for l in snap['lines']).lower())
            else:
                self.assertEqual(len(snap['lines']), 3)
                self.assertIn('保留即时转写', snap['note'])

    def test_pause_resume_does_not_mix_segments(self):
        self.run_case('pause')

    def test_stop_flushes_pending_audio_and_waits_for_refinement(self):
        self.run_case('stop')

    def test_worker_crash_preserves_first_pass_and_cleans_up(self):
        self.run_case('worker_failure')
