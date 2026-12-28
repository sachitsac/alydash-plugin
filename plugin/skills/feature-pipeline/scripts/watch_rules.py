"""What a look at a pull request's checks means. ALYDAS-1049.

Pure: no process, no network, no clock and no file. `pipeline.py watch-pr` is
the adapter that asks GitHub, hands what it said here as plain values, and does
what comes back. The rule, in the order it is asked:

1. merged, or closed, or our label taken off: the watch is over;
2. GitHub cannot merge it: the session brings main in;
   (nothing after this is read off a head the run already pushed past);
3. a job that failed twice on one head is real; one that failed once is run
   again, once its run is over (GitHub refuses it sooner). A cancelled job is
   run again too, and only a second cancel makes it real;
4. every required check green and mergeable: passed;
5. anything else is waited on.

A snapshot is what one look read:

  {"merged", "open", "draft", "head", "labels", "mergeable", "state", "strict",
   "required": [names], "known": whether the base's rules could be read,
   "quiet_s": seconds this head has been watched,
   "runs": [{"id", "workflow", "attempt", "over", "conclusion",
             "jobs": [{"id", "name", "conclusion"}]}]}

`runs` holds the newest run of each workflow on the head; None when GitHub
would not let them be read. `kept` is the ledger's `watch`.
"""
import re

LABEL = "alydash-watching"
FAILED = ("failure", "timed_out", "cancelled", "action_required", "startup_failure", "stale")
PASSED = ("success", "skipped", "neutral")
# GitHub's own word for a pull request it would merge now: nothing required is
# missing or red. `unstable` is that with a check nobody requires still red.
MERGES_NOW = ("clean", "unstable", "has_hooks")
# How long a head with no workflow run at all is given before it reads as
# having no checks: a run takes a few seconds to appear after a push.
NO_RUNS_S = 120

LINES_MAX = 20
LINE_MAX = 300
SPECS_MAX = 5


def job_key(run, job):
    """One job of one run. With the run's id, since a workflow that starts on
    a push and on a pull request has two runs with the same names."""
    return f"{run['workflow']}: {job['name']} ({run['id']})"


def failed_before(one, before):
    """Whether `one`, failing now, did so at another attempt too. A cancel
    counts only against a cancel: it says nothing of the job itself."""
    kept = before.get(one["key"]) or {}
    return any(at != one["at"] for at in kept.get("cancelled" if one["cancelled"] else "at") or [])


def failures(snap):
    """Every failed job of a run that is over and that matters: a run holding
    a required check, any run when none is required, and one that never
    started. Each with its key and the attempt it failed at."""
    found = []
    required = set(snap["required"])
    for run in snap["runs"] or []:
        if not run["over"]:
            continue
        names = {job["name"] for job in run["jobs"]}
        if required and not names & required and run["conclusion"] != "startup_failure":
            continue
        at = f"{run['id']}/{run['attempt']}"
        failed = [job for job in run["jobs"] if job["conclusion"] in FAILED]
        if not failed and run["conclusion"] in ("failure", "startup_failure", "timed_out"):
            failed = [{"id": None, "name": run["workflow"], "conclusion": run["conclusion"]}]
        for job in failed:
            # A check that only gathers others (alydash's `browser tests`) is
            # red because of them: they are named first.
            found.append({"key": job_key(run, job), "name": job["name"], "job": job["id"], "run": run["id"], "attempt": run["attempt"],
                          "at": at, "cancelled": job["conclusion"] == "cancelled", "gathers": job["name"] in required and len(failed) > 1})
    return sorted(found, key=lambda one: one["gathers"])


def conclusions(snap):
    """The newest conclusion of each job, by its key, and by its name."""
    by_key, by_name = {}, {}
    for run in snap["runs"] or []:
        for job in run["jobs"]:
            by_key[job_key(run, job)] = job["conclusion"]
            by_name.setdefault(job["name"], []).append(job["conclusion"])
    return by_key, by_name


