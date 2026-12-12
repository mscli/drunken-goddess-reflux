"""Builds knowledge.json: every game data asset the running game has loaded (cards, drinks, Femme's rules,
souls, LEVEL data, deck patterns, player LEVEL table, ...), with all reflected properties and the in-game
help texts. The game loads some assets only when needed (e.g. a LEVEL's data), so each run is merged
into the existing file: playing further fills in more. Read-only.

Assets the game never loaded in a session (Levels 1, 2 and 5, rules never offered, the rule abilities' numbers, ...)
can be added from an offline extraction of the game's packages (--import-paks): it only adds what the live reads lack.

usage: python knowledge.py            build/merge knowledge.json and print a summary
       python knowledge.py --summary  print the summary of the existing file
       python knowledge.py --import-paks [FILE]   merge an offline extraction (FILE or $DGR_PAKS_IMPORT)"""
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
            sect[kv].pop('_source', None)   # read live now: no longer only from the package extraction
            found += 1
        elif r.cname(o) == 'DataTable' and not nm.startswith('Default__'):
            rs = u.p.u64(o + 0x28)
            rows = {}
            for e in r.sparse(o + 0x30, 0x18):
                rows[u.fname(e)] = r.struct(rs, u.p.u64(e + 8), 4)
            k.setdefault('tables', {})[nm] = merge(k.get('tables', {}).get(nm, {}), rows)
            found += 1
    k['_meta'] = dict(k.get('_meta') or {}, updated=time.strftime('%Y-%m-%d %H:%M'), build=f'{u.p.size:#x}')
    tmp = PATH + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f: json.dump(k, f, indent=1, ensure_ascii=False)
    os.replace(tmp, PATH)
    return k, found


def import_paks(src, path=None):
    """merge an offline extraction of the game packages into knowledge.json.
    src: a JSON file {section: {key: asset}} in knowledge.json's format. Adds the sections and assets knowledge.json
    lacks and refreshes the ones an earlier import added (marked _source='paks'); never touches what the live reads
    found. Nothing about the source file (its path) is written. Returns (added, refreshed)."""
    path = path or PATH
    with open(src, encoding='utf-8') as f: imp = json.load(f)
    try:
        with open(path, encoding='utf-8') as f: k = json.load(f)
    except (OSError, ValueError):
        k = {}
    added = refreshed = 0
    for sec, entries in imp.items():
        if sec.startswith('_') or not isinstance(entries, dict): continue
        sect = k.setdefault(sec, {})
        for key, val in entries.items():
            if not isinstance(val, dict): continue
            val = dict(val, _source='paks')
            old = sect.get(key)
            if old is None: sect[key] = val; added += 1
            elif isinstance(old, dict) and old.get('_source') == 'paks' and old != val: sect[key] = val; refreshed += 1
    meta = k.setdefault('_meta', {})
    meta['paks_import'] = {'updated': time.strftime('%Y-%m-%d %H:%M'), 'added': added, 'refreshed': refreshed}
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f: json.dump(k, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path)
    return added, refreshed


PAKS_LEVELS = (1, 2, 5)   # levels a normal run may never load before you reach them (5: the Challenge)


def ensure_paks_import(k=None, src=None, path=None):
    """opt-in: when $DGR_PAKS_IMPORT (or src) names an extraction file and knowledge.json lacks Levels 1, 2 or 5 or the
    rule abilities, import it. Returns (added, refreshed) or None when nothing was needed or possible."""
    src = src or os.environ.get('DGR_PAKS_IMPORT')
    if not src or not os.path.isfile(src): return None
    if k is None:
        try:
            with open(path or PATH, encoding='utf-8') as f: k = json.load(f)
        except (OSError, ValueError):
            k = {}
    have = {g.get('LevelIndex') for g in (k.get('game_levels') or {}).values() if isinstance(g, dict)}
    if all(i in have for i in PAKS_LEVELS) and k.get('rule_abilities'): return None
    return import_paks(src, path)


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
    try: sys.stdout.reconfigure(errors='replace')   # names in other scripts on a console without them
    except (AttributeError, ValueError): pass
    if '--summary' in sys.argv:
        print(summary(load())); sys.exit()
    if '--import-paks' in sys.argv:
        i = sys.argv.index('--import-paks')
        src = sys.argv[i + 1] if len(sys.argv) > i + 1 else os.environ.get('DGR_PAKS_IMPORT')
        if not src: sys.exit('usage: python knowledge.py --import-paks FILE   (or set DGR_PAKS_IMPORT)')
        a, r = import_paks(src)
        print(f'{a} assets added, {r} refreshed from the package extraction')
        print(summary(load())); sys.exit()
    k, n = build()
    print(f'{n} assets read -> {PATH}')
    print(summary(k))
