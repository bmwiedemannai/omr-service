"""Run one pipeline stage: an engine over a list of items.

A stage is written once, as an engine name, argument templates and the files each
item creates (templates use {} {dir} {name} {stem} {ext} {path_stem} of the item, as
music-farm does). It then runs either
  * on the farm: one `music-farm map --report` subprocess, which brings its own
    retries, server health handling, version checks, skip and resume; or
  * on this host: the engine's `local` command, a few at a time.
Either way an item whose `creates` files exist is skipped, a failed item leaves none
of them behind, and setting the cancel event stops the stage.
"""
import json
import os
import shlex
import signal
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor


class Stage:
    def __init__(self, name, engine, args, items, creates=()):
        self.name, self.engine, self.args = name, engine, list(args)
        self.items, self.creates = list(items), list(creates)


def expand(tpl, item):
    d, name = os.path.split(item)
    stem, ext = os.path.splitext(name)
    return (tpl.replace("{dir}", d or ".").replace("{name}", name).replace("{stem}", stem)
            .replace("{ext}", ext).replace("{path_stem}", os.path.splitext(item)[0])
            .replace("{}", item))


def task_env(cfg):
    env = dict(os.environ)
    env.update({"SOURCE_DATE_EPOCH": cfg.epoch, "LANG": "C.UTF-8", "TZ": "UTC"})
    env.pop("LC_ALL", None)
    for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
                "NUMEXPR_NUM_THREADS", "OMP_THREAD_LIMIT"):
        env[var] = cfg.threads
    return env


def _satisfied(jobdir, stage, item):
    return bool(stage.creates) and all(
        os.path.exists(os.path.join(jobdir, expand(c, item))) for c in stage.creates)


def _stop(proc, interrupt=False):
    """End a task and everything it started. interrupt: send SIGINT first and give
    it time (music-farm map then cancels its jobs on the farm servers)."""
    signals = [(signal.SIGTERM, 3), (signal.SIGKILL, 5)]
    if interrupt:
        signals.insert(0, (signal.SIGINT, 20))
    for sig, grace in signals:
        if proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            pass


def _wait(proc, cancel, timeout):
    """Returns '' when the process ended by itself, else why it was stopped."""
    t0 = time.monotonic()
    while proc.poll() is None:
        if cancel.is_set():
            _stop(proc)
            return "cancelled"
        if time.monotonic() - t0 > timeout:
            _stop(proc)
            return "timeout"
        time.sleep(0.2)
    return ""


def _run_local(cfg, jobdir, stage, cancel, progress):
    engine = cfg.engine(stage.engine)
    errors = {}
    lock = threading.Lock()
    done = [0]

    def one(item):
        if cancel.is_set():
            return
        if not _satisfied(jobdir, stage, item):
            log = os.path.join(jobdir, "log", f"{stage.name}-{os.path.basename(item)}.log")
            cmd = engine.local + [expand(a, item) for a in stage.args]
            with open(log, "wb") as out:
                try:
                    proc = subprocess.Popen(cmd, cwd=jobdir, stdout=out, stderr=subprocess.STDOUT,
                                            stdin=subprocess.DEVNULL, env=task_env(cfg),
                                            start_new_session=True)
                except OSError as e:
                    err = f"cannot start {cmd[0]}: {e.strerror}"
                else:
                    err = _wait(proc, cancel, engine.timeout) or (
                        f"exit status {proc.returncode}" if proc.returncode else "")
            missing = [c for c in (expand(c, item) for c in stage.creates)
                       if not os.path.exists(os.path.join(jobdir, c))]
            if not err and missing:
                err = f"did not write {missing[0]}"
            if err:
                for c in stage.creates:      # no half-written output may satisfy a rerun
                    try:
                        os.remove(os.path.join(jobdir, expand(c, item)))
                    except OSError:
                        pass
                with lock:
                    errors[item] = err
        with lock:
            done[0] += 1
            progress(done[0], len(stage.items))

    with ThreadPoolExecutor(max_workers=max(1, cfg.local_slots)) as pool:
        list(pool.map(one, stage.items))
    return errors


