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
            if s['round'] == p['round'] and s['turn'] == p['turn'] + 1 and s.get('lives') == p['lives']:
                self._check(p, s)
            elif p.get('result'):
                # The next snapshot may be a restart or a different session.
                self._check(p, p['result'])
            self.pending = p = None
        if p:
            start = p['before'][0].get('glasses_drunk')
            count = s['player'].get('glasses_drunk')
            drank = (count >= start + len(p['mine']) if start is not None and count is not None
                     else s['player']['cur'] != p['before'][0]['cur'])
            if drank:
                if s['player'].get('busted') or s['fam'].get('busted'):
                    self._check(p, s)
                    self.pending = None
                    return
                if 'result' not in p:
                    p['result'] = {k: s[k] for k in ('round', 'player', 'fam')}
        if any(g.get('selected_by') == 'player' for g in gl) and any(g.get('selected_by') == 'fam' for g in gl):
            ctx = advisor.Ctx(s)
            G = [dict(g, abv=advisor.glass_abv(g['alc'] * (g['mult'] or 1))) for g in gl]
            pm = [g for g in G if g['selected_by'] == 'player']
            fm = [g for g in G if g['selected_by'] == 'fam']
            kiss = any('GiveDeltaAlcohol' in b['effect'] for b in s['player'].get('buffs', []))
            (_, pc, pmax, fc, won, lost), = advisor.resolve(ctx, pm, [(1.0, fm)], kiss=kiss)
            # keep the latest view: Bell and Double-Fist add the second pick a moment later
            self.pending = dict(t=time.time(), turn=s['turn'], round=s['round'], lives=s.get('lives'),
                                before=(p or {}).get('before') or (s['player'], s['fam']),
                                mine=[(g['drink_id'], g['alc'], g['mult']) for g in pm],
                                hers=[(g['drink_id'], g['alc'], g['mult']) for g in fm],
                                rules=s.get('fam_effects'), buffs=(s['player'].get('buffs'), s['fam'].get('buffs')),
                                pred=dict(p=pc, pmax=pmax, f=fc, won=won, lost=lost))

    def _check(self, p, s):
        act = dict(p=s['player']['cur'], pmax=s['player']['max'], f=s['fam']['cur'],
                   won=bool(s['fam'].get('busted')), lost=bool(s['player'].get('busted')))
        pr = p['pred']
        good = pr['p'] == act['p'] and pr['f'] == act['f'] and pr['pmax'] == act['pmax']
        self.stats['ok' if good else 'bad'] += 1
        if not good:
            try:
                os.makedirs(os.path.dirname(LOG), exist_ok=True)
                with open(LOG, 'a', encoding='utf-8') as f:
                    f.write(json.dumps(dict(p, actual=act), default=str) + '\n')
            except OSError:
                pass
