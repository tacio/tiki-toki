# Tiki-Toki

> Tiki / Toki (時) / tick-tock. The stream of your time, kept where you work.

Tiki-Toki runs quietly in the background and keeps an unbroken record of your
time, counted in [daykeep](../daykeep)'s personal days.

1. **The stream of time never stops.** What you did with a slice of it can be
   labelled or not, and have an intention or not. There are no gaps: every
   moment belongs to exactly one slice.
2. **Time is personal.** Days, stamps and durations follow your daykeep
   profile (`~/.config/daykeep/config`): `14370.5390` is a moment, `.05` is
   a twentieth of your day, and a day turns over at your boundary, not at midnight.
   There are no weeks or months as units.
3. **Lowest possible attrition.** A user service cuts the stream by itself
   when you leave the machine and come back, and records which window had
   focus as evidence. You glance at the panel; one hotkey opens everything else.
4. **Works where work is done.** This machine first (Linux, X11, MATE).
5. **Local-first.** One SQLite file, no cloud. Export and import JSONL, or
   export `START - END` ranges that `daykeep -f` sums directly.

## How it works

The record is a list of *marks*, cuts in the stream. A slice runs from one
mark to the next; the last one is still running.

- **Intention** is what you said you would do, declared when the slice starts.
  You can only declare one while the slice is younger than the grace period
  (`.005`); you cannot intend the past.
- **Label** is what the slice actually was. Add or change it any time.
- **Tags** go along with an intention, a label or a plan: any `#word` in it,
  `write report #work #client ~.04`. They are kept after the name, each once,
  and in a juggle each intention has its own (`write report #work & review PR
  #oss`). What you are doing is the name without them: `- review PR` drops
  `review PR #oss`, and intending `review PR` is being on the plan
  `review PR #oss`. The panel icon and the plan panel leave them out; `tt`,
  `tt day`, `tt plan` and the palette show them. `#123` and `C#` are no tags.
- **Interruptions** (a call, someone at the door, the cat) are slices of
  their own, cut with one key and ended with the same key, which resumes what
  you were doing: the slice after it gets the intention and label of the one
  before. They need no label, so `tt day` can count how often and how
  long; label one later if you like. Idle time does not turn an interruption
  into an away slice; locking the screen or suspending still does. If you
  forget to end one: idle a while (`back_after`, `.001`) and then at the
  keyboard again, the palette asks whether you are back. I resumes, and N
  says what you do now, both from your first input; Esc means you are still
  interrupted.
- **Away** slices start at your last input when you go idle, lock the screen,
  suspend or shut down. Nothing is inferred about them and nothing asks you
  about them; label one yourself if you ever want to.
- **Timeboxes**: an intention can come with how long you mean to give it,
  pomodoro style: type `write report ~.04`, or let the plan say so. Without
  either it has no box, unless you set a default (`timebox`, none out of the
  box). `.002` before it is up (`box_warn`) a notification and a
  soft sound say so, and the panel icon shows what is left. When it is up, a
  sound and a notification tell you, and the palette asks what now.
  Nothing moves on by itself; Esc carries on past the box, and
  More → Day → Timebox (`tt box +.01`) gives it more time. An interruption
  pauses the box. `sound = no` keeps it quiet.
- **Juggles** are for multi-tasking: while one thing compiles or generates,
  you work on another. A slice can intend several things at once,
  `write report & review PR`. In Now, `+ review PR` adds one to what you are
  doing and `- review PR` drops one, any number of them; each is one cut, and
  the timebox carries on (the default one, if any, if it was over). Switching between
  their windows then cuts nothing: the first time you settle on a window, a
  small box asks which intention it is for (1, 2, …, N for neither, or C to
  close it), and that answer holds for as long as you juggle it. A window opened
  during the juggle, of an application you confirmed `learn_after` times for
  just one of them, is not asked about. `tt day` splits
  a juggle by the windows you bound, `write report .0250 · review PR .0110 ·
  shared .0040`; time in windows bound to none of them is shared. Only a
  spaced ` & ` separates: `Q&A prep` is one intention.
