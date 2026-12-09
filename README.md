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

fdtui looks for fdt.jar at ~/.config/fdtui/fdt.jar, then at
/usr/share/fdtui/fdt.jar (installed by the Debian package). If neither is
there, fdtui downloads it at start-up (with lftp, wget or curl) from
https://github.com/fast-data-transfer/fdt/releases/download/0.27.0/fdt.jar
The server needs its own copy, by default at ~/.config/fdtui/fdt.jar there too.
When you connect with fdt://, fdtui checks for it and, if it is missing,
copies the local jar over sftp, with a progress bar.

FDT needs Java 8 or newer on both computers. When you connect with fdt://,
fdtui checks both sides. If either has no Java (or one that is too old), a
dialog shows the system it found and the package and command that install a
headless Java runtime there, for example:

  Debian, Ubuntu       openjdk-NN-jre-headless (the newest apt offers)   apt-get
  Fedora               java-NN-openjdk-headless / java-latest-...        dnf
  RHEL, Rocky, Alma    java-21-openjdk-headless (or the newest offered)  dnf / yum
  Arch, Manjaro        jre-openjdk-headless                              pacman
  openSUSE             java-21-openjdk-headless                          zypper
  Alpine               openjdkNN-jre-headless                            apk
  FreeBSD              openjdk21                                         pkg
  macOS                Eclipse Temurin (Homebrew cask temurin)           brew

"Install" hands the terminal to the command (over `ssh -t` for the server), so
sudo, doas or su can ask for a password, then checks Java again. Where fdtui
doesn't know the system, the dialog says so and you install Java by hand.


INSTALL

  python3 -m venv .venv
  .venv/bin/pip install -e .          # add [dev] for the tests
  .venv/bin/fdtui                     # or: .venv/bin/python -m fdtui

  fdtui [URL] [-d LOCAL_DIR]          # URL connects on start, e.g. fdt://me@host


DEBIAN PACKAGE

  sudo apt install debhelper dh-python pybuild-plugin-pyproject python3-all python3-setuptools
  dpkg-buildpackage -us -uc -b        # writes ../fdtui_0.4.0_all.deb
  sudo apt install ../fdtui_0.4.0_all.deb

