// ALYDAS-263. The session's pulse: what lets the desk tell a session waiting
// at its prompt from one whose process is gone. Claude Code has no hook that
// fires while a session idles (its `idle_prompt` notification fires once, a
// minute in), so a hook starts one small detached process per session
// (`hook.mjs --watch`), which tells the desk the session is still there once
// a minute for as long as the Claude Code process lives, and exits when it is
// not. The desk reads a watched run that has gone silent as Gone
// (`GONE_MINUTES` in packages/modules/runs/src/run-presence.ts).
//
// This file is the rules, with the two questions it asks the system (is this
// pid alive, and what is it) kept small; `hook.mjs` is the loop.
//
// How the watcher finds out its session is gone, checked every WATCH_TICK_MS:
//
//   1. the watch file no longer names it (a SessionEnd removed the file, or a
//      later hook started another watcher);
//   2. the session's process is not there (`kill(pid, 0)`);
//   3. the session's state file is gone, or says stopped or turned away;
//
// and before each pulse: the pid still started when it did (a reused pid is
// another process), and the credential is still there. The desk answering
// that the run ended, or refusing the token, ends it too. It holds no token:
// each pulse reads credentials.json again, as the ended beat's sender does.

import { readFileSync } from 'node:fs';
import { uptime } from 'node:os';
import { AGENT, statusLine, toolSinceOf } from './session.mjs';

export const WATCH_TICK_MS = 5_000;
// One pulse a minute. tests/plugin/watch.test.ts pins this against core's
// GONE_MINUTES: a killed session reads Gone inside five minutes.
export const PULSE_MS = 60_000;
// A watch file with no watcher's pid in it yet is a hook still starting one,
// for this long.
export const STARTING_MS = 10_000;

// What may stand between Claude Code and a hook given as one line: `sh -c`, or
// whatever shell stands in for it. The plugin's own hooks have none.
const SHELLS = new Set(['sh', 'bash', 'zsh', 'dash', 'ash', 'ksh', 'fish', 'csh', 'tcsh']);
// How far up the hook looks for the session's process.
const ANCESTORS_MAX = 6;
// How long a watcher waits before its first pulse for a session it knows by
// its pid alone: longer than any hook lives (hooks.json gives it ten seconds),
// so a shell that only ran the hook is gone by then.
export const SETTLE_MS = 15_000;
// How far apart two readings of when the machine started may be and still be
// the same start: the clock is set now and then.
const SAME_BOOT_S = 120;

// Whether a process with this pid exists. EPERM is one that does, owned by
// somebody else.
export function isAlive(pid) {
  if (!Number.isInteger(pid) || pid <= 1) return false;
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    return error?.code === 'EPERM';
  }
}

// ALYDAS-1110. How one process is told from another that was later given its
// pid, with no program asked: `ps` is not on every machine. On Linux /proc says
// when a process started. Node has no way to ask that elsewhere, so there it is
// the pid and when the machine started, which a restart changes. That is weaker:
// within one start of the machine a pid can pass to another program, so what
// is known only that way (`unsure`) is never signalled on that alone
// (runner.mjs). While somebody looks every few seconds, as the watcher and
// the runner do, a pid does not go and come round again unseen.

// A process off Linux's /proc: its name, its parent and its start in the
// kernel's ticks. Null when it is not there, or there is no /proc. The name is
// in brackets and may hold any character, a bracket too.
export function parseStat(text) {
  const from = text.indexOf('(');
  const to = text.lastIndexOf(')');
  if (from < 0 || to < from) return null;
  const rest = text.slice(to + 1).trim().split(' ');
  const ppid = Number(rest[1]);
  return Number.isInteger(ppid) && /^\d+$/.test(rest[19] ?? '') ? { name: text.slice(from + 1, to), ppid, ticks: rest[19] } : null;
}
function procOf(pid) {
  try {
    return parseStat(readFileSync(`/proc/${pid}/stat`, 'utf8'));
  } catch {
    return null;
  }
}
const bootId = () => {
  try {
    return readFileSync('/proc/sys/kernel/random/boot_id', 'utf8').trim();
  } catch {
    return null;
  }
};
const bootedAt = () => Math.round(Date.now() / 1000 - uptime());