- **Plans** are what you mean to do, in order, in the plan panel down one
  side of the screen. A plan never starts by itself: switching is always yours
  to say (Plan → Enter, or Now, which suggests open plans first). A plan is
  done only when you tick it.
- **Asking**: a slice at the machine with no intention gets the palette by
  itself after `.002`, while you can still declare one. In an intended slice a
  small box asks whether a window is part of it: a window you open, as soon as
  it has focus; a window that was already open (perhaps left over from before,
  even the one you are on when the slice begins), the first time you settle on
  it. It asks about windows, not applications, so one terminal or browser window
  per task works; a dialog counts as its window. *Yes* holds for that window and
  that intention, also after an interruption. *No* opens the palette: go back,
  or say what you are doing now. *Close* closes the window and puts you back on
  the one you came from (it counts as a No). After two yeses for the same
  intention, new windows of that application are not asked about
  (`learn_after`); windows already open always are. Unanswered questions go
  away by themselves and are counted. *Pause asking* (More → Q,
  or the tray menu) stops all of this for the session.
- **Nothing catches your typing**: whatever opens by itself (the palette when
  time is up or a slice has no intention, the focus question) waits for a
  pause in your typing before it takes focus. Its keys then stay dimmed and do
  nothing until you have stopped typing for a moment; a key pressed before
  that starts the wait over. The palette you open yourself takes keys at once.
