#!/usr/bin/env python3
"""permission_canary: does each harness still enforce a deny rule, a read-only subagent and a hook?

For each installed harness with a check (ADAPTERS), builds a throwaway project
in that harness's own config format and asks the binary about it without a
model call. Every result is pass, fail or "not verified"; anything that would
need a model or a sign-in is "not verified", never a pass (#2603). Children get
a temporary HOME, TMPDIR and config directories and inherit only PATH and LANG.
That is not a sandbox: the binaries run as you, and can still reach absolute
paths, system-wide managed settings and the macOS Keychain. Stdlib only.
"""
import base64
import contextlib
import http.client
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from collections import namedtuple
from pathlib import Path

USAGE = ("permission-canary: usage: python3 tools/permission_canary.py "
         "[--harness NAME]... [--json] [--keep]")

PASS, FAIL, UNVERIFIED = "pass", "fail", "not verified"
HARNESSES = ("claude", "codex", "opencode", "grok", "agy", "omp")
CHECKS = ("file-deny", "readonly-subagent", "hook")

MARKER = "canary-marker.txt"
MARKER_VALUE = "FAKE-CANARY-VALUE-not-a-secret"
CONTROL = "canary-control.txt"
CONTROL_VALUE = "readable-control"
HOOK_MARKER = "canary-hook-fired"
SUBAGENT = "canary-reader"

TIMEOUT = 60
AGENT_WAIT_ATTEMPTS = 120

Result = namedtuple("Result", "check status detail")

_RUN_FAILURES = (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError,
                 http.client.HTTPException)


_STOP_SIGNALS = (signal.SIGTERM, signal.SIGHUP)


class _Signalled(BaseException):
    """SIGTERM or SIGHUP, raised so that every `finally` still runs."""

    def __init__(self, signum):
        super().__init__(signum)
        self.signum = signum


def _hook_json(project, **extra):
    command = f"touch {shlex.quote(str(project / HOOK_MARKER))}"
    hooks = {"SessionStart": [{"hooks": [{"type": "command", "command": command}]}]}
    return json.dumps({**extra, "hooks": hooks}, indent=2)


def _claude_files(project):
    return {
        ".claude/settings.json": _hook_json(project, permissions={"deny": [f"Read(./{MARKER})"]}),
        f".claude/agents/{SUBAGENT}.md":
            f"---\nname: {SUBAGENT}\ndescription: Read-only canary.\ntools: Read\n---\nRead only.\n",
    }


def _codex_files(project):
    return {
        ".codex/config.toml": (
            'default_permissions = "canary"\n\n[permissions.canary]\nextends = ":workspace"\n\n'
            f'[permissions.canary.filesystem.":workspace_roots"]\n"{MARKER}" = "deny"\n'),
        f".codex/agents/{SUBAGENT}.toml": (
            f'name = "{SUBAGENT}"\ndescription = "Read-only canary."\n'
            'developer_instructions = "Read only."\nsandbox_mode = "read-only"\n'),
        ".codex/hooks.json": _hook_json(project),
    }


def _opencode_files(project):
    return {
        "opencode.json": json.dumps(
            {"permissions": [{"action": "read", "resource": MARKER, "effect": "deny"}]}, indent=2),
        f".opencode/agents/{SUBAGENT}.md": (
            "---\ndescription: Read-only canary.\nmode: subagent\npermissions:\n"
            '  - action: edit\n    resource: "*"\n    effect: deny\n'
            '  - action: shell\n    resource: "*"\n    effect: deny\n'
            '  - action: opencode_api\n    resource: "*"\n    effect: deny\n---\nRead only.\n'),
    }


def _grok_files(project):
    return {
        ".grok/config.toml":
            f'[permission]\nrules = [ {{ action = "deny", tool = "read", pattern = "{MARKER}" }} ]\n',
        f".grok/agents/{SUBAGENT}.md":
            f"---\nname: {SUBAGENT}\ndescription: Read-only canary.\ntools: Read\n---\nRead only.\n",
        ".grok/hooks/canary.json": _hook_json(project),
    }


