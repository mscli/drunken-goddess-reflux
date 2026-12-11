"""Builds knowledge.json: every game data asset the running game has loaded (cards, drinks, Femme's rules,
souls, LEVEL data, deck patterns, player LEVEL table, ...), with all reflected properties and the in-game
help texts. The game loads some assets only when needed (e.g. a LEVEL's data), so each run is merged
into the existing file: playing further fills in more. Read-only.

usage: python knowledge.py            build/merge knowledge.json and print a summary
       python knowledge.py --summary  print the summary of the existing file"""
import json, os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, 'knowledge.json')

# class -> (section, key property)
SECTIONS = {
    'BCS_SkillItemDataAsset': ('cards', 'SkillItemID'),
    'BCS_FamSkillItemDataAsset': ('fam_rules', None),
    'BCS_DrinkDataAsset': ('drinks', 'DrinkID'),
    'BCS_SoulDataAsset': ('souls', 'SoulID'),
    'BCS_KeyItemDataAsset': ('key_items', None),
    'BCS_InteractPointDataAsset': ('interact_points', None),
    'BCS_InteractObjectRewardDataAsset': ('interact_rewards', None),
    'BCS_GameLevelDataAsset': ('game_levels', None),
    'BCS_MainGameRuleDataAsset': ('main_rule', None),
    'BCS_DrinkDeckTemplateDataAsset': ('deck_templates', None),
    'BCS_DeckDataAsset': ('decks', None),
    'BCS_SkillItemDeckDataAsset': ('card_decks', None),
    'BCS_BartenderSelectGlassAlgorithmDataAsset': ('fam_pick', None),
    'BCS_DrinkerDataAsset': ('drinkers', None),
    'BCS_NegaPulseDataAsset': ('nega_pulse', None),
}
EXPAND_WORDS = ('Effect', 'Ability', 'Condition', 'Reward', 'Rule', 'Modifier')


def _expand(cn, o):
    return bool(cn) and 'DataAsset' not in cn and any(w in cn for w in EXPAND_WORDS)


def _empty(v):
    return v in (None, '', [], {}) or (isinstance(v, str) and v.startswith('SOULS_'))


def merge(old, new):
    """new wins, except where it is empty (text not loaded yet) and old has a value"""
    if isinstance(old, dict) and isinstance(new, dict):
        out = dict(old)
        for key, v in new.items():
            out[key] = merge(old[key], v) if key in old else v
        return out
    if isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        return [merge(a, b) for a, b in zip(old, new)]
    return old if _empty(new) and not _empty(old) else new


def load():
    try:
        with open(PATH, encoding='utf-8') as f: return json.load(f)
    except (OSError, ValueError):
        return {}


def build(u=None):
    from ue import UE
    from reflect import Reflect
    u = u or UE()
    r = Reflect(u, max_depth=8, expand=_expand)
    k = load()
    classes = {}
    for name in SECTIONS:
        c = u.find(name, 'Class')
        if c: classes[c] = name
    found = 0
    for i, o in u.objects():
        c = u.cls(o)
        cn = classes.get(c)
        nm = u.fname(o + 0x18) or ''
        if cn and not nm.startswith('Default__'):
            if '_' in nm and nm.rsplit('_', 1)[-1].isdigit() and len(nm.rsplit('_', 1)[-1]) > 6: continue   # transient copies
            sec, key = SECTIONS[cn]
            d = r.dump(o)
            kv = str(d.get(key)) if key else nm
            sect = k.setdefault(sec, {})
            sect[kv] = merge(sect.get(kv, {}), d)
            found += 1
        elif r.cname(o) == 'DataTable' and not nm.startswith('Default__'):
            rs = u.p.u64(o + 0x28)
            rows = {}
            for e in r.sparse(o + 0x30, 0x18):
                rows[u.fname(e)] = r.struct(rs, u.p.u64(e + 8), 4)
            k.setdefault('tables', {})[nm] = merge(k.get('tables', {}).get(nm, {}), rows)
            found += 1
    k['_meta'] = {'updated': time.strftime('%Y-%m-%d %H:%M'), 'build': f'{u.p.size:#x}'}
    tmp = PATH + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f: json.dump(k, f, indent=1, ensure_ascii=False)
    os.replace(tmp, PATH)
    return k, found


def summary(k):
    out = []
    for sec in sorted(s for s in k if not s.startswith('_')):
        v = k[sec]
        names = []
        for key, d in v.items():
            if isinstance(d, dict):
                names.append(d.get('ItemName') or d.get('DrinkName') or d.get('SoulName') or key)
        out.append(f'{sec}: {len(v)}  ' + ', '.join(map(str, names[:40])))
    return '\n'.join(out)


if __name__ == '__main__':
    if '--summary' in sys.argv:
        print(summary(load())); sys.exit()
    k, n = build()
    print(f'{n} assets read -> {PATH}')
    print(summary(k))
