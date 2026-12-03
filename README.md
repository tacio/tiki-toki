# Tiki-Toki

> Tiki / Toki (時) / tick-tock. The stream of your time, kept where you work.

Tiki-Toki runs quietly in the background and keeps an unbroken record of your
time, counted in [daykeep](../daykeep)'s personal days.

1. **The stream of time never stops.** What you did with a slice of it can be
   labelled or not, and have an intention or not. There are no gaps: every
   moment belongs to exactly one slice.
2. **Time is personal.** Days, stamps and durations follow your daykeep
   profile (`~/.config/daykeep/config`): `14370.5390` is a moment, `.0625` is
   ninety minutes, and a day turns over at your boundary, not at midnight.
   There are no weeks or months as units.
3. **Lowest possible attrition.** A user service cuts the stream by itself
   when you leave the machine and come back, and records which window had
   focus as evidence. You glance at the panel; a hotkey takes one line.
4. **Works where work is done.** This machine first (Linux, X11, MATE).
5. **Local-first.** One SQLite file, no cloud. Export and import JSONL, or
   export `START - END` ranges that `daykeep -f` sums directly.

## How it works

The record is a list of *marks*, cuts in the stream. A slice runs from one
mark to the next; the last one is still running.

- **Intention** is what you said you would do, declared when the slice starts.
  You can only declare one while the slice is younger than the grace period
  (`.0050`, about 7 minutes); you cannot intend the past.
- **Label** is what the slice actually was. Add or change it any time.
- **Interruptions** (a call, someone at the door, the cat) are slices of
  their own, cut with one key and ended with the same key, which resumes what
  you were doing: the slice after it gets the intention and label of the one
  before. They need no label, so `tt day` can count how often and how
  long; label one later if you like. Idle time does not turn an interruption
  into an away slice; locking the screen or suspending still does.
- **Away** slices start at your last input when you go idle, lock the screen,
  suspend or shut down. They stay unlabelled until you say what they were;
  nothing is inferred.
- **Window evidence** (application and title of the focused window; browsers
  by name only, since their title is the open tab's) is kept apart from what you declare. It shows what a slice looked like and where
  you switched, and never labels anything by itself.

## Daily use

Press the hotkey (Ctrl+Alt+Space by default) and type one line:

| You type | Enter does |
|---|---|
| `write report` | cut now; the new slice intends *write report* |
| `@.45 browsing` | it ended earlier: cut at `.45`; `.45` → now was *browsing* |
| `@` | lists the moments focus switched in this slice; arrows and Enter pick one |
| Shift+Enter | label the current slice instead of cutting |
| Ctrl+Enter | label the previous slice (what was that absence?) |

For an interruption, press Ctrl+Alt+I instead: no typing. Press it again when
it is over and you are back on what you intended before it. Typing a new
intention with Ctrl+Alt+Space also ends it.

The panel shows the current slice and how long it has run, like
`write report .0417`, `interrupted .0021` or `away .0123`. Its menu has the
same actions (including *Interrupted* / *Back from interruption*), your
recent intentions (one click starts one) and today's view.

When you come back after a long absence, a notification offers to label it or
to resume what you intended before you left.

### From the terminal

```console
$ tt                         # the slice you are in
since 14370.4564  .0417  write report  [intended]
$ tt now write report        # cut now, with an intention
$ tt cut .45 browsing        # forgot to cut: it ended at .45
$ tt label -1 lunch          # label the slice before this one
$ tt interrupt               # interrupted; again when it is over, to resume
$ tt undo                    # revert your last change
$ tt day                     # today: slices, evidence, totals
$ tt day -1 --hm             # yesterday, in hours and minutes
$ tt evidence                # focus and switch points of this slice
$ tt export > record.jsonl   # everything, lossless
$ tt import record.jsonl     # merge it back (idempotent)
$ tt export --format daykeep --name lunch | daykeep -s --hm
$ tt export --format daykeep --presence interrupted   # every interruption, as ranges
```

REF, wherever a moment is expected: `14370.4512`, `.4512` (today), `70.45`
(most recent day ending in 70), `10:48`, or `-.0104` (that long ago). Where a
slice is expected, `0` is the current one and `-1` the one before.

## Install

```sh
scripts/install.sh          # preview what will be installed where
scripts/install.sh --apply  # install
scripts/install.sh --uninstall
```

It installs `tt` into `~/.local/bin` (an environment that sees the system
PyGObject), a systemd user service started at login by an autostart entry,
and MATE keybindings in the first free custom slots: Ctrl+Alt+Space for
`tt prompt` and Ctrl+Alt+I for `tt interrupt`. Set
`HOTKEY='<Primary><Alt>t'` or `INTERRUPT_HOTKEY='Pause'` to choose others. It
never takes a key that is already bound. (Super combinations do not work on Linux
Mint while mintmenu holds the Super key.) Your data stays in
`~/.local/share/tiki-toki`; an upgrade that changes its schema first saves a
copy in `backups/`. `tt doctor` checks the pieces.

Settings live in `~/.config/tiki-toki/config` (`tt config` prints the
defaults). Epoch and day length always come from daykeep's own config.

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
