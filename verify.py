"""Self-check: once both glasses of a turn are chosen, predict how both bars will move (with the same rules
the advisor uses), then compare with what the game actually did. Mismatches go to logs/verify.jsonl, so any
wrong rule in the model shows up with the exact situation that broke it."""
import json, os, time
import advisor

LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logs', 'verify.jsonl')


class Verifier:
    def __init__(self):
        self.pending = None
        self.stats = {'ok': 0, 'bad': 0}

    def feed(self, s):
        gl = s.get('glasses') or []
        p = self.pending
        if p and (s['turn'] != p['turn'] or s['round'] != p['round']):
            self._check(p, s)   # the turn counter moves only after both drinks have been applied
            self.pending = p = None
        if any(g.get('selected_by') == 'player' for g in gl) and any(g.get('selected_by') == 'fam' for g in gl):
            ctx = advisor.Ctx(s)
            G = [dict(g, abv=g['alc'] * (g['mult'] or 1)) for g in gl]
            pm = [g for g in G if g['selected_by'] == 'player']
            fm = [g for g in G if g['selected_by'] == 'fam']
            (_, pc, pmax, fc, won, lost), = advisor.resolve(ctx, pm, [(1.0, fm)])
            # keep the latest view: Bell and Double-Fist add the second pick a moment later
            self.pending = dict(t=time.time(), turn=s['turn'], round=s['round'],
                                before=(p or {}).get('before') or (s['player'], s['fam']),
                                mine=[(g['drink_id'], g['alc'], g['mult']) for g in pm],
                                hers=[(g['drink_id'], g['alc'], g['mult']) for g in fm],
                                rules=s.get('fam_effects'), buffs=(s['player'].get('buffs'), s['fam'].get('buffs')),
                                pred=dict(p=pc, pmax=pmax, f=fc, won=won, lost=lost))

    def _check(self, p, s):
        act = dict(p=s['player']['cur'], pmax=s['player']['max'], f=s['fam']['cur'],
                   won=s['round'] != p['round'] or (s['fam']['cur'] == 0 and p['before'][1]['cur'] > 0), lost=bool(s['player'].get('busted')))
        pr = p['pred']
        good = pr['won'] and act['won'] or (pr['p'] == act['p'] and pr['f'] == act['f'] and pr['pmax'] == act['pmax'])
        self.stats['ok' if good else 'bad'] += 1
        if not good:
            try:
                os.makedirs(os.path.dirname(LOG), exist_ok=True)
                with open(LOG, 'a', encoding='utf-8') as f:
                    f.write(json.dumps(dict(p, actual=act), default=str) + '\n')
            except OSError:
                pass