The package depends on Debian's python3-textual (8 or newer, as in Debian
forky/sid) and lftp, and includes fdt.jar 0.27.0 in /usr/share/fdtui/. fdtui
uses that jar unless ~/.config/fdtui/fdt.jar exists, so nothing is downloaded.
fdt.jar isn't kept in git: the build fetches it into vendor/ and checks it
against debian/fdt.jar.sha256. To use a copy you already have, run
`sh debian/get-fdt-jar path/to/fdt.jar` first.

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

  F1, ?  help (keys, URL examples)       F2  edit the file under the cursor
  F3  lower the highlighted transfer's priority (1-5)    F4  raise it
  F5  queue a copy to the other panel    F6  queue a move (delete the source after)
  F7  make directory    F8  delete    F9  connect    F10  quit
  F11 fewer sftp threads    F12 more sftp threads    (only with sftp://)

  Tab, Shift+Tab   next / previous pane      Enter / Backspace   open dir / parent
  Insert           mark and move down (also Space)   + - *       mark all / none / invert
  Home, End        first / last entry        Ctrl+F, /           search (filter as you type)
  T                transfer queue            A                   activity log
  S                settings                  P                   start / stop the queue
  Shift+F6         rename                    Ctrl+R              rescan
  Ctrl+\, Ctrl+B   bookmarks                 Ctrl+D              disconnect
  Ctrl+H           show dot files            I                   information
  In the queue:    1-5 set the priority, Delete or F8 removes a job, R retries, C clears done ones

Tab moves through the three panes: local panel, remote panel, then the bottom
pane (the transfer queue, or the activity log after A). Home, End and Ctrl+F
work in all of them.

The mouse works too: click a file (or any pane) to move the cursor and focus
there, and click the function key bar at the bottom to run that key. Double-
click a directory to open it, ".." to go up, or a file to copy it to the other
panel's directory: it is queued with your default verify setting and the queue
starts, without the F5 dialog. Double-clicking the remote panel while
disconnected opens Connect. The wheel scrolls lists.

When you mark entries with Insert, the panel's bottom border shows how many
directories and files are marked and their total size. Directory sizes are
worked out in the background (on the server over ssh where possible) and shown
in the Size column; "(counting…)" means some are still being added up.

Ctrl+F (or /) opens a search line at the bottom of the pane. Typing narrows the
list to names containing what you type (ignoring case); a pattern with * or ?
matches whole names, e.g. *.txt. While the search line is open, the arrow keys
and Page Up/Down move through the list, Insert marks the entry under the cursor,
and the F-keys work as usual, so F5 copies what you marked. Enter or Ctrl+F keeps
the filter and returns to the list, Esc clears it. Changing directory clears it
too. + (mark all) marks only what the filter shows.

F5 and F6 queue the marked files (or the one under the cursor) for transfer to
the other panel's directory. In the dialog, Enter picks "Queue & start"; choose
"Queue" to line up several copies first, then press P to start the queue. The
queue runs one job at a time.
Stopping the queue aborts the running job; directories it had already finished
are skipped, and partial files continued (sftp), when the job runs again.

Each job has a priority from 1 to 5, shown in the P column; new jobs get 3.
Higher priorities run first, and jobs with the same priority run in the order
they were queued. The queue is listed in the order it will run. Set a priority
with the number keys in the queue, or F3 (lower) / F4 (raise) from anywhere.
Priority 5 is urgent: it pauses the running transfer at once and starts the
urgent job (starting the queue if it was stopped). The paused job goes back in
the queue and continues afterwards. A job that is verifying, or deleting its
source after a move, is not interrupted; the urgent job runs right after it.

SFTP THREADS (F11, F12)

While connected with sftp://, the title bar shows "[sftp threads: N]" and the
function key bar gains F11 (fewer) and F12 (more). Downloads fetch each file
over N connections at once with lftp's pget (pget -n N for a file, mirror
--use-pget-n=N for a directory), which is often faster over long, high-latency
links. N starts at 2 ([transfer] sftp_threads) and goes from 1 to 16. A change
applies from the next job that starts; the one running keeps its count.
Uploads always use one connection: lftp can't split an upload. The keys and the
count are hidden for other protocols, including fdt://, where FDT's own streams
setting applies.

A move (F6) deletes the source only after the transfer succeeded. If you ticked
"Verify", the source is deleted only after verification succeeds.

F2 opens the file in nano, or vim if there is no nano, or vi. Set another
editor (e.g. "emacs -nw") in Settings. A remote file is fetched into a
temporary directory under /tmp. When the editor exits, the file is sent back
if it changed.

I shows information about the directory under the cursor (or the panel's own
directory, on ".."): name, full path, number of files and directories, total
size, and disk usage as `du -sh` reports it. On sftp://, fish:// and fdt://
servers the counting runs on the server over ssh; on others it lists the tree
through lftp. On a file, I shows its size, time and permissions.

Sizes are shown with IEC binary prefixes: 1 KiB = 1024 bytes, then MiB, GiB, TiB.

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
remembering servers on/off, verification on by default, dot files, and the
F2 editor (empty means nano, else vim, else vi). Save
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
  editor = ""                 # F2 editor; empty: nano, else vim, else vi

  [history]
  enabled = true              # keep history.log

  [servers]
  remember = true             # remember servers for autocomplete
  recent = []                 # filled in by fdtui

  [transfer]
  verify = false              # default for the F5/F6 "Verify with sha256" box
  sftp_threads = 2            # sftp:// download connections per file (1-16), F11/F12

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


LICENSE

fdtui is licensed under the GNU General Public License, version 3 (see LICENSE).
The Debian package also contains fdt.jar from FDT, which is Apache-2.0 licensed.
