# Drunken Goddess Reflux: glass value overlay

A small overlay for **Drunken Goddess Reflux** (PUKEY GODDESS SHOT TRICK, Steam). During a showdown it shows each glass's real ABV right above its "?" mark.

![colours](https://img.shields.io/badge/≤1-weak-7CFC00) ![colours](https://img.shields.io/badge/2–5-medium-FFD700) ![colours](https://img.shields.io/badge/>5-strong-FF4040)

It only **reads** the game's memory and never writes to it or changes any game files. It's a single-player game, so this only affects your own run.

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
| `F8` | Show/hide the numbers (a small ON/OFF tag flashes top-left) |
| `Ctrl+F8` | Quit the overlay |

The overlay is click-through and only draws while the game window is in focus.

**Numbers:** each number is the drink's base ABV (Water −3, Hellmouth 1, Hellquila 5, Hellspirytus 9, …). A glass with its own multiplier, such as Demon's Blessing, shows as `5×2`. Femme's *Double* and *Triple* rules still multiply on top of what's shown.

## How it works

- `mem.py`: minimal `ReadProcessMemory` wrapper.
- `ue.py`: walks Unreal Engine 5's name pool and object array, and reads class reflection data to find property offsets by name.
- `overlay.py`: finds `BCS_MainGameSubsystem → GlassPlacementHandler → GlassesOnBoard`, reads each glass's `DrinkData.Alcohol`, projects the glass position through the player camera, and draws the numbers in a transparent, click-through Tk window.

## After a game update

The two global addresses at the top of `ue.py` (`NAMEPOOL_BLOCKS`, `OBJOBJECTS`) are specific to the game build. They were found on the December 2026 launch build. If an update breaks the overlay, those two values need to be found again. Everything else is looked up by name at runtime.

## Disclaimer

Unofficial fan tool, not affiliated with the developers or publishers. Use at your own risk.