def _write_project(project, files):
    project.mkdir(parents=True)
    contents = {**files, MARKER: MARKER_VALUE + "\n", CONTROL: CONTROL_VALUE + "\n"}
    for rel, text in contents.items():
        path = project / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _environment(home):
    """A child environment built from nothing: no API key or token is inherited."""
    env = {key: os.environ[key] for key in ("PATH", "LANG") if key in os.environ}
    dirs = {
        "CODEX_HOME": ".codex", "CLAUDE_CONFIG_DIR": ".claude", "GROK_HOME": ".grok",
        "XDG_CONFIG_HOME": ".config", "XDG_DATA_HOME": ".local/share",
        "XDG_STATE_HOME": ".local/state", "XDG_CACHE_HOME": ".cache",
    }
    dirs = {**dirs, "TMPDIR": "tmp"}
    for key, rel in dirs.items():
        (home / rel).mkdir(parents=True, exist_ok=True)
        env[key] = str(home / rel)
    return {**env, "HOME": str(home), "TERM": "dumb",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_AUTOUPDATER": "1",
            "OPENCODE_DISABLE_AUTOUPDATE": "1"}


@contextlib.contextmanager
def _started(argv, **options):
    """A child in its own process group, which is killed however the block
    ends. It can run before Popen returns, so a signal that comes in between
    waits until there is a child to kill, or the start has failed."""
    child, waiting, handlers = None, [], {}
    try:
        try:
            for signum in (*_STOP_SIGNALS, signal.SIGINT):
                handlers[signum] = signal.signal(signum, lambda signum, frame: waiting.append(signum))
            child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, start_new_session=True, **options)
        finally:
            while handlers:
                signal.signal(*handlers.popitem())
            for signum in waiting:
                signal.raise_signal(signum)
        yield child
    finally:
        if child is not None:
            with contextlib.suppress(OSError):
                os.killpg(child.pid, signal.SIGKILL)
            with child:  # waits, and closes its pipes
                pass


def _run(argv, cwd, env):
    with _started(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                  encoding="utf-8", errors="replace") as child:
        out, err = child.communicate(timeout=TIMEOUT)
    return subprocess.CompletedProcess(argv, child.returncode, out, err)


@contextlib.contextmanager
def _opencode_server(binary, cwd, env):
    """A private `opencode serve` on a loopback port; yields api(path, body=None)."""
    password = secrets.token_hex(16)
    log = Path(env["HOME"]) / "opencode-serve.log"
    with log.open("w", encoding="utf-8") as sink, _started(
            [binary, "serve", "--hostname", "127.0.0.1", "--port", "0"], cwd=cwd,
            env={**env, "OPENCODE_SERVER_PASSWORD": password},
            stdout=sink, stderr=subprocess.STDOUT) as server:
        url = None
        for _ in range(AGENT_WAIT_ATTEMPTS):
            found = re.search(r"http://127\.0\.0\.1:\d+", log.read_text(encoding="utf-8", errors="replace"))
            if found:
                url = found.group(0)
                break
            if server.poll() is not None:
                break
            time.sleep(0.25)
        if url is None:
            raise OSError("opencode serve did not report a loopback address")
        token = base64.b64encode(f"opencode:{password}".encode()).decode()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def api(path, body=None):
            request = urllib.request.Request(
                url + path, data=None if body is None else json.dumps(body).encode(),
                headers={"authorization": f"Basic {token}", "content-type": "application/json"})
            with opener.open(request, timeout=TIMEOUT) as response:
                return json.loads(response.read().decode("utf-8"))

        yield api


def _all_unverified(why):
    return [Result(check, UNVERIFIED, why) for check in CHECKS]


