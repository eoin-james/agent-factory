"""Run a command under macOS sandbox-exec: the only way the factory touches code a builder could
have written (a work clone, a checkout of its commits). Loaded by path from bin/site-run
(standard library only). Never falls back to running unsandboxed: no sandbox = RuntimeError.

The profile starts from allow-default (a full deny-default profile breaks git's xcrun shim) and
then takes away what matters:
  network*                no network (network="tls", the prepare step only, lib/prepare.py: outbound TCP to port 443
                          and the DNS socket; loopback and every other unix socket stay closed)
  mach-lookup, appleevent-send, lsopen
                          nothing can ask the system to act for it (open, osascript, launchctl,
                          Apple events). No mach service had to be allowed: sh, git, python3,
                          test, grep, ls, cat, sleep, seq all run with none.
  process-exec of launchers
                          open, osascript, launchctl and friends cannot even start (belt and
                          braces: osascript -e 1 runs in-process, so only this stops it)
  file-write*             nothing but the folders given (and /dev/null)
  file-read-data          denied everywhere, then allowed only for READ_SYSTEM (what sh, git, python3,
                          test, grep need), the folders given, and python3's own folders. So another
                          temp folder, /Volumes, /Users and the installer's HOME are unreadable (a
                          path can still be stat-ed: git needs that on the way to a repo).
  signal                  only to processes of the same sandbox (a command cannot kill anything else)
After every command, anything still running that was seen below it, or holds the run's marker file (MARK, kept open
in every child through INHERIT), is killed and listed (sweep). One found only by its cwd, executable or an open file
under the run's folders is never killed: started during the command, it is a problem (RuntimeError: the item is held
stuck); older, it is listed as "not ours".
"""

import contextlib
import os
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
from pathlib import Path

SANDBOX_EXEC = "/usr/bin/sandbox-exec"
LAUNCHERS = (
    "/usr/bin/open", "/usr/bin/osascript", "/bin/launchctl", "/usr/bin/launchctl",
    "/usr/bin/automator", "/usr/bin/shortcuts", "/usr/bin/say", "/usr/bin/osacompile",
    "/usr/bin/sudo", "/usr/bin/su", "/usr/bin/security", "/usr/bin/defaults", "/usr/bin/pbcopy",
    "/usr/bin/pbpaste", "/usr/bin/screencapture", "/usr/bin/afplay", "/usr/sbin/screencapture",
)  # fmt: skip
SYSTEM_PATH = ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]
TOOL_ENV = {
    "PATH": ":".join(SYSTEM_PATH),
    "LC_ALL": "C",
}  # system tools whose output is parsed: stable text in any locale
# the only system places a plain tool reads (found by running sh, git, python3, test, grep, ls, cat)
READ_SYSTEM = (
    "/usr", "/bin", "/sbin", "/System", "/Library", "/private/etc", "/etc", "/private/var/db/timezone",
    "/private/var/db/dyld", "/private/var/select", "/dev", "/opt/homebrew", "/var/db/timezone",
    "/private/var/db/datadetectors",
)  # fmt: skip


def _q(p):
    return '"' + str(Path(p).resolve()).replace("\\", "\\\\").replace('"', '\\"') + '"'


def tool_dirs():
    """Folders of python3 (and what it resolves to), so a command can run it."""
    py = shutil.which("python3")
    return sorted({str(Path(py).parent), str(Path(py).resolve().parent)}) if py else []


