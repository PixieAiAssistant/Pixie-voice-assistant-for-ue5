import tempfile
import unittest
from pathlib import Path
import pixie_files as files


class AttachmentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(files.remove)
        self.addCleanup(files.end)
        self.path = Path(tmp.name).resolve() / 'pump.png'
        self.path.touch()
        files.add([self.path, self.path])

    def test_submit(self):
        files.begin('', voice=True)
        self.assertEqual(files.pending(), (self.path,))
        files.begin(files.Message('send this to Codex'))
        self.assertFalse(files.pending())
        self.assertFalse(files.active()[0])
        with files.live_request():
            self.assertEqual(files.reference('attached'), self.path)
            self.assertIn('pump.png', files.handoff('codex','inspect'))
            with self.assertRaises(ValueError):
                files.handoff('openrouter','inspect')
        self.assertFalse(files.active()[0])

    def test_voice(self):
        files.begin('не отправь ', voice=True)
        files.begin('фото в Codex', voice=True)
        with files.live_request(), self.assertRaises(ValueError):
            files.handoff('codex','inspect')
        files.end()
        with files.live_request():
            self.assertFalse(files.active()[0])

    def test_ambiguous(self):
        other = self.path.with_name('other.jpg')
        other.touch()
        files.add([other])
        files.begin(files.Message('Codex pump.png'))
        with files.live_request():
            with self.assertRaises(ValueError):
                files.reference('attached')
            self.assertEqual(files.reference('pump.png'),self.path)
            with self.assertRaises(ValueError):
                files.handoff('codex','inspect')
            self.path.unlink()
            with self.assertRaises(ValueError):
                files.reference('pump.png')

    def test_scheduled_request_keeps_its_own_files(self):
        files.begin(files.Message('send this to Codex'))
        first = files.snapshot()
        files.end()
        files.begin(files.Message('next request'))
        with files.live_request(first):
            with self.assertRaises(ValueError):
                files.handoff('claude', 'inspect')
            self.assertEqual(files.reference('attached'), self.path)
        with files.live_request():
            self.assertFalse(files.active()[0])