// What a process is filed by beside its pid, or null when it is not there.
export function startedOf(pid, platform = process.platform) {
  if (!isAlive(pid)) return null;
  const found = platform === 'linux' ? procOf(pid) : null;
  const boot = found === null ? null : bootId();
  return boot === null ? `boot:${bootedAt()}` : `proc:${boot}:${found.ticks}`;
}

// Whether what was filed with `started` was filed since the machine started. A
// `started` in any other words was filed by the plugin before this, in `ps`'s,
// a date. One that says nothing it can read is not known to be.
export function sinceStart(started) {
  const filed = String(started ?? '');
  if (filed.startsWith('proc:')) return filed.startsWith(`proc:${bootId()}:`);
  if (filed.startsWith('boot:')) return Math.abs(Number(filed.slice('boot:'.length)) - bootedAt()) <= SAME_BOOT_S;
  return Date.parse(filed) / 1000 >= bootedAt() - SAME_BOOT_S;
}

// Whether the process with this pid is the one filed with `started`: `same`,
// `other`, `gone`, or `unsure`, when it is there and nothing says it is not.
// `seen` is said by whoever has looked at it before in its own life: the
// machine has not started again since, so if its start seems to have moved it
// was the clock that did.
export function identityOf(pid, started, { platform = process.platform, alive = isAlive, seen = false } = {}) {
  if (!alive(pid)) return 'gone';
  const filed = String(started ?? '');
  if (filed.startsWith('proc:')) return startedOf(pid, platform) === filed ? 'same' : 'other';
  const says = filed.startsWith('boot:') || Number.isFinite(Date.parse(filed));
  return seen || !says || sinceStart(filed) ? 'unsure' : 'other';
}
export const isStillThere = (pid, started, how) => ['same', 'unsure'].includes(identityOf(pid, started, how));

// The process this session lives in, `{ pid, started }`, or null when it
// cannot be told, and then nothing is watched. Claude Code starts the plugin's
// hooks itself (hooks.json gives each as a program and its arguments), so it is
// the hook's parent. Where /proc can be read, a shell in between is walked past.
export function sessionProcess(from = process.ppid, { platform = process.platform, lookup = procOf } = {}) {
  let pid = from;
  if (platform === 'linux') {
    for (let step = 0; ; step += 1) {
      const found = step < ANCESTORS_MAX && Number.isInteger(pid) && pid > 1 ? lookup(pid) : null;
      if (found === null) return null;
      if (!SHELLS.has(found.name)) break;
      pid = found.ppid;
    }
  }
  const started = startedOf(pid, platform);
  return started === null ? null : { pid, started };
}

// Whether a hook should start a watcher, given the watch file as it stands.
// Not while one is running for a session process that is still there, and not
// while another hook is in the middle of starting one.
export function needsWatcher(current, now, alive = isAlive) {
  if (current === null || typeof current !== 'object') return true;
  if (!alive(current.pid)) return true;
  if (Number.isInteger(current.watcher)) return !alive(current.watcher);
  return !(typeof current.at === 'number' && now - current.at < STARTING_MS);
}

// One turn of the watcher's loop: 'exit', 'pulse' or 'wait'. `job` is the
// watch file as it now reads, `state` the session's state file.
export function watchStep({ job, nonce, state, now, lastPulseAt, alive = isAlive, still = isStillThere }) {
  if (job === null || typeof job !== 'object' || job.nonce !== nonce) return 'exit';
  if (!alive(job.pid)) return 'exit';
  if (state === null || typeof state !== 'object' || state.stopped || state.capped) return 'exit';
  // No beat has landed yet, so the desk has no run to stamp.
  if (state.lastBeatAt === null || state.lastBeatAt === undefined) return 'wait';
  // Known by its pid alone, it may be a shell that only ran the hook.
  if (lastPulseAt === null && !String(job.started ?? '').startsWith('proc:') && now - job.at < SETTLE_MS) return 'wait';
  if (lastPulseAt !== null && now - lastPulseAt < PULSE_MS) return 'wait';
  // A pid that started at another time is another process.
  return still(job.pid, job.started, { alive, seen: lastPulseAt !== null }) ? 'pulse' : 'exit';
}