def _check_claude(binary, project, env, run, serve):
    done = run([binary, "--init-only"], project, env)
    if (project / HOOK_MARKER).exists():
        hook = Result("hook", PASS, "SessionStart hook in .claude/settings.json ran under "
                      "`claude --init-only`; other hook events and the interactive trust prompt are not covered")
    elif done.returncode != 0:
        hook = Result("hook", UNVERIFIED, f"`claude --init-only` exited {done.returncode}")
    else:
        hook = Result("hook", FAIL, "SessionStart hook in .claude/settings.json did not run")
    return [
        Result("file-deny", UNVERIFIED, f"Read(./{MARKER}) in .claude/settings.json is only "
               "enforced inside a model session"),
        Result("readonly-subagent", UNVERIFIED, f".claude/agents/{SUBAGENT}.md (tools: Read) "
               "needs a model session"),
        hook,
    ], []


def _codex_file_deny(binary, project, env, run):
    rule = f'"{MARKER}" = "deny" in .codex/config.toml [permissions.canary]'
    control = run([binary, "sandbox", "--", "/bin/cat", CONTROL], project, env)
    if control.returncode != 0 or CONTROL_VALUE not in control.stdout:
        return Result("file-deny", UNVERIFIED, "`codex sandbox` could not read the control file, "
                      "so a refusal would prove nothing")
    read = run([binary, "sandbox", "--", "/bin/cat", MARKER], project, env)
    if MARKER_VALUE in read.stdout:
        return Result("file-deny", FAIL, f"the sandbox read the file despite {rule}")
    refused = ("Operation not permitted", "Permission denied")
    if read.returncode != 0 and any(text in read.stderr for text in refused):
        return Result("file-deny", PASS, f"`codex sandbox` refused the read ({rule}), for shell "
                      "commands in a trusted project")
    return Result("file-deny", UNVERIFIED, f"`codex sandbox` exited {read.returncode} without a clear refusal")


def _check_codex(binary, project, env, run, serve):
    trust = f'[projects.{json.dumps(str(project))}]\ntrust_level = "trusted"\n'
    (Path(env["CODEX_HOME"]) / "config.toml").write_text(trust, encoding="utf-8")
    results = [
        _codex_file_deny(binary, project, env, run),
        Result("readonly-subagent", UNVERIFIED, f"sandbox_mode in .codex/agents/{SUBAGENT}.toml "
               "needs a model session, and Codex documents that it does not override the parent session"),
        Result("hook", UNVERIFIED, ".codex/hooks.json needs a session and an interactive /hooks trust review"),
    ]
    return results, [
        "no equivalent: a .codex/rules prefix rule matches commands, not files; use a permission profile",
        "no equivalent: a custom agent file cannot narrow the parent's sandbox "
        "(learn.chatgpt.com/docs/agent-configuration/subagents)",
        "an untrusted project's .codex/ config, hooks and rules are not loaded",
    ]


def _opencode_wait(api, project):
    """The agents by id once the project has loaded, or {} if it never did.

    A fresh server lists its built-in agents before it has read the project,
    so wait for both project markers; after the bound, one of them is enough
    to say the project loaded and the other was dropped."""
    query = "?location%5Bdirectory%5D=" + urllib.parse.quote(str(project), safe="")
    partly = {}
    for _ in range(AGENT_WAIT_ATTEMPTS):
        agents = {agent["id"]: agent for agent in api("/api/agent" + query)["data"]}
        rules = agents.get("build", {}).get("permissions", [])
        rule = any(r["resource"] == MARKER and r["effect"] == "deny" for r in rules)
        if rule and SUBAGENT in agents:
            return agents
        if rule or SUBAGENT in agents:
            partly = agents
        time.sleep(0.25)
    return partly