def passed(snap):
    """Whether every required check passed on this head: True, False, or None
    while that cannot be told yet."""
    if snap["runs"] is None:
        # `unstable` with nothing required is a check that is red or still going.
        return True if snap["state"] in MERGES_NOW and (snap["state"] != "unstable" or snap["required"]) else None
    if not snap.get("known", True) and snap["state"] not in MERGES_NOW:
        # Something stands in the way, and what is required could not be read.
        return None
    _, by_name = conclusions(snap)
    going = any(not run["over"] for run in snap["runs"])
    if not snap["required"]:
        if not snap["runs"]:
            return True if snap["quiet_s"] >= NO_RUNS_S else None
        return None if going else not failures(snap)
    for name in snap["required"]:
        said = by_name.get(name)
        if said is None:
            # Not one of the workflows' own: another app's check, which
            # GitHub's word for the whole answers for.
            if going or snap["state"] not in MERGES_NOW:
                return None
        elif any(one is None for one in said):
            return None
        elif any(one not in PASSED for one in said):
            return False
    return True


def conflicts(snap):
    """Whether main has to be brought in before GitHub would merge it."""
    return snap["mergeable"] is False or snap["state"] == "dirty" or (snap["strict"] and snap["state"] == "behind")


def look(snap, kept):
    """What to do after one look: {"act": ..., "flakes": [...]} with act one of
    `wait`, `merged`, `closed`, `taken`, `conflict`, `real`, `rerun`, `unread`
    and `passed`. `real` and `rerun` carry `jobs`."""
    if snap["merged"]:
        return {"act": "merged", "flakes": []}
    if not snap["open"]:
        return {"act": "closed", "flakes": []}
    if kept.get("labelled") and LABEL not in snap["labels"]:
        return {"act": "taken", "flakes": []}
    if kept.get("left") and snap["head"] == kept["left"]:
        # The run pushed past this head, and GitHub does not show it yet.
        return {"act": "wait", "flakes": []}
    before = (kept.get("failed") or {}).get(snap["head"]) or {}
    by_key, _ = conclusions(snap)
    flakes = [key for key, one in before.items() if not one.get("told") and by_key.get(key) in PASSED]
    answer = lambda act, **more: dict({"act": act, "flakes": flakes}, **more)  # noqa: E731
    if conflicts(snap):
        return answer("conflict")
    failed = failures(snap)
    real = [one for one in failed if failed_before(one, before)]
    if real:
        return answer("real", jobs=real)
    asked = kept.get("reruns") or []
    fresh = [one for one in failed if one["at"] not in asked]
    if fresh:
        return answer("rerun", jobs=fresh)
    if passed(snap) and not snap.get("draft") and (snap["mergeable"] is True or snap["state"] in MERGES_NOW):
        return answer("passed")
    if snap["runs"] is None and passed(snap) is None:
        return answer("unread")
    return answer("wait")


def not_ready(snap):
    """Why Phase 9 may not close on this pull request, in plain words, or None."""
    if snap["merged"]:
        return None
    if not snap["open"]:
        return "it was closed without being merged"
    if conflicts(snap):
        return "GitHub cannot merge it: it conflicts with its base branch"
    failed = failures(snap)
    if failed:
        return "a check failed: " + ", ".join(dict.fromkeys(one["name"] for one in failed))
    if snap.get("draft"):
        return "it is a draft"
    done = passed(snap)
    if done is None and snap["runs"] is None:
        return "its checks could not be read, and GitHub does not say that they passed"
    if not done:
        return "its required checks have not all passed yet"
    if snap["mergeable"] is not True and snap["state"] not in MERGES_NOW:
        return "GitHub has not said yet whether it can be merged"
    return None


# ---------- a failed job's log ----------

STAMP = re.compile(r"^\ufeff?\d{4}-\d\d-\d\dT[\d:.]+Z ?")
ESCAPE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
SPEC = re.compile(r"(?<![\w/.-])((?:[\w@.-]+/)*[\w.-]+\.(?:spec|test|cases)\.[cm]?[jt]sx?|(?:[\w.-]+/)*test_\w+\.py)\b")
SAYS_FAILED = re.compile(r"\bFAIL(?:ED|URE)?\b|\b[A-Z]?\w*Error\b|^\s*[\u2718\u00d7\u2717]|^\s*\d+\) |##\[error\]|\berror TS\d+|^\s*\d+ failed\b|\bfailed\b")
NOT_A_FAILURE = re.compile(r"\b0 failed\b|\bfailed to (?:save|restore|get) cache\b", re.I)