def git_binary():
    """The real git. /usr/bin/git is a shim that asks xcrun (which needs mach services and a cache
    file the sandbox rightly refuses), so name the binary it would run. Runs outside the sandbox,
    the system's own tool, and only ever names a path."""
    found = shutil.which("git", path=":".join(SYSTEM_PATH + tool_dirs())) or "/usr/bin/git"
    if found == "/usr/bin/git":
        try:
            r = subprocess.run(
                ["/usr/bin/xcrun", "-f", "git"],
                capture_output=True,
                env=TOOL_ENV,
                text=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return found
        real = r.stdout.strip()
        if r.returncode == 0 and real.startswith("/") and os.access(real, os.X_OK):
            return real
    return found


def path_value():
    return ":".join([*SYSTEM_PATH, *tool_dirs()])


def developer_dirs():
    """The developer tools folder the /usr/bin shims (python3, git ...) hand over to, if it is an app
    bundle (Xcode.app); the Command Line Tools are under /Library, already readable."""
    try:
        r = subprocess.run(
            ["/usr/bin/xcode-select", "-p"],
            capture_output=True,
            env=TOOL_ENV,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    parts = Path(r.stdout.strip()).parts
    if r.returncode == 0 and len(parts) > 3 and parts[1] == "Applications" and parts[2].endswith(".app"):
        return [str(Path(*parts[:3]))]
    return []


def _under_home(p):
    home = Path.home().resolve()
    q = Path(p).resolve()
    return q == home or home in q.parents


def home_tools():
    """Tools (python3, git) that resolve to a place under the installer's HOME, as 'name -> path'. The
    profile never widens reads to such a folder (HOME holds the user's data), so a command needing one
    could not run: the caller holds the item with the message in HOME_TOOL_MSG instead."""
    out = []
    for name, path in (("python3", shutil.which("python3")), ("git", git_binary())):
        if path and _under_home(path):
            out.append(f"{name} -> {Path(path).resolve()}")
    return out


HOME_TOOL_MSG = "a tool the sandbox needs is installed under your HOME; install python3 and git from the system or homebrew"


def python_prefix():
    """Folder of python3's install (so its libraries can be read), unless that would be the whole HOME or /."""
    py = shutil.which("python3")
    if not py:
        return []
    out = []
    home = Path.home().resolve()
    for b in {Path(py).resolve().parent, Path(py).parent.resolve()}:
        pre = b.parent
        if str(pre) != "/" and pre != home and pre not in home.parents:
            out.append(str(pre))
        out.append(str(b))
    return sorted(set(out))


TLS_ONLY = (  # network="tls": the last matching rule wins, so loopback is denied after the port-443 allow
    '(allow network-outbound (remote tcp "*:443"))', '(deny network-outbound (remote ip "localhost:*"))',
    '(allow network-outbound (literal "/private/var/run/mDNSResponder"))',
)  # fmt: skip


def profile(write, read, hidden, network=False):
    """SBPL text. write/read: folders a command may write / read; hidden: folders it may not read
    (read wins for the folders listed in it). Everything else outside READ_SYSTEM is unreadable. network="tls": only
    outbound TCP to port 443 and DNS (the prepare step only); every other limit stays."""
    subs = lambda ps: " ".join(f"(subpath {_q(p)})" for p in ps)
    sysr = [p for p in READ_SYSTEM if os.path.exists(p)]
    lits = " ".join(f"(literal {_q(p)})" for p in LAUNCHERS)
    own = [
        *read,
        *write,
        *(d for d in [*tool_dirs(), *python_prefix(), *developer_dirs()] if not _under_home(d)),
    ]
    return "\n".join([
        "(version 1)", "(allow default)",
        "(deny network*)", *(TLS_ONLY if network == "tls" else ()), "(deny mach-lookup)", "(deny appleevent-send)", "(deny lsopen)",
        "(deny signal)", "(allow signal (target same-sandbox))",
        f"(deny process-exec {lits})",
        "(deny file-write*)", f'(allow file-write* {subs(write)} (literal "/dev/null"))',
        "(deny file-read-data)", f'(allow file-read-data (literal "/") {subs(sysr)})',  # "/" itself: dyld needs it
        f"(deny file-read-data {subs(hidden)})", f"(allow file-read-data {subs(own)})", "",
    ])  # fmt: skip


def _started(text):
    """Epoch seconds of a ps lstart text, or None."""
    try:
        t = text.split()  # "Sun  1 Nov 16:43:27 2026" on this macOS ("Sun Nov  1 ..." on others)
        if len(t) == 5 and t[1].isdigit():
            t[1], t[2] = t[2], t[1]
        return time.mktime(time.strptime(" ".join(t), "%a %b %d %H:%M:%S %Y"))
    except ValueError:
        return None


def _ps_table():
    """{pid: (ppid, start time text, command)} of every process, from ps, or None if ps failed or its
    output could not be read (lines came back and none parsed): the caller must not trust an empty table."""
    try:
        r = subprocess.run(["/bin/ps", "-axww", "-o", "pid=,ppid=,lstart=,command="], capture_output=True,
                           timeout=30, check=False, env=TOOL_ENV)  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    rows, lines = {}, r.stdout.decode("utf-8", "replace").splitlines()
    for ln in lines:
        m = re.match(
            r"\s*(\d+)\s+(\d+)\s+(\w{3}\s+(?:\w{3}\s+\d+|\d+\s+\w{3}) [\d:]{8} \d{4})\s+(.*)",
            ln,
        )
        if m:
            rows[int(m.group(1))] = (int(m.group(2)), m.group(3), m.group(4))
    return rows if rows else None


def _descendants(root, rows):
    kids, todo = set(), [root]
    while todo:
        cur = todo.pop()
        for pid, (ppid, _, _) in rows.items():
            if ppid == cur and pid not in kids:
                kids.add(pid)
                todo.append(pid)
    return kids


class Watch(threading.Thread):
    """While a command runs, remember every process that is (or was) below it: a double fork that
    escapes its process group with setsid is still seen as a child for a moment."""

    def __init__(self, root):
        super().__init__(daemon=True)
        self.root, self.seen, self.stop = root, {}, threading.Event()

    def run(self):
        while not self.stop.is_set():
            rows = _ps_table() or {}
            for pid in _descendants(self.root, rows):
                self.seen.setdefault(pid, rows[pid][1])
            self.stop.wait(0.05)


def _lsof_under(dirs):
    """{pid: names under dirs} of this user's processes with a cwd, executable or any open file under one of
    dirs (a dir may also be a single file). None (never trusted) if lsof could not run, exited non-zero (even with
    some output), gave nothing (it always lists us) or printed a line that is not a p, f or n field."""
    try:
        r = subprocess.run(["/usr/sbin/lsof", "-n", "-w", "-a", "-u", str(os.getuid()), "-F", "pn"],
                           capture_output=True, timeout=60, check=False, env=TOOL_ENV)  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0 or not r.stdout.strip():
        return None
    prefixes = tuple(str(Path(d).resolve()).encode() for d in dirs)
    found, pid = {}, None
    for ln in r.stdout.splitlines():
        if ln[:1] == b"p" and ln[1:].isdigit():
            pid = int(ln[1:])
        elif ln[:1] == b"n" and pid is not None:
            name = ln[1:]
            hit = [d for d in prefixes if name == d or name.startswith(d + b"/")]
            if hit:
                found.setdefault(pid, set()).update(hit)
        elif ln[:1] != b"f" or pid is None:
            return None
    return found


def leftovers(marker, dirs):
    """Kill every process holding the run's marker file (every child of a run inherits it, through setsid and
    sandbox-exec; a child killed before it was recorded is still stopped and holds it). Never this process. A
    process found only by its cwd or a file under dirs (the item's work clone) may be a person's shell or editor:
    it is never killed, only named. Returns (what was killed, problem): problem is '' only when no such process is
    left; otherwise why the work folder cannot be used (ps or lsof unreadable, a process found by cwd, with its pid
    and command, or one that will not die): the caller holds the item stuck (site-drop refuses)."""
    killed, mark = [], str(Path(marker).resolve()).encode()
    for _ in range(5):
        rows, held = _ps_table(), _lsof_under([marker, *dirs])
        if rows is None or held is None:
            return killed, "could not read the process table (ps or lsof): check that /bin/ps and lsof run, then run the same command again"
        held.pop(os.getpid(), None)
        pids = {pid for pid, names in held.items() if mark in names}
        cwd_only = [f"{pid} {rows[pid][2][:80] if pid in rows else '?'}" for pid in sorted(set(held) - pids)]
        if not pids:
            why = (
                "processes not started by this item's runs use its work folder (not killed): "
                + "; ".join(cwd_only[:5])
                + ". Close them (or kill those pids yourself), then run the same command again"
            )
            return killed, why if cwd_only else ""
        for pid in sorted(pids):
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGKILL)
                killed.append(f"{pid} {rows[pid][2][:80] if pid in rows else '?'}")
        time.sleep(0.2)
    return killed, "processes left by an earlier run would not die: stop them by pid (ps -ef), then run the same command again"


MARK = None  # the run's marker file (site-run: locks/<item>.mark); INHERIT keeps it open in every child
INHERIT = ()  # fds every child keeps (site-run: the run's marker file, so leftovers() can find what a run started)
STOPPED = ["/bin/sh", "-c", 'kill -STOP $$; exec "$@"', "sh"]  # a fixed factory script, never builder code


def spawn(cmd, on_start=None, **popen):
    """Popen cmd in a new session keeping INHERIT. With on_start: the child starts stopped, on_start(pid) records
    it (the item's journal), then it continues, so no child runs unrecorded (killed in between: it stays stopped
    and holds the marker, so the next run's leftovers() kills it)."""
    if on_start is None:
        return subprocess.Popen(cmd, start_new_session=True, pass_fds=INHERIT, **popen)
    p = subprocess.Popen([*STOPPED, *cmd], start_new_session=True, pass_fds=INHERIT, **popen)
    try:
        _, status = os.waitpid(p.pid, os.WUNTRACED)
        if not os.WIFSTOPPED(status):
            p.returncode = os.waitstatus_to_exitcode(status)
            return p
        on_start(p.pid)
        os.killpg(p.pid, signal.SIGCONT)
    except BaseException:
        with contextlib.suppress(OSError):
            os.killpg(p.pid, signal.SIGKILL)
        p.wait()
        raise
    return p


def _command_of(pid):
    try:
        r = subprocess.run(
            ["/bin/ps", "-o", "command=", "-p", str(pid)],
            capture_output=True,
            timeout=10,
            check=False,
            env=TOOL_ENV,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "?"
    return r.stdout.decode("utf-8", "replace").strip()[:80] or "?"


def sweep(seen, dirs, since=0.0, left=None):
    """Kill what a command left running: a process the watch saw below it that is still the same
    process, or one holding the run's marker file MARK (marker only: never by cwd). A process with files under
    dirs and no marker that STARTED after the command did (since, epoch seconds; ps has whole seconds) is not
    killed but returned as unmarked (the caller holds the item); one that was already running (a person's shell
    or editor) is not ours: left alone and listed in left. Returns (what was killed, as text; whether the process
    table could be read; unmarked, as text). If it could not be read, only what the watch saw is killed (by pid)
    and the caller must hold the item."""
    killed, floor, readable, unmarked = [], int(since), True, []
    mark = str(Path(MARK).resolve()).encode() if MARK else None
    for n in range(3):
        rows = _ps_table()
        if rows is None:
            readable, rows = False, {}
        mine = {p for p, started in seen.items() if p in rows and rows[p][1] == started}
        pids = set(mine)
        under = _lsof_under([*dirs, *([MARK] if MARK else [])])
        if under is None:
            readable, under = False, {}
        unmarked = []
        for pid in set(under) - {os.getpid()} - mine:
            t = _started(rows[pid][1]) if pid in rows else None
            if mark is not None and mark in under[pid]:
                pids.add(pid)
            elif t is not None and t >= floor:
                unmarked.append(f"{pid} {rows[pid][2][:80]}")
            elif left is not None and pid in rows and not any(x.startswith(f"{pid} ") for x in left):
                left.append(f"{pid} {rows[pid][2][:80]} (not ours, left alone)")
        pids -= {os.getpid()}
        unsure = set(under) - set(rows) - {os.getpid()}  # started between ps and lsof: look again
        if not pids and (unsure or (n == 0 and seen)):  # it forked: a setsid grandchild may start a moment later
            time.sleep(0.2)
            continue
        if not pids:
            break
        for pid in sorted(pids):
            try:
                cmd = rows[pid][2][:80] if pid in rows else _command_of(pid)
                os.kill(pid, signal.SIGKILL)
                killed.append(f"{pid} {cmd}")
            except OSError:
                pass
        time.sleep(0.2)
    return killed, readable, unmarked


def run(cmd, *, write, read, hidden, cwd, env, timeout=300, work=None, swept=None, left=None, on_start=None, network=False):
    """Run cmd (a list) in the sandbox with exactly env. Returns (exit code or None if it timed out,
    the last 64 KB of stdout+stderr as bytes). Everything it started is killed when it ends: its process
    group, then anything left over (see sweep), which is appended to the list swept if one is given;
    processes it did not start that hold files under the run's folders are left alone and listed in left.
    on_start(pid) is called once it runs (site-run records the group in the item's journal).
    RuntimeError if the sandbox cannot start (never runs bare)."""
    own = work is None
    work = Path(tempfile.mkdtemp(prefix="sbx-")) if own else Path(work)
    try:
        prof = work / "profile.sb"
        prof.write_text(profile(write, read, hidden, network), encoding="utf-8")
        try:
            probe = subprocess.run([SANDBOX_EXEC, "-f", str(prof), "/usr/bin/true"],
                                   capture_output=True, timeout=30, check=False)  # fmt: skip
        except (OSError, subprocess.TimeoutExpired) as e:
            raise RuntimeError(f"cannot sandbox ({e}); not run unsandboxed") from e
        if probe.returncode != 0:
            raise RuntimeError("cannot sandbox: " + probe.stderr.decode("utf-8", "replace").strip()[:200] + "; not run unsandboxed")
        with (work / f"out-{os.urandom(4).hex()}.log").open("w+b") as out:  # a named file: a survivor holding it is found
            began, unreadable = time.time(), False
            try:
                p = spawn(
                    [SANDBOX_EXEC, "-f", str(prof), "/usr/bin/env", "-i", *(f"{k}={v}" for k, v in env.items()), *cmd],
                    on_start, cwd=cwd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                )  # fmt: skip
            except OSError as e:
                raise RuntimeError(f"cannot start the sandbox: {e}") from e
            watch = Watch(p.pid)
            watch.start()
            try:
                code = p.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                code = None
            finally:  # nothing the command started may outlive it
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                p.wait()
                watch.stop.set()
                found, readable, unmarked = sweep(watch.seen, [*write, cwd, work], began, left)
                if found and swept is not None:
                    swept.extend(found)
                if unmarked and swept is not None:
                    swept.extend(f"{x} (not marked: NOT killed)" for x in unmarked)
                if not readable:
                    if swept is not None:
                        swept.append("could not read process table")
                    unreadable = True
            if unreadable:
                raise RuntimeError("could not read process table (ps): leftover processes cannot be checked")
            if unmarked:
                raise RuntimeError(
                    "processes started during the command use its folders without the run's marker (not killed): "
                    + "; ".join(unmarked[:5])
                    + ". Stop them by pid, then run the same command again"
                )
            size = out.seek(0, os.SEEK_END)
            out.seek(max(0, size - 65536))
            return code, out.read()
    finally:
        if own:
            shutil.rmtree(work, ignore_errors=True)


BUNDLE_MAX = 200 * 1024 * 1024
BUNDLE_HEADS = (b"# v2 git bundle\n", b"# v3 git bundle\n")


def safe_copy(src, dest):
    """Copy src (must be a regular file, not a link, at most BUNDLE_MAX bytes, a git bundle by its first
    line) to dest. RuntimeError (held stuck) otherwise."""
    try:
        fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as e:
        raise RuntimeError(f"the work clone produced no usable bundle: {e.strerror}") from e
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise RuntimeError("the bundle is not a plain file")
        if st.st_size > BUNDLE_MAX:
            raise RuntimeError(f"the bundle is larger than {BUNDLE_MAX // (1024 * 1024)} MB")
        head, done = os.read(fd, 16), 0
        if head not in BUNDLE_HEADS:
            raise RuntimeError("the bundle does not start with a git bundle header")
        with open(dest, "xb") as fh:
            fh.write(head)
            done = len(head)
            while chunk := os.read(fd, 1 << 20):
                done += len(chunk)
                if done > BUNDLE_MAX:
                    raise RuntimeError(f"the bundle is larger than {BUNDLE_MAX // (1024 * 1024)} MB")
                fh.write(chunk)
    finally:
        os.close(fd)
    return dest