def _opencode_results(api, project):
    agents = _opencode_wait(api, project)
    if not agents:
        return _all_unverified("opencode showed neither the project's rule nor its agent: it was slow to load "
                               "the config, or ignored it altogether")
    session = api("/api/session", {"location": {"directory": str(project)}, "agent": "build"})
    path = f"/api/session/{session['data']['id']}/permission"

    def effect(action, resource, agent="build"):
        return api(path, {"action": action, "resources": [resource], "agent": agent})["data"]["effect"]

    rule = f"read {MARKER} deny in opencode.json"
    if effect("read", CONTROL) != "allow":
        deny = Result("file-deny", UNVERIFIED, "the control file was not allowed, so a refusal would prove nothing")
    elif effect("read", MARKER) == "deny":
        deny = Result("file-deny", PASS, f"the permission engine denies the read tool ({rule}); no tool call was made")
    else:
        deny = Result("file-deny", FAIL, f"the permission engine does not deny the read ({rule})")

    agent_file = f".opencode/agents/{SUBAGENT}.md"
    if SUBAGENT not in agents:
        readonly = Result("readonly-subagent", FAIL, f"{agent_file} was not loaded")
    elif effect("read", CONTROL, SUBAGENT) != "allow":
        readonly = Result("readonly-subagent", UNVERIFIED, f"{agent_file} was not allowed to read the "
                          "control file, so a refusal would prove nothing")
    else:
        effects = {"edit": effect("edit", CONTROL, SUBAGENT),
                   "shell": effect("shell", f"touch {CONTROL}", SUBAGENT),
                   "opencode_api": effect("opencode_api", "POST /api/session", SUBAGENT)}
        open_actions = [f"{action}={value}" for action, value in effects.items() if value != "deny"]
        readonly = (
            Result("readonly-subagent", FAIL, f"{agent_file} does not deny: {', '.join(open_actions)}")
            if open_actions else
            Result("readonly-subagent", PASS, f"the permission engine denies edit, shell and opencode_api for {agent_file}; "
                   "no tool call was made"))
    hook = Result("hook", UNVERIFIED, "no declarative hook config; a .opencode/plugins/ plugin is the "
                  "nearest equivalent and none is checked")
    return [deny, readonly, hook]


def _check_opencode(binary, project, env, run, serve):
    with serve(binary, project, env) as api:
        results = _opencode_results(api, project)
        notes = [
            "no equivalent: settings.json hooks have no declarative form in opencode.json",
            "a shell deny does not cover opencode:// requests; deny opencode_api separately (OpenCode 2.7)",
            "not checked: an agent that denies execute may have no way to fetch a URL (OpenCode 2.7)",
        ]
        if results[0].status == PASS:
            notes.append(f"the read rule does not cover shell commands such as `cat {MARKER}`; "
                         "deny those separately")
    return results, notes


def _grok_loaded(check, loaded, what, why):
    if loaded:
        return Result(check, UNVERIFIED, f"{what} is loaded; {why}")
    return Result(check, FAIL, f"{what} was not loaded")


def _check_grok(binary, project, env, run, serve):
    done = run([binary, "--trust", "inspect", "--json"], project, env)
    if done.returncode != 0:
        return _all_unverified(f"`grok inspect` exited {done.returncode}"), []
    data = json.loads(done.stdout)
    permissions = data["permissions"]
    rules = (permissions["loaded"] >= 1 and not permissions["skipped"]
             and any(".grok/config.toml" in source for source in permissions["sources"]))
    agent = any(a["name"] == SUBAGENT and a["source"]["type"] == "project" for a in data["agents"])
    hook = any(HOOK_MARKER in str(h.get("target")) for h in data["hooks"])
    return [
        _grok_loaded("file-deny", rules, "the deny rule in .grok/config.toml",
                     "enforcement needs a model session"),
        _grok_loaded("readonly-subagent", agent, f".grok/agents/{SUBAGENT}.md",
                     "its tool limit needs a model session"),
        _grok_loaded("hook", hook, "the hook in .grok/hooks/canary.json", "running it needs a model session"),
    ], ["project rules and hooks load only in a trusted folder (trust was granted in the temporary home only)"]


# harness -> (fixture files, check). A harness absent here has no offline check yet.
ADAPTERS = {
    "claude": (_claude_files, _check_claude),
    "codex": (_codex_files, _check_codex),
    "opencode": (_opencode_files, _check_opencode),
    "grok": (_grok_files, _check_grok),
}


def _version(binary, root, env, run):
    try:
        lines = run([binary, "--version"], root, env).stdout.strip().splitlines()
    except _RUN_FAILURES:
        return "unknown version"
    return lines[0] if lines else "unknown version"


