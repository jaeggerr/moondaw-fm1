#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""SCORE (03/11): writing a melody as a staff instead of a tracker column, one
bar to a screen -- a second VIEW on the steps PATTERN already holds, not a
second song. The bar is `steps_per_beat` x `beats_per_bar` steps (4 x 4 here,
core/song.c); a quarter is 4 steps, a dotted quarter 6, a half 8. Nothing is
stored but the steps: every head, stem and flag on the screen is READ BACK off
them each frame, and a note's value is the distance to the next note or OFF --
which is why writing one writes an OFF behind it, the only thing the tracker
never needed.

    the keys       write a note of the current value at the cursor and move the
                   cursor on by that value, left to right as one writes a score
                   (OCT- / OCT+ move the keyboard). On the canvas they make no
                   sound: PATTERN's own keys do, this is a drawing
    KNOB 3         the value: 1/16 1/8 1/8. 1/4 1/4. 1/2 1/2. 1/1
    KNOB 1/SELECT  the cursor, a step at a time, over the bar line into the next
    KNOB 2         the note under the cursor by a semitone, or, on an empty
                   step, where SEL would put one
    SEL            puts that note down without the keyboard
    EDIT + CLEAR   (the black key PATTERN clears with) the note under the cursor
                   goes, and its silence is left as a rest
    PLAY           reads the pattern through, to hear the page as a page
    HOME           leaves

No clef is drawn -- there is no music face in the fonts and a G clef is 16 px
of nothing. The G line is marked instead, cyan, with its letter. A value the
steps cannot spell (a note five steps long) is drawn amber on the nearest
smaller head: that is the view telling the truth about the grid under it.
One voice, no beams, no triplets (4/3 of a step does not exist at 4 steps to
the beat).

    python3 tools/protos/score.py            # the FM-1 on USB-MIDI
    python3 tools/protos/score.py --udp      # the simulator
"""
import argparse
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from fm1_proto import Canvas  # noqa: E402

BEAT, BEATS = 4, 4           # steps_per_beat, beats_per_bar (core/song.c)
BAR = BEAT * BEATS
BARS = 4
LEN = BAR * BARS
X0, STEP_W = 26, 13          # the bar across the screen, a step 13 px of it
E4_Y, DEG = 136, 5           # the bottom line (E-4), and a degree of the staff
HEAD_W, STEM = 11, 24
RULE_Y = 206                 # the beats counted off under the staff
GROOVE, BAND, GHOST = "#1C1C1C", "#12301A", "#3A4450"
OP_CLEAR = "C#4"             # UI_OP_CLEAR, the key PATTERN clears a step with
STEP_S = 60 / 120 / BEAT     # sixteenths at 120 bpm

# A degree of the staff per pitch class, and which ones are sung sharp.
DEG_IN_OCT = [0, 0, 1, 1, 2, 3, 3, 4, 4, 5, 5, 6]
IS_SHARP = [0, 1, 0, 1, 0, 0, 1, 0, 1, 0, 1, 0]
NAMES = ["C-", "C#", "D-", "D#", "E-", "F-", "F#", "G-", "G#", "A-", "A#", "B-"]

# The values a knob walks through: steps, name, hollow head, stem, flags, dot.
VALUES = [(1, "1/16", 0, 1, 2, 0), (2, "1/8", 0, 1, 1, 0), (3, "1/8.", 0, 1, 1, 1),
          (4, "1/4", 0, 1, 0, 0), (6, "1/4.", 0, 1, 0, 1), (8, "1/2", 1, 1, 0, 0),
          (12, "1/2.", 1, 1, 0, 1), (16, "1/1", 1, 0, 0, 0)]

# A melody to read on arrival, (note, value) laid end to end -- four bars whose
# rhythm is the point: quarters, a pair of eighths, a dotted quarter, a half.
TUNE = [(60, 4), (64, 4), (67, 2), (69, 2), (71, 4),
        (72, 6), (71, 2), (69, 4), (67, 4),
        (65, 2), (67, 2), (69, 2), (65, 2), (64, 8),
        (62, 4), (64, 4), (60, 8)]

steps = [None] * LEN  # None, "OFF", or a MIDI note: PATTERN's own column
at = 0
for n, d in TUNE:
    steps[at] = n
    at += d
S = {"cur": 0, "val": 3, "ghost": 67, "oct": 0, "playing": False, "t0": 0.0,
     "touched": False, "edit": False}


# -- the staff ---------------------------------------------------------------
def degree(n):
    return n // 12 * 7 + DEG_IN_OCT[n % 12]


E4_DEG = degree(64)


def pitch_y(n):
    """The y of a note's head centre: a degree of the staff is DEG pixels."""
    return E4_Y - (degree(n) - E4_DEG) * DEG