- **Window evidence** (application and title of the focused window; browsers
  by name only, since their title is the open tab's) is kept apart from what you declare. It shows what a slice looked like and where
  you switched, and never labels anything by itself. The desktop's own controls
  (the menu, the panel, the volume, bluetooth and network applets; `ignored_apps`)
  are not evidence at all: opening one leaves focus on the window you came from.
  To add one, open the palette over it and press M X, or `tt ignore APP`.

## Daily use

Press the right Win key. The palette opens on *Home*: where you are (the slice,
its timebox, the plan you are on) and five actions. Press a key, or move with
the arrows and press Enter, or click. Esc goes back one screen, and closes the
palette from Home. Each action has exactly one place:

```text
N  Now…        what you are doing now: write report, or write report ~.04
               (empty: cut with nothing said); open plans are suggested first.
               + review PR juggles one more, - review PR drops one
I  Interrupted / Back from interruption
A  Away        lock the session and turn the screens off
P  Plan        your plans, in order
     A Add…  ·  Enter start now  ·  Space done  ·  Del remove (twice)  ·  Alt+↑↓ move
M  More
     D Day      today's slices; ←→ other days, H hours and minutes; on a slice:
                L Label…  ·  B Timebox…  ·  S Split at… (it ended earlier)
                J Join with previous  ·  V Move start…  ·  E Evidence
     U Undo…    shows what it would revert, then asks
     E Export…  I Import…  F Forget window evidence…
     C Edit config  ·  R Restart service  ·  K Doctor
     P Fold plan panel  ·  Q Pause asking
     X Ignore the window you were on (it is no evidence of anything)
```

An interruption is one key, I, with no typing. Press it again when it is over
and you are back on what you intended before it; saying what you do now (N)
also ends it. Once it has seen you idle a while and back at the keyboard (and
asked), I and N, and starting a plan, cut at your first input after that idle
stretch, not at the key; Esc on that question leaves it at the key. Split at… is how you say a slice ended earlier: type `@` to list
the moments the focused window switched, pick one, and say what came after.
Undo reverts your last change to the slices, one change at a time; plans and
window evidence are not part of it.

Away locks the session (`mate-screensaver-command --lock`, else
`xdg-screensaver lock` or `loginctl lock-session`) and turns the screens off. The
lock makes it an away slice, and coming back works like after any lock.

The panel icon shows the current slice and how long it has run, like
`write report .0417`, `interrupted .0021` or `away .0123`; with a timebox,
`write report .0123/.0200`, in its last `.002` `write report .0015 left`, and
once it is over `write report +.0012`. In a
juggle it shows the intention of the window you are in and how many others,
`review PR (+1) .0123/.0200`, and the plan panel marks that one's plan. Its
menu opens the palette and pauses asking.

When you come back, nothing asks where you were: once you have been back a
moment without saying what you are doing, the palette asks what you are doing now.

### The plan panel

A strip down the side of your primary monitor that is an edge of the whole
screen (here, the laptop's left edge), so maximised windows leave room for it.
`panel_monitor = HDMI-1-0` or `panel_side = right` put it elsewhere; on an
edge between two monitors it floats above windows instead. It is for glancing:
the slice you are in with the time left in its box, then your plans. You can
tick one done, select one and press Delete to remove it or Alt+Up/Down to move
it; you add and start plans in the palette (P). Click its header, or use
More → Fold plan panel, to fold it to a thin strip that shows only the time left.

### From the terminal

```console
$ tt                         # the slice you are in
since 14370.4564  .0417  write report  [intended]
$ tt now write report        # cut now, with an intention
$ tt cut .45 browsing        # forgot to cut: it ended at .45
$ tt label -1 lunch          # label the slice before this one
$ tt now write report ~.04    # the same, with a timebox
$ tt now + review PR         # juggle one more (tt now - review PR drops it)
$ tt now 'build & docs'      # several at once (quote the &)
$ tt now 'write report #work' # tagged (quote the #, or the shell drops it)
$ tt box +.01                # more time for this one (box LEN, box none)
$ tt plan add review PR ~.01 # plan it; tt plan lists, done N, rm N, mv N TO
$ tt interrupt               # interrupted; again when it is over, to resume
$ tt away                    # lock the session and turn the screens off
$ tt undo --dry-run          # what undo would revert
$ tt undo                    # revert your last change to the slices
$ tt day                     # today: slices, evidence, totals
$ tt day -1 --hm             # yesterday, in hours and minutes
$ tt evidence                # focus and switch points of this slice
$ tt ignore Blueman-manager  # never evidence (alone: list; --remove to undo)
$ tt export > record.jsonl   # everything, lossless
$ tt import record.jsonl     # merge it back (idempotent)
$ tt export --format daykeep --name lunch | daykeep -s --hm
$ tt export --format daykeep --presence interrupted   # every interruption, as ranges
$ tt config --edit           # open your config; then `tt restart`
```

REF, wherever a moment is expected: `14370.4512`, `.4512` (today), `70.45`
(most recent day ending in 70), `10:48`, or `-.01` (that long ago). Where a
slice is expected, `0` is the current one and `-1` the one before.

## Install

```sh
scripts/install.sh          # preview what will be installed where
scripts/install.sh --apply  # install
scripts/install.sh --uninstall
```

It installs `tt` into `~/.local/bin` (an environment that sees the system
PyGObject), a systemd user service started at login by an autostart entry,
and two MATE keybindings in free custom slots that run `tt prompt`, which opens
the palette: the right Win key on its own, and Ctrl+Alt+Z for a laptop keyboard,
which has no right Win key. Set `HOTKEY='<Primary><Alt>t'` to choose another main
key, and `HOTKEY2=…` another laptop key (`HOTKEY2=` skips it); neither takes a
key that is already bound. An upgrade moves
the palette off Ctrl+Alt+Space, the hotkey of earlier versions, and removes
their Ctrl+Alt+I and Ctrl+Alt+P bindings (both are in the palette now). (Left
Win combinations do not work on Linux Mint while mintmenu holds the left Win
key; it leaves the right one alone.) Your data stays in
`~/.local/share/tiki-toki`; an upgrade that changes its schema first saves a
copy in `backups/`. `tt doctor` checks the pieces.

Settings live in `~/.config/tiki-toki/config` (`tt config` prints the
defaults; More → Edit config opens it, and More → Restart service applies it). Epoch and day length always come from daykeep's own config.

## Development

```sh
make check                   # ruff, mypy --strict, pytest
TIKITOKI_DATA_DIR=$(mktemp -d) uv run tt daemon
```

`TIKITOKI_NOW=@UNIX` pins the clock, like daykeep's `DAYKEEP_NOW`. The
daykeep tests compare against the installed `daykeep` binary when present.

See [docs/privacy.md](docs/privacy.md) for what is and is not recorded.

## License

GPLv3 or later.
