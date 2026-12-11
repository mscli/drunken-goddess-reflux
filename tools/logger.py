"""Dev tool: record every change in showdown state to logs/turns.jsonl (to learn turn flow and Femme's picks)."""
import json, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from state import State

out = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'logs')
os.makedirs(out, exist_ok=True)
path = os.path.join(out, 'turns.jsonl')
st = State(); last = None
with open(path, 'a', encoding='utf-8') as f:
    while True:
        try:
            s = st.snapshot()
        except Exception as e:
            s = {'error': repr(e)}; st = State() if 'not running' not in repr(e) else st
        if s is not None:
            key = json.dumps({k: v for k, v in s.items() if k != 'loc'}, sort_keys=True, default=str)
            if key != last:
                last = key
                f.write(json.dumps({'t': round(time.time(), 2), **s}, default=str) + '\n'); f.flush()
        time.sleep(0.15)