def note_at(i):
    """The note sounding on step i, as (start, pitch, value), or None."""
    start = None
    for k in range(i, -1, -1):
        if steps[k] == "OFF":
            return None
        if steps[k] is not None:
            start = k
            break
    if start is None:
        return None
    for k in range(start + 1, LEN):
        if steps[k] is not None:
            return (start, steps[start], k - start)
    return (start, steps[start], LEN - start)


def value_of(d):
    """The head to draw a note of d steps with, and whether it spells true."""
    fit = [v for v in VALUES if v[0] <= d]
    v = fit[-1] if fit else VALUES[0]
    return v, v[0] == d


def write(n):
    """A note of the current value at the cursor, and the cursor moves on."""
    d = VALUES[S["val"]][0]
    cur = S["cur"]
    steps[cur] = n
    for k in range(cur + 1, min(cur + d, LEN)):
        steps[k] = None
    if cur + d < LEN and steps[cur + d] is None:
        steps[cur + d] = "OFF"  # what the tracker never needed: the note's end
    S["cur"] = min(cur + d, LEN - 1)
    S["ghost"] = n


def erase():
    """The note goes and a rest takes its place. Emptying the step would not
    do it: the note BEFORE would then run on into the hole and grow by its
    length, which is the tracker's reading of an empty step and not a score's.
    So an OFF is put where the head was -- the same OFF writing a note leaves
    behind, and the first thing this view asks of the steps that PATTERN's
    own editing never does."""
    held = note_at(S["cur"])
    if held:
        steps[held[0]] = "OFF"