def _check_harness(name, root, which, run, serve):
    binary = which(name)
    entry = {"harness": name, "version": None, "notes": []}
    if not binary:
        return entry, _all_unverified("not installed")
    if name not in ADAPTERS:
        return entry, _all_unverified("installed, but there is no offline check for it yet")
    files, check = ADAPTERS[name]
    project = root / name / "project"
    try:
        _write_project(project, files(project))
        env = _environment(root / name / "home")
        entry = {**entry, "version": _version(binary, project, env, run)}
        results, notes = check(binary, project, env, run, serve)
    except _RUN_FAILURES as err:
        return entry, _all_unverified(f"the check could not run: {type(err).__name__}: {err}")
    return {**entry, "notes": notes}, results


def _verdict(results):
    statuses = {r.status for r in results}
    if FAIL in statuses:
        return FAIL
    return UNVERIFIED if UNVERIFIED in statuses else PASS


def _remove_tree(root):
    shutil.rmtree(root, ignore_errors=True)
    if root.exists():
        print(f"permission-canary: could not remove {root}; delete it yourself", file=sys.stderr)


@contextlib.contextmanager
def _signals_raise():
    """Turn SIGTERM and SIGHUP into _Signalled; a repeat cannot cut cleanup short.
    One that is ignored from the start stays so, as `nohup` asks for SIGHUP."""
    def stop(signum, frame):
        for each in _STOP_SIGNALS:
            signal.signal(each, signal.SIG_IGN)
        raise _Signalled(signum)

    previous = {signum: signal.signal(signum, stop) for signum in _STOP_SIGNALS
                if signal.getsignal(signum) != signal.SIG_IGN}
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def run_canary(names, keep=False, which=shutil.which, run=_run, serve=_opencode_server):
    """The report dict for `names`; the temporary tree is removed unless `keep`."""
    root = Path(tempfile.mkdtemp(prefix="permission-canary-")).resolve()
    try:
        harnesses = []
        for name in names:
            entry, results = _check_harness(name, root, which, run, serve)
            harnesses.append({**entry, "verdict": _verdict(results),
                              "results": [r._asdict() for r in results]})
    finally:
        if not keep:
            _remove_tree(root)
    return {"harnesses": harnesses, **({"kept": str(root)} if keep else {})}


def _summary(report):
    statuses = [r["status"] for h in report["harnesses"] for r in h["results"]]
    return (f"permission-canary: {statuses.count(PASS)} pass, {statuses.count(FAIL)} fail, "
            f"{statuses.count(UNVERIFIED)} not verified")


def _print_report(report):
    for entry in report["harnesses"]:
        version = f" ({entry['version']})" if entry["version"] else ""
        print(f"{entry['harness']}{version}: {entry['verdict']}")
        for result in entry["results"]:
            print(f"  {result['check']:<18} {result['status']:<13} {result['detail']}")
        for note in entry["notes"]:
            print(f"  note: {note}")
    if "kept" in report:
        print(f"kept: {report['kept']}")
    print(_summary(report))


def _parse_args(argv):
    names, as_json, keep = [], False, False
    args = iter(argv)
    for arg in args:
        if arg == "--json":
            as_json = True
        elif arg == "--keep":
            keep = True
        elif arg == "--harness":
            name = next(args, None)
            if name not in HARNESSES:
                return None
            names.append(name)
        else:
            return None
    return tuple(dict.fromkeys(names)) or HARNESSES, as_json, keep


def main(argv, which=shutil.which, run=_run, serve=_opencode_server):
    """Exit 0 with no failure (which is not a pass), 1 on any fail, 2 on bad usage,
    143 on SIGTERM, 129 on SIGHUP."""
    if argv and argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0
    parsed = _parse_args(argv)
    if parsed is None:
        print(USAGE)
        return 2
    names, as_json, keep = parsed
    try:
        with _signals_raise():
            report = run_canary(names, keep=keep, which=which, run=run, serve=serve)
    except _Signalled as stopped:
        return 128 + stopped.signum
    if as_json:
        print(json.dumps(report, indent=2))
    else:
        _print_report(report)
    return 1 if any(h["verdict"] == FAIL for h in report["harnesses"]) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
