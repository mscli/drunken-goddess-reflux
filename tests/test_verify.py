"""Replays real logged turns: the model must predict every bar change exactly. Runs without the game."""
import json, os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import verify
from test_advisor import snap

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

    def selection(self):
        s = dict(snap((4, 8), (10, 30), [5, 1, 1]), round=1, lives=2)
        s['player']['glasses_drunk'] = 1
        s['glasses'][0]['selected_by'] = 'player'
        s['glasses'][1]['selected_by'] = 'fam'
        return s

    def test_terminal_checked_before_same_round_restart(self):
        v = verify.Verifier()
        s = self.selection()
        v.feed(s)
        v.feed(dict(s, glasses=[], player=dict(s['player'], cur=9, busted=True, glasses_drunk=2),
                    fam=dict(s['fam'], cur=11)))
        v.feed(dict(s, glasses=[], lives=1, turn=0))
        self.assertEqual(v.stats, dict(ok=1, bad=0))

    def test_kiss_uses_active_transfer_effect(self):
        v = verify.Verifier()
        s = self.selection()
        s['player']['buffs'] = [dict(effect='BCS_DrinkResultEffect_GiveDeltaAlcohol', value=None)]
        v.feed(s)
        v.feed(dict(s, glasses=[], turn=2, fam=dict(s['fam'], cur=16)))
        self.assertEqual(v.stats, dict(ok=1, bad=0))


if __name__ == '__main__':
    unittest.main()