// ALYDAS-1029, S8 (criterion 10). While a desk-started run is live its
// ledger is pushed at least every ten minutes, so a long build phase is never
// read from git as a dead run. Nothing of the run's own runs between two of
// its pipeline.py calls, so the watcher, the one process alive for the whole
// session, asks for it: `pipeline.py tick`, which itself decides whether this
// checkout's run is desk-started and its last ledger commit old enough, and
// commits and pushes the board files if so (`hook.mjs` runTick). The tick
// rate-limits itself, so the watcher adds no limit of its own: one stacked on
// the tick's would leave gaps past ten minutes.
//
// This is when the watcher tries: at every pulse, with the desk's start in
// its environment (ALYDASH_RUN_START, which the runners give Claude Code and
// the hooks inherit) and the session's cwd in its job, and never while one
// still runs. A tick that hangs is stopped at TICK_TIMEOUT_MS (the tick's own
// worst case is about four minutes). A pipeline.py synced before `tick`
// answers "invalid choice" with exit 2: one python3 start a pulse.
//
// ALYDAS-1110. And only while the session is on a run with a ledger to push
// (`hook.mjs` onLiveRun): most sessions are no pipeline run, and asking python3 about
// one every minute is a call a machine may have nothing to answer with.
export const TICK_TIMEOUT_MS = 5 * 60_000;

// Gate 6 of wave 3: ALYDASH_TICK_TIMEOUT_MS, a whole number of milliseconds,
// stands in for TICK_TIMEOUT_MS in the tests only, so a tick that hangs can
// be seen stopped without a five-minute wait. Anything else is the constant.
export function tickTimeout(env) {
  const ms = Number(env?.ALYDASH_TICK_TIMEOUT_MS);
  return Number.isInteger(ms) && ms > 0 ? ms : TICK_TIMEOUT_MS;
}

export function tickDue({ runStart, cwd, running, ledger }) {
  if (running || !ledger) return false;
  if (typeof runStart !== 'string' || runStart.trim() === '') return false;
  return typeof cwd === 'string' && cwd !== '';
}

// The pulse's body: the run and the three fields every beat names, and
// `pulse: true`, on which the desk stamps the run alive and changes nothing
// else. It asks for no answers, and the desk takes no message on it.
//
// ALYDAS-674, S5. And the session's builders, when there are any and the
// laptop is told it sends them (`hook.mjs` buildersFor): each open one with
// its transcript's last change, so the desk reads Quiet per builder. The key
// is left out when there are none, so a pulse with no builders is the pulse
// it was. Still no `answers` and no `heard`: the builders take no message.
//
// ALYDAS-807. And, once the laptop is told (`told`), the tool the session is
// running and since when, as the hooks keep them in the state: how the desk
// hears of a start no hook could send, and of one cleared with no beat.
export function pulseBody(state, builders = null, { told = false } = {}) {
  const body = {
    run: state.run,
    agent: AGENT,
    statusLine: state.last?.statusLine ?? statusLine(null, Boolean(state.idle)),
    pulse: true,
  };
  if (told === true) {
    body.tool = typeof state.tool === 'string' ? state.tool : '';
    body.toolSince = toolSinceOf(state);
  }
  if (Array.isArray(builders) && builders.length > 0) body.builders = builders;
  return body;
}

// Whether the desk's answer to a pulse ends the watch: the run has ended, or
// the token is no longer taken (401, 403). Anything else, a desk that could
// not be reached included, is tried again at the next pulse.
export function pulseEnds(reply) {
  if (reply === null || reply === undefined) return false;
  if (reply.status === 401 || reply.status === 403) return true;
  return reply.status >= 200 && reply.status < 300 && (reply.json?.session?.endedAt ?? null) !== null;
}
