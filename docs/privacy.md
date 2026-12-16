# What Tiki-Toki records

Everything stays on this machine, in `~/.local/share/tiki-toki/` (user-only
permissions). Tiki-Toki makes no network connections.

## Recorded

- **Marks**: the moments the stream was cut, with the intention and label you
  typed, its timebox, whether you were here, away or interrupted, and what cut
  it (you, idle, lock, sleep, off, back). Every change to a mark is kept in a
  history so it can be undone.
- **Plans**: the tasks you add to the plan list, their order, timebox, and
  when you marked them done.
- **Focus checks**: when you were asked whether a window was part of a slice,
  the application's name (never a title), the window's X id, the intention, and
  your answer (yes, no, or none; closing the window counts as no). In a juggle,
  also the intention you said the window was for. Set `focus_checks = no` to stop asking and recording them.
- **Window evidence**: which application had focus, from when to when, its
  window title, and its X window id (a number that tells two windows of the
  same application apart while they are open). Browsers are the exception: a browser's window title is its
  active tab's page title, so browsers (listed in `untitled_apps`) are kept by
  name only. Set `window_titles = no` in `~/.config/tiki-toki/config` to keep
  only the application for every window. Windows of the applications in
  `ignored_apps` (the menu, panel, volume, bluetooth and network applets by
  default) are not recorded at all. Nothing is recorded while you are away.
- **Heartbeat**: the last moment the service was running, so a crash or power
  loss shows up as time away instead of disappearing.

## Never recorded

Keystrokes, mouse movement, screenshots, clipboard, page contents, URLs, or
anything typed into other programs. Idle time is read as a single number
(seconds since your last input), never the input itself.

## Your control

- `tt forget --before DAY` deletes window evidence before a personal day.
- `tt export --with-evidence` writes everything as JSONL; without the flag,
  marks, plans and focus checks, but no window evidence.
- Removing `~/.local/share/tiki-toki/` removes the whole record.
  `scripts/install.sh --uninstall` keeps it on purpose.
- Database migrations first copy the database into `backups/` beside it.

This does not protect against other programs running as your user, root, or
someone with access to the disk; use full-disk encryption for that.