def failing(log):
    """The lines of a job's log that say what failed, without GitHub's time
    stamps and colours, and the spec files they name: ([lines], [specs])."""
    lines, specs = [], []
    for raw in (log or "").splitlines():
        line = ESCAPE.sub("", STAMP.sub("", raw)).rstrip()
        if not SAYS_FAILED.search(line) and not (re.match(r"^\s*\d+\) ", line)):
            continue
        if NOT_A_FAILURE.search(line):
            continue
        for spec in SPEC.findall(line):
            if spec not in specs:
                specs.append(spec)
        line = line.strip()[:LINE_MAX]
        if line not in lines:
            lines.append(line)
    # The error GitHub adds last says only that a step ended: kept when alone.
    said = [line for line in lines if not line.startswith("##[error]Process completed")]
    return (said or lines)[:LINES_MAX], specs[:SPECS_MAX]


# ---------- what the watch never does ----------

def merges(args):
    """Whether a `gh` command line would merge something, now or once green,
    or write to a branch through the API, which merges by another name.
    The watch asks before every gh call, and refuses. `lib/pr-watch.mjs`
    keeps the same rule. Not read: a graphql query handed over in a file
    (`--input`, `-F query=@file`), whose words are not on the command line."""
    words = [str(arg) for arg in args]
    # `-R owner/repo` may stand between `pr` and `merge`; no other option may.
    bare, skip = [], False
    for word in words:
        if skip:
            skip = False
        elif word in ("-R", "--repo"):
            skip = True
        elif not re.match(r"-R.|--repo=", word):
            bare.append(word)
    if any(a == "pr" and b == "merge" for a, b in zip(bare, bare[1:])):
        return True
    if any(re.search(r"(?:^|/)(?:pulls/[^/?]+/merge|merges|merge-upstream)(?:$|\?)", word) for word in words):
        return True
    if any(re.search(r"(?:^|/)git/refs/heads/", word) for word in words) and writes(words):
        return True
    return any(re.search(r"\b(?:mergePullRequest|enablePullRequestAutoMerge|enqueuePullRequest|mergeBranch)\b", word) for word in words)


def writes(words):
    """Whether a `gh api` call is one that writes: its method, or fields, which gh sends as a POST."""
    for word, after in zip(words, words[1:] + [""]):
        named = after if word in ("-X", "--method") else (re.match(r"(?:-X=?|--method=)(.+)", word) or [None, None])[1]
        if named:
            return named.upper() != "GET"
    return any(re.match(r"(?:-[fF]|--(?:raw-)?field|--input)", word) for word in words)


HOOK_FILES = re.compile(r"^(?:\.github/(?:workflows|actions)/|(?:\.)?lefthook(?:-local)?\.(?:ya?ml|toml|json)$|\.lefthook(?:-local)?/|\.husky/|\.githooks/|\.pre-commit-config\.ya?ml$)")


def protected(path, hook_scripts=()):
    """Whether a fix may not change `path`: a workflow, the hooks' own
    config, a folder of hooks, or a script the hooks run."""
    return bool(HOOK_FILES.match(path)) or path in hook_scripts


def hook_scripts(config, files):
    """The repository's files a hook config runs: every tracked path its text names."""
    words = set(re.findall(r"[\w@./-]+", "\n".join(line for line in (config or "").splitlines() if not line.lstrip().startswith("#"))))
    named = {word[2:] if word.startswith("./") else word for word in words}
    return {path for path in files if path in named and re.search(r"(?:\.(?:sh|bash|zsh|py|[cm]?[jt]s)|(?:^|/)[^./]+)$", path) and not re.search(r"\.test\.", path)}
