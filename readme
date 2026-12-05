<p align="center">
  <img src="./images/6fZB8q9j.jpeg" alt="Project Logo" width="300" />
</p>

fdtui is a terminal based file transfer wrapper for the high performance protocol FDT.

It is a two-panel file manager in the style of Midnight Commander: local files
on the left, remote files on the right, and at the bottom the transfer queue
(or the activity log of past transfers) next to the messages. Remote browsing goes through lftp, so any protocol lftp supports
works. For fdt:// connections the remote side is browsed over SFTP, and each
queued copy is handed to FDT (https://github.com/fast-data-transfer/fdt).


REQUIREMENTS

  Local:   Python 3.11+, lftp; Java for fdt://
  Remote:  an ssh/sftp server; for fdt:// also Java and fdt.jar
           sha256sum or shasum for verification (optional)

fdtui looks for fdt.jar at ~/.config/fdtui/fdt.jar. If it isn't there, fdtui
downloads it at start-up (with lftp, wget or curl) from
https://github.com/fast-data-transfer/fdt/releases/download/0.27.0/fdt.jar
The server needs its own copy, by default at ~/.config/fdtui/fdt.jar there too.
When you connect with fdt://, fdtui checks for it and, if it is missing,
copies the local jar over sftp, with a progress bar. It also warns if the
server has no Java.


INSTALL

  python3 -m venv .venv
  .venv/bin/pip install -e .          # add [dev] for the tests
  .venv/bin/fdtui                     # or: .venv/bin/python -m fdtui

  fdtui [URL] [-d LOCAL_DIR]          # URL connects on start, e.g. fdt://me@host


CONNECTING (F9)

  fdt://user@host[:ssh-port][/path]   browse over SFTP, transfer with FDT
  sftp://user@host[:port][/path]      browse and transfer with lftp
  ftp:// ftps:// fish:// http:// https://   (anything lftp can open)
  user@host                           same as sftp://user@host

Leave the password empty to use ssh keys or the ssh agent. Password login with
fdt:// also needs `sshpass`, because fdtui starts the remote FDT server with ssh.

Servers you connect to are remembered (without passwords) in fdtui.conf, under
[servers] recent. The Connect dialog lists the ones matching what you type:
press Down to move into the list and Enter to connect. Right arrow accepts the
inline suggestion. Turn this off, or forget the list, in Settings (S).


KEYS

  F1  help (keys, URL examples)          F2  edit the file under the cursor
  F3  lower the highlighted transfer's priority    F4  raise its priority
  F5  queue a copy to the other panel    F6  queue a move (delete the source after)
  F7  make directory    F8  delete    F9  connect    F10  quit

  Tab              switch panel              Enter / Backspace   open dir / parent
  Insert           mark and move down (also Space)   + - *       mark all / none / invert
  T                transfer queue            A                   activity log
  S                settings                  P                   start / stop the queue
  Shift+F6         rename                    Ctrl+R              rescan
  Ctrl+\, Ctrl+B   bookmarks                 Ctrl+D              disconnect
  Ctrl+H           show dot files
  In the queue:    Delete removes a job, R retries a failed one, C clears done ones

F5 and F6 queue the marked files (or the one under the cursor) for transfer to
the other panel's directory. P starts the queue, which runs one job at a time,
in queue order (F3/F4 reorder it). Stopping the queue aborts the running job.
Directories it had already finished are skipped when the job runs again.

A move (F6) deletes the source only after the transfer succeeded. If you ticked
"Verify", the source is deleted only after verification succeeds.

F2 opens the file in $VISUAL, $EDITOR, or else nano/vim/vi. A remote file is
fetched into a temporary directory under /tmp. When the editor exits, the file
is sent back if it changed.

The F5/F6 dialog has a "Verify with sha256" box (default: [transfer] verify).
After each copy, every file is hashed on both sides: locally with Python's
hashlib, and on the server with sha256sum (or `shasum -a 256`) over ssh. A
mismatch or missing file fails the job and is listed in Messages. This works
for sftp://, fish:// and fdt://, but not ftp:// or http://, which give no shell.


ACTIVITY LOG AND HISTORY

A shows the activity log in place of the transfer queue (T goes back). Each
finished job has one line: name, size, start and end time, duration, average
rate (whole job, start-up included), whether it was verified, and the result.

With history on (the default; switch it in Settings), the log is also written
to ~/.config/fdtui/history.log and reloaded at start-up. The file is
tab-separated, one transfer per line:
  start end seconds direction action method server source destination bytes verified result error
"Clear history" in Settings deletes the file.


SETTINGS (S)

Theme (previewed as you move through the list), transfer history on/off,
remembering servers on/off, verification on by default, and dot files. Save
writes them to fdtui.conf, keeping the rest of the file as it is.


BOOKMARKS

Ctrl+\ (as in MC) or Ctrl+B opens the bookmark list. A or Insert bookmarks
the active panel's directory: a local path, or for the remote panel the server
URL plus path (e.g. fdt://me@hpc/data/in). Enter goes to a bookmark, connecting
to the server if needed. Del removes one. Bookmarks are stored one per line,
as name<TAB>location, in ~/.config/fdtui/bookmarks.


THEMES

dark-blue (default, classic MC), burnt-orange, solarized and dracula, chosen in
Settings (S). You can also define your own theme in fdtui.conf, based on a
built-in one:

  [themes.mine]
  base = "dracula"
  cursor_bg = "#ff79c6"

The keys are listed in the generated fdtui.conf and in fdtui/themes.py.


CONFIGURATION

~/.config/fdtui/fdtui.conf (TOML) is created on first run:

  [ui]
  theme = "dark-blue"
  show_hidden = false

  [history]
  enabled = true              # keep history.log

  [servers]
  remember = true             # remember servers for autocomplete
  recent = []                 # filled in by fdtui

  [transfer]
  verify = false              # default for the F5/F6 "Verify with sha256" box

  [fdt]
  java = "java"               # local java for the FDT client
  jar = "~/.config/fdtui/fdt.jar"           # downloaded if missing
  remote_java = "java"
  remote_jar = ".config/fdtui/fdt.jar"      # relative to the remote login directory
  port = 54321                # remote FDT server port
  streams = 4                 # FDT -P
  restrict_to_client = true   # FDT -f <your IP> on the server (IPv4 only)
  extra_args = []             # e.g. ["-limit", "100M"]

  [ssh]
  options = []                # extra ssh options, e.g. ["-o", "StrictHostKeyChecking=accept-new"]

Unknown host keys are not accepted automatically: ssh to the host once first,
or add an ssh option as shown above.


HOW FDT TRANSFERS WORK

* On the first fdt:// transfer, fdtui runs `ssh host sh -c '...'`. The remote
  script starts `java -jar fdt.jar -p PORT` and waits on stdin. When fdtui
  disconnects or the ssh session drops, the remote server is killed.
* Each job runs the local FDT client (`-c host -p PORT [-pull] -d DEST -fl LIST`).
  Progress comes from FDT's `-reportDelay 1` "Net In/Out" lines.
* FDT 0.27 drops directory structure on the receiving side: it keeps only each
  file's base name, even with -r. So fdtui walks the tree itself and runs FDT
  once per directory, with a matching -d. Empty directories are created
  separately.
* Each FDT run has about 5 s of fixed start-up and shutdown overhead, so trees
  with many small directories are slow. A small patch to FDT (keep relative
  paths in FDTWriterSession) would allow one run per job.
* File names are always passed with -fl, because FDT reads any argument
  containing ':' as scp-style host:path.
* After an aborted session, a standalone FDT server sometimes can't open a
  new transfer port, and the next client hangs. fdtui restarts the remote
  server after a stop or failure. If a client goes 60 s without a progress
  line, fdtui kills it, restarts the server and retries (up to 3 runs in all).


LAYOUT

  fdtui/app.py          Textual app, key bindings, actions
  fdtui/ui/             panels, dialogs, transfer pane, F-key bar
  fdtui/fs/local.py     local filesystem
  fdtui/fs/lftp.py      long-running lftp process for remote browsing
  fdtui/fdt.py          remote FDT server over ssh, FDT client, progress parsing
  fdtui/transfer.py     transfer queue; FDT jobs and lftp jobs
  fdtui/verify.py       sha256 verification (local hashlib, remote sha256sum over ssh)
  fdtui/jar.py          downloading fdt.jar
  fdtui/remote_setup.py checking for / copying fdt.jar to a server, Java check
  fdtui/activity.py     activity log and history.log
  fdtui/themes.py       color palettes
  fdtui/connection.py   one server connection (lftp session + FDT server)


TESTS

  .venv/bin/pytest tests/test_units.py
  # end to end against a real ssh host (localhost works):
  FDTUI_IT_HOST=localhost FDTUI_IT_JAR=~/fdt.jar FDTUI_IT_REMOTE_JAR=$HOME/fdt.jar \
      .venv/bin/pytest tests/test_integration.py
  # add FDTUI_IT_NET=1 to also test downloading fdt.jar
