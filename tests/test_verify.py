"""Replays real logged turns: the model must predict every bar change exactly. Runs without the game."""
import json, os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import verify

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures')


class Replay(unittest.TestCase):
    def test_logged_turns_match_model(self):
        verify.LOG = os.devnull
        for name in sorted(os.listdir(FIX)):
            if not name.endswith('.jsonl'): continue
            v = verify.Verifier()
            with open(os.path.join(FIX, name), encoding='utf-8') as f:
                for line in f:
                    s = json.loads(line)
                    s['fam_effects'] = [tuple(e) for e in s.get('fam_effects', [])]
                    v.feed(s)
            self.assertEqual(v.stats['bad'], 0, name)
            self.assertGreater(v.stats['ok'], 0, name)


if __name__ == '__main__':
    unittest.main()