# -- the hands ---------------------------------------------------------------
def hands(ev):
    S["touched"] = True
    d = ev.turns.get("K1", 0) + ev.turns.get("SELECT", 0)
    if d:
        S["cur"] = max(0, min(LEN - 1, S["cur"] + d))
    if "K3" in ev.turns:
        S["val"] = max(0, min(len(VALUES) - 1, S["val"] + ev.turns["K3"]))
    if "K2" in ev.turns:
        held = note_at(S["cur"])
        if held and not S["playing"]:
            steps[held[0]] = max(12, min(127, held[1] + ev.turns["K2"]))
            S["ghost"] = steps[held[0]]
        else:
            S["ghost"] = max(12, min(127, S["ghost"] + ev.turns["K2"]))
    for b, w in (("OCT-", -12), ("OCT+", 12)):
        if b in ev.pressed:
            S["oct"] = max(-2, min(2, S["oct"] + w // 12))
            S["ghost"] = max(12, min(127, S["ghost"] + w))
    if "SEL" in ev.pressed:
        write(S["ghost"])
    if "EDIT" in ev.pressed:  # held across frames: the events only say pressed
        S["edit"] = True
    if "EDIT" in ev.released:
        S["edit"] = False
    if OP_CLEAR in ev.keys_down and S["edit"]:
        erase()
    elif ev.keys_down and not S["edit"]:
        name = ev.keys_down[0]
        n = NAMES.index(name[:2]) + (int(name[2]) + 1) * 12 + S["oct"] * 12
        write(max(12, min(127, n)))
    if "PLAY" in ev.pressed:
        S["playing"] = not S["playing"]
        S["t0"] = time.time()


def playhead():
    if not S["playing"]:
        return None
    return int((time.time() - S["t0"]) / STEP_S) % LEN


# -- the drawing -------------------------------------------------------------
def fill(c, x, y, w, h, col):
    x, y = int(x), int(y)
    w, h = int(min(w, 240 - x)), int(min(h, 240 - y))
    if 0 <= x < 240 and 0 <= y < 240 and w > 0 and h > 0:
        c.fill(x, y, w, h, col)


def line(c, x0, y0, x1, y1, col):
    if all(0 <= v < 240 for v in (x0, y0, x1, y1)):
        c.line(int(x0), int(y0), int(x1), int(y1), col)


def head(c, x, y, hollow, col):
    """A head 11 x 7, its centre on y: the line it sits on runs through it."""
    t = y - 3
    fill(c, x + 2, t, 7, 1, col)
    if hollow:
        fill(c, x + 1, t + 1, 2, 5, col)
        fill(c, x + 8, t + 1, 2, 5, col)
    else:
        fill(c, x + 1, t + 1, 9, 5, col)
    fill(c, x + 2, t + 6, 7, 1, col)


def draw_note(c, x, n, d, col):
    y = pitch_y(n)
    v, true = value_of(d)
    _, _, hollow, stem, flags, dot = v
    if not true:
        col = "amber"
    for e in range(10, degree(n) - E4_DEG + 1, 2):   # ledger lines above
        line(c, x - 2, E4_Y - e * DEG, x + HEAD_W + 1, E4_Y - e * DEG, "grey")
    for e in range(-2, degree(n) - E4_DEG - 1, -2):  # and below
        line(c, x - 2, E4_Y - e * DEG, x + HEAD_W + 1, E4_Y - e * DEG, "grey")
    if IS_SHARP[n % 12]:
        c.text(max(0, x - 8), y + 4, "#", col, "12")
    head(c, x, y, hollow, col)
    up = degree(n) - E4_DEG < 4  # below the middle line, the stem goes up
    if stem:
        if up:
            fill(c, x + 9, y - STEM, 2, STEM, col)
            for f in range(flags):  # two strokes: one pixel is no flag at all
                for w in range(2):
                    line(c, x + 11, y - STEM + 1 + f * 6 + w, x + 14,
                         y - STEM + 8 + f * 6 + w, col)
        else:
            fill(c, x, y, 2, STEM, col)
            for f in range(flags):
                for w in range(2):
                    line(c, x + 2, y + STEM - 1 - f * 6 - w, x + 5,
                         y + STEM - 8 - f * 6 - w, col)
    if dot:
        fill(c, x + 13, y - 1, 2, 2, col)


def draw(c):
    c.clear("black")
    bar = S["cur"] // BAR
    base = bar * BAR
    ph = playhead()
    # the head of the page: the view, the bar, the value under the hand
    c.text(4, 13, "SCORE", "cyan", "12")
    c.text(40, 13, f"BAR {bar + 1}/{BARS}", "white", "12")
    for b in range(BARS):
        fill(c, 92 + b * 10, 7, 8, 3, "cyan" if b == bar else GROOVE)
    c.text(160, 15, VALUES[S["val"]][1], "amber", "14")
    held = note_at(S["cur"])
    name = held[1] if held else S["ghost"]
    c.text(205, 15, f"{NAMES[name % 12]}{name // 12 - 1}", "white", "14")
    # the cursor's step, under everything
    fill(c, X0 + (S["cur"] - base) * STEP_W, E4_Y - 60, STEP_W, 100, BAND)
    if ph is not None and base <= ph < base + BAR:
        fill(c, X0 + (ph - base) * STEP_W, E4_Y - 64, STEP_W, 3, "green")
    # the five lines and the bar line; no line counts the beats out on a staff
    for k in range(5):
        y = E4_Y - k * 2 * DEG
        line(c, X0 - 4, y, 236, y, "grey")
    fill(c, 236, E4_Y - 8 * DEG, 2, 8 * DEG + 1, "grey")
    # the grid under the notation, said as a ruler and not as notation: a tick
    # a step, a taller one a beat, and the step the cursor is on lit
    for i in range(BAR):
        x = X0 + i * STEP_W + HEAD_W // 2
        beat = i % BEAT == 0
        here = base + i == S["cur"]
        fill(c, x, RULE_Y - (5 if beat else 2), 1, 5 if beat else 2,
             "cyan" if here else ("grey" if beat else GROOVE))
        if beat:
            c.text(x - 2, RULE_Y + 12, str(i // BEAT + 1),
                   "cyan" if here else "grey", "12")
    # the G line said once, where a clef would have stood
    g = pitch_y(67)
    fill(c, X0 - 8, g - 1, 5, 2, "cyan")
    c.text(4, g + 4, "G", "cyan", "12")
    # the bar's notes, read off the steps
    seen = set()
    for i in range(base, base + BAR):
        n = note_at(i)
        if n and n[0] not in seen:
            seen.add(n[0])
            if n[0] >= base:
                draw_note(c, X0 + (n[0] - base) * STEP_W, n[1], n[2],
                          "green" if ph == n[0] else "white")
            else:  # a note begun in the bar before, still sounding
                fill(c, X0 - 3, pitch_y(n[1]) - 1, 3, 2, "grey")
        if n is None and steps[i] == "OFF" and i % BEAT == 0:
            fill(c, X0 + (i - base) * STEP_W + 2, E4_Y - 2 * DEG + 1, 8, 4, "grey")
    # the ghost: where SEL would put a note, on an empty step
    if not held:
        head(c, X0 + (S["cur"] - base) * STEP_W, pitch_y(S["ghost"]), 0, GHOST)
    # what the hands have, until they use them: on a screen of its own this
    # would be the coat (OCT- + OCT+), not a line living at the foot forever
    if not S["touched"]:
        c.text(4, 234, "KEYS WRITE   K1 STEP  K2 PITCH  K3 VALUE", GHOST, "12")
    c.show()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--udp", nargs="?", const=19780, type=int)
    a = ap.parse_args()
    c = Canvas(udp=a.udp)
    c.keep_glo()
    draw(c)
    last = None
    while True:
        ev = c.events()
        if not ev.shown:
            return
        if ev:
            hands(ev)
        ph = playhead()
        if ev or ph != last:
            draw(c)
            last = ph
        time.sleep(1 / 40)


if __name__ == "__main__":
    main()
