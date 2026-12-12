"""Count shelves in an offline turn log. Run with a turns.jsonl path.

An observation starts when the three drink copies change and ends at placement.
The Change counter increments before the replacement is made, so a higher
counter on the same copies still describes the outgoing shelf. Legacy logs
without copy IDs cannot distinguish consecutive identical rolls.
"""
import json
import sys
from collections import Counter


def triple(row):
    deck = row.get('deck_all') or [(g['drink_id'], g['alc']) for g in row.get('deck', ())]
    if len(deck) == 3:
        return tuple(sorted(map(tuple, deck)))


def deduplicate_counts(shelves):
    # A counter first seen during the delay can belong to the next
    # generation. Count it once, on the last matching generation.
    seen = set()
    for shelf in reversed(shelves):
        if shelf['count'] in seen:
            shelf.update(count=None, cost=None)
        seen.add(shelf['count'])
    return shelves


def sequences(rows):
    """Yield the distinct shelves seen up to each board, including its lock-in.

    The deck can update one snapshot before the turn number, or appear for the
    first time in the frame that already contains the new glasses.
    """
    shelves = []
    previous, copies = None, ()
    for row in rows:
        drinks = triple(row)
        ids = tuple(sorted(row.get('deck_instance_ids') or ()))
        changed = ids != copies if ids and copies else drinks != previous
        if drinks and changed:
            shelves.append(dict(row=row, drinks=drinks, count=None, cost=None, locked=False))
        if changed or ids:
            copies = ids
        previous = drinks
        if drinks and shelves:
            rr = row.get('shelf_reroll') or {}
            if (shelves[-1]['count'] is None and isinstance(rr.get('count'), int)
                    and rr['count'] >= len(shelves) - 1):
                shelves[-1].update(count=rr['count'], cost=rr.get('cost'))
        if row.get('glasses') and shelves:
            shelves[-1]['locked'] = True
            yield deduplicate_counts(shelves)
            shelves = []
    if shelves:
        yield deduplicate_counts(shelves)


def groups(turns):
    """Keep the counter-confirmed sample separate from first-visible proxies."""
    for shelves in turns:
        yield 'first visible', shelves[0]
        if shelves[-1]['locked']:
            yield 'locked', shelves[-1]
        for j, shelf in enumerate(shelves):
            yield 'all', shelf
            if j:
                yield 'after a visible Change', shelf
            count = shelf['count']
            if count is not None:
                yield f'counter {count}', shelf
                if j and shelves[j-1]['count'] == count - 1:
                    cost = shelves[j-1]['cost']
                    if cost is not None:
                        yield 'paid Change' if cost else 'free Change', shelf


def counts(rows):
    """Observed strength mix by level. Use base strength before glass multipliers."""
    out = {}
    for group, shelf in groups(sequences(rows)):
        level = shelf['row'].get('game_level')
        # Astaquila replaces 20 regardless of its dynamic alcohol. Other
        # transforms and forced pools can change the visible mix.
        n = sum(i in (20, 40, 80, 90, 100, 110, 120) for i, _ in shelf['drinks'])
        out.setdefault((level, group), Counter())[n] += 1
    return out


if __name__ == '__main__':
    with open(sys.argv[1], encoding='utf-8-sig') as f:
        stats = counts(json.loads(line) for line in f if line.strip())
    print('level  sample                      n   0S   1S   2S   3S')
    for (level, group), hist in stats.items():
        print(f'{level!s:>5}  {group:24} {sum(hist.values()):4}', *(f'{hist[i]:4}' for i in range(4)))
