# Drunken Goddess Reflux: glass values and play advisor

An overlay for **Drunken Goddess Reflux** (PUKEY GODDESS SHOT TRICK, Steam). During a showdown it shows each glass's real ABV above its "?" mark, and a panel with the best play for the turn. Between showdowns it rates the souls on offer.

![colours](https://img.shields.io/badge/≤1-weak-7CFC00) ![colours](https://img.shields.io/badge/2–5-medium-FFD700) ![colours](https://img.shields.io/badge/>5-strong-FF4040)

It only **reads** the game's memory and never writes to it or changes any game files. It's a single-player game, so this only affects your own run.

![Glass values above the drinks](docs/glass-values.jpg)

| Turn advice | Soul advice |
| --- | --- |
| ![The advice panel during a turn](docs/turn-advice.jpg) | ![Take or skip the soul on offer](docs/soul-advice.jpg) |

## Requirements

- Windows 10/11
- [Python 3.10+](https://www.python.org/downloads/). Only the standard library is used, nothing to `pip install`.
- The game set to **Borderless** or **Windowed** fullscreen. In exclusive fullscreen the overlay can't draw over it.

## Usage

1. Download or clone this repo.
2. Start the game.
3. Double-click `run_overlay.bat`, or run `pythonw overlay.py`.
4. Play. Whenever glasses are on the table, their values appear above them.

| Key | Action |
| --- | --- |
| `F8` | Show/hide the overlay |
| `F9` | Show/hide the advice panel |
| `F10` | Pick an ending to play for (cycles; endings you haven't seen show only their type) |
| `Ctrl+F8` | Quit the overlay |

## The advice panel

- **Your turn:** the cards to play, in order, and the glass to take (also marked `TAKE` on the glass). It looks two turns ahead. Near the end of a showdown (Femme within two strong glasses of her limit) the last two turns are solved exactly: every outcome, draw, rule and next set is enumerated, and the note says how much of the paths that settled.
- **Change / Lock In:** on the shelf screen, whether to Change (exact odds over every possible set, including the Challenge Bonus coins) and which glass to take after Lock In.
- **Rule offers:** whether paying to swap Femme's rule is worth it, judged by playing out simulated showdowns with and without it.
- **Heaven or Hell:** the advice picks the face (Water or Hellspirytus): the coin is not random, the face is the one showing when you press. While the coin spins, `PRESS NOW` appears a reaction time (0.25 s) before the middle of that face's frames. A higher card rank slows the coin: one turn takes 0.3 s at rank 1, then 0.45, 0.75 and 1.5 s.
- **Not usable now:** cards blocked by their requirement, Brain Fog, Trick Tax, etc.
- **Between showdowns:** take or skip the soul on offer, and the best souls to look for.
- **Model check:** after each turn the tool compares the real result with its prediction (`logs/verify.jsonl` lists any mismatch).

Lines marked `est.` rely on a guess; everything else comes from the game's data and code. That includes Femme's glass pick (uniform among the glasses left) and your card draws.

The overlay is click-through and only draws while the game window is in focus.

**Numbers:** each number is the glass's ABV (Water −3, Hellmouth 1, Hellquila 5, Hellspirytus 9, …), with Femme's *Double*/*Triple* already applied. A glass with its own multiplier, such as Demon's Blessing, shows as `5×2`.

## How it works

- `mem.py`: minimal `ReadProcessMemory` wrapper.
- `ue.py`: walks Unreal Engine 5's name pool and object array, and reads class reflection data to find property offsets by name.
- `reflect.py`, `state.py`: read any reflected game value (maps, text, enums); `state.py` builds the live state.
- `knowledge.py`: dumps the game data (cards, drinks, rules, souls, LEVELs) to `knowledge.json`, filled in as you play. `--import-paks FILE` (or `DGR_PAKS_IMPORT`) adds what the live reads have not seen yet from an offline extraction of the game's packages: Levels 1, 2 and 5, rules never offered, and the numbers behind each Femme rule. It never overwrites a live value. With `DGR_PAKS_IMPORT` set, the overlay imports it by itself whenever Levels 1, 2 or 5 or the rule data are missing.
- `advisor.py`: the turn solver. Femme's glass pick is reimplemented from the game's own code.
- `planner.py`, `souls.py`, `routes.py`: Change and rule-offer advice, souls, ending checklists (`routes.py` contains spoilers).
- `sim.py`: plays showdowns forward with the solver to measure what a rule costs.
- `verify.py`: checks each real turn against the model.
- `overlay.py`: draws it all in a transparent, click-through Tk window.

Tests: `python -m unittest discover -s tests` (no game needed).

## After a game update

The two addresses at the top of `ue.py` are only hints for the December 2026 build; if they don't match, the overlay finds them again by scanning. Everything else is looked up by name at runtime.

## Disclaimer

Unofficial fan tool, not affiliated with the developers or publishers. Use at your own risk.