def _run_farm(cfg, jobdir, stage, cancel, progress):
    todo = [i for i in stage.items if not _satisfied(jobdir, stage, i)]
    if not todo:
        progress(len(stage.items), len(stage.items))
        return {}
    items = os.path.join(jobdir, "farm", f"{stage.name}.items")
    report = os.path.join("farm", f"{stage.name}.jsonl")
    with open(items, "w", encoding="utf-8") as f:
        f.write("".join(i + "\n" for i in todo))
    start = 0
    if os.path.exists(os.path.join(jobdir, report)):
        start = os.path.getsize(os.path.join(jobdir, report))
    task = [f"creates={c}" for c in stage.creates] + [f"log=log/{stage.name}-{{name}}.log"]
    task += [cfg.engine(stage.engine).farm_name] + stage.args
    cmd = cfg.music_farm + ["map", "--quiet", "--items", items, "--report", report,
                            "-t", shlex.join(task)]
    with open(os.path.join(jobdir, "log", f"{stage.name}.farm.log"), "ab") as out:
        try:
            proc = subprocess.Popen(cmd, cwd=jobdir, stdout=out, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, env=task_env(cfg),
                                    start_new_session=True)
        except OSError as e:
            return {i: f"cannot start music-farm: {e.strerror}" for i in todo}
        skipped = len(stage.items) - len(todo)
        timeout = cfg.engine(stage.engine).timeout * (2 + len(todo))
        t0 = time.monotonic()
        why = ""
        while proc.poll() is None:
            progress(skipped + len(_report(jobdir, report, start)), len(stage.items))
            if cancel.is_set() or time.monotonic() - t0 > timeout:
                why = "cancelled" if cancel.is_set() else "timeout"
                _stop(proc, interrupt=True)
                break
            time.sleep(1)
    errors = {}
    seen = {}
    for line in _report(jobdir, report, start):
        seen[line.get("item")] = line           # the last line of an item is its outcome
    for item in todo:
        line = seen.get(item)
        if _satisfied(jobdir, stage, item):
            continue
        if not stage.creates and not why and line and line.get("state") == "done" \
                and not line.get("rc") and not line.get("error"):
            continue                            # nothing to look for: the farm's word counts
        if why:
            errors[item] = why
        elif line is None:
            errors[item] = f"music-farm ended (status {proc.returncode}) without running it"
        else:
            errors[item] = line.get("error") or f"exit status {line.get('rc')}"
    progress(len(stage.items), len(stage.items))
    return errors


def _report(jobdir, report, start=0):
    path = os.path.join(jobdir, report)
    out = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            f.seek(start)
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass                        # a line still being written
    return out


def run_stage(cfg, jobdir, stage, cancel, progress=lambda done, total: None):
    """Run the stage; returns {item: error text} for the items that failed."""
    for d in ("log", "farm"):
        os.makedirs(os.path.join(jobdir, d), exist_ok=True)
    if not stage.items:
        return {}
    if cfg.engine(stage.engine).run == "farm":
        return _run_farm(cfg, jobdir, stage, cancel, progress)
    return _run_local(cfg, jobdir, stage, cancel, progress)


def engine_version(cfg, name, jobdir=None, stage=None):
    """A string that names the engine version that ran: for farm engines the hash or
    version the farm reported, for local ones the output of the `version` command."""
    engine = cfg.engine(name)
    if engine.run == "farm" and jobdir and stage:
        for line in _report(jobdir, os.path.join("farm", f"{stage}.jsonl")):
            v = line.get("engine_hash") or line.get("engine_version")
            if v:
                return str(v)
        return "unknown"
    if not engine.version:
        return "unknown"
    try:
        r = subprocess.run(engine.version, capture_output=True, text=True, timeout=30,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    lines = (r.stdout or r.stderr).strip().splitlines()
    return lines[0].strip() if r.returncode == 0 and lines else "unknown"
