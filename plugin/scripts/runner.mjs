// ALYDAS-127, S5 (design D5). `/alydash:runner`: this laptop takes agent work
// a person starts on the desk, for this repository's app, with the
// repository's stored connection. The rules are lib/runner.mjs's; this is the
// I/O, in the pattern of hook.mjs's watcher (lib/watch.mjs): a command that
// returns at once, and a detached worker that outlives it.
//
//   start [--data <dir>]   checks the connection and leaves one worker
//                          running for this repository; says so and returns
//   stop  [--data <dir>]   ends this repository's worker; the sessions it
//                          started carry on until they end
//   work <job file> <nonce>
//                          the worker, started by `start`, never by a person
//   carry <worktree> <session> [--outcome <file>]
//                          ALYDAS-127, S7: waits at the hold a session ended
//                          at, then resumes that session with the answer, and
//                          again at its next hold, until it ends at none. The
//                          worker starts it.
//                          With --outcome, it files there how it ended (Gate 8,
//                          G8C-4), so a carry that died is told from one that
//                          ended. Any other flag is refused by name.
//   sandbox                ALYDAS-780, S8: what a sandbox machine's unit runs
//                          at every boot, never a person and never a laptop.
//                          One start, then it shuts the machine down. After
//                          a carry that left the run open it runs the run's
//                          last step in its own process (`wrapUp`, ALYDAS-752
//                          and ALYDAS-753, S3): what the session committed
//                          and did not push is pushed, and a run still open
//                          on the desk is closed. The laptop worker never
//                          runs that step, and no command does.
//                          With --gave-up (the unit's, once the command
//                          kept crashing): ends the run and shuts down.
//                          (lib/sandbox.mjs, infra/sandbox/README.md).
//   git-credential <scope> <get|store|erase>
//                          git's credential helper on a sandbox machine: it
//                          asks the desk for an hour of GitHub access.
//   gh <the real gh> ...   the `gh` on a sandbox session's PATH: the real one,
//                          run with that hour's token.
//
// The worker holds no token: each turn of its loop reads credentials.json
// again, as the hook's watcher does, for that turn's claim and the
// acknowledgements it sends, and sends the token only to the desk the entry
// names. An acknowledgement tried again (`settle`, for up to the two-minute
// window) goes with the entry read at the start of that turn, not a fresh
// read each try. Nothing it prints or files carries the token.
//
// The job file (`runner/<repo>.json` in the plugin's data directory) is the
// claim on the repository: it names the worker's nonce and pid, and a worker
// whose nonce it no longer names leaves. Beside it, `runner/<repo>.starts.json`
// is what the worker began, by start id, with the session and the process of
// each: the dedupe, and what lets a worker started later still stop a session
// whose run has ended. Each session's output is in `runner/logs/<start>.log`.
//
// ALYDAS-511 (design D5). A start is acknowledged before `claude` is launched
// for it, and launched only when the desk answers 200. Until then it is filed
// with its session, its worktree and its prompt and no process, so a worker
// started later acknowledges it again and launches that same session.
//
// ALYDAS-523 (design D3). A session the worker began whose `claude` process
// exited with no SessionEnd (killed, crashed) never sent its ended beat, so
// its run would only go Gone on the desk and no landing Ask would come. When
// the worker sees the process gone and the run waits on no hold, and the
// session's state file (`sessions/<session>.json`, the hook's) is still there
// with no SessionEnd recorded in it and no ended beat waiting to go
// (`<session>.end.json`), it sends that ended beat itself (lib/session.mjs
// diedBeat): the session's last beat, ended, with no reply, and the git facts
// of its worktree read as the hook reads them, once the laptop has been told
// of them (told.json). Then it removes the state file, so a SessionEnd that
// comes late finds nothing to end. Only the sessions this worker began pass
// this way; a session a person started by hand is never its to end.
//
// ALYDAS-752, S2. A headless session is over when its turn ends, so one that
// ended its turn with a command of its own still running in the background
// lost that command. `carry` now has a second reason to resume a session:
// where it finds no hold, it reads the end record the session's hook left at
// its last Stop (`sessions/<session>.last.json`, lib/carry-on.mjs) and, when
// the rule says so, resumes the session with a prompt that says its turn
// ended while the command ran and to check what it came to (lib/carry-on.mjs
// carryOnPrompt); at most CARRY_ON_TRIES times.
// The hook of a session about to be carried on sends no ended beat and keeps
// its state, so the resumed session is the same run on the desk; whenever
// carry stops, it sends the beat that closes a run still open (`closeRun`),
// with the give-up line as its reply when it gave up. The plugin's data
// folder is the folder of ALYDASH_CREDENTIALS, which the worker sets. The
// laptop worker starts a carry for this as it does at a hold.
//
// ALYDAS-786. Wrap-up's closing beat carries the last reply of the session's
// transcript when it can find and read it (prompts on and the laptop told, as
// the hook's), and carry's give-up line over it.
//
// ALYDAS-780, after the first real machine (2 December 2026). A correction
// to "a headless session is over when its turn ends", which was measured on
// claude 2.1.332. On 2.1.333 the turn ends and the process does not: it
// stays alive while a command of its own runs in the background, and is then
// given another turn. On a sandbox machine that kept the command waiting on
// a session at a hold for ever, so `sandbox` now ends a session whose turn
// is over at a hold (lib/sandbox.mjs turnOverAtHold). Nothing else here was
// changed for it: the laptop worker and `carry` wait on the process as before.

import { execFile, spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { accessSync, appendFileSync, chmodSync, closeSync, constants, existsSync, mkdirSync, openSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { dirname, isAbsolute, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { CARRY_ON_TRIES, GAVE_UP, carriedOn, carryOnPrompt, carryOnReason, closingBeat } from './lib/carry-on.mjs';
import { CREDENTIALS_FILE, ensurePrivateDir, isLive, pickCredential, pluginDataDir, readCredentials, saveCredential, sendsHeartbeat, writePrivateJson } from './lib/credentials.mjs';
import { deskUrl, getJson, postJson } from './lib/desk.mjs';
import { clearImages, clearOldImages, fetchImages, withImages } from './lib/images.mjs';
import { repoOf } from './lib/repo.mjs';
import {
  ACK_RETRY_MS,
  ACK_WINDOW_MS,
  CLAIM_BACKOFF_MS,
  CLAIM_MIN_MS,
  CLAIM_HOLD_S,
  CLAIM_TIMEOUT_MS,
  NOT_A_REPO,
  NOT_CONNECTED,
  PIPELINE_SCRIPT,
  RECONNECT,
  RUNNER_NOT_RUNNING,
  RUNNER_STOPPED,
  RUNNER_TICK_MS,
  ackOutcome,
  answerPrompt,
  claimEnds,
  claudeArgs,
  claudeEnv, workerEnv,
  firstDelivery,
  heldPhase,
  holdOutcome,
  holdsRunnerScope,
  lastDecision,
  refusedEnv,
  repoKey,
  resumeArgs,
  runEnded,
  runnerAlready,
  runnerStarted,
  startOf,
  worktreePath,
} from './lib/runner.mjs';
import { identityOf, isAlive, isStillThere, pulseBody, sinceStart, startedOf } from './lib/watch.mjs';
import { gitFacts, lastReplyText } from './lib/outcome.mjs';
import { AGENT, REPLY_LINE_MAX, SENDS_VERSION, diedBeat, endedBeat, itemRetry, replyLine, runName, runStartOf, sendsPrompt } from './lib/session.mjs';
import { branchFor, gitAuthEnv, withoutSecrets, wrapUpPlan } from './lib/wrap-up.mjs';
import { mergesPullRequest, NEVER_MERGES, STOPPED_EXIT, WATCH_ASKED_EXIT, watchHanded, watchKey, watchPrompt, watchToKeep, watchedBranch, watchedRun } from './lib/pr-watch.mjs';
import {
  DONE_PATH,
  DONE_RETRY_MS,
  DONE_TIMEOUT_MS,
  DONE_TRIES,
  GIT_IDENTITY,
  GIT_TOKEN_PATH,
  GIT_TOKEN_TRIES,
  HELPER_SAYS,
  HOLD_END_GRACE_MS,
  HOLD_LOOK_MS,
  HOLD_SETTLE_MS,
  endsAtHoldSays,
  holdLook,
  holdOpenMs,
  cloneFailed,
  BEGAN_FILE,
  STEP_PATH,
  stepBody,
  stepTimeoutMs,
  beganOf,
  stepLine,
  gitTokenRetryMs,
  PAUSING_PATH,
  PICKED_UP,
  PICKUP_FAILED,
  RUN_TOKEN_SCOPES,
  SANDBOX_SESSION_ENV,
  SETTING_UP,
  STEPS,
  afterCarry,
  bootDecision,
  cloneUrlOf,
  credentialLines,
  credentialScope,
  credentialWanted,
  pickupOf,
  foldersOf,
  ghShim,
  pathWith,
  sandboxEnv,
  gaveUpReason,
  selfStopMs,
  sessionDied,
  setupFailed,
  signedIn,
  NO_SIGN_IN,
  withoutTokens,
  machineModel,
  pauseInOrder,
  resumeInOrder,
  HOLD_NOT_PUSHED,
  HOLD_NOT_PUSHED_EXIT,
  heldRunEnd,
  holdNotPushedReply,
  notPushedAgain,
  withRunModel,
  setupLimitMs,
  setupTimedOut,
  turnEnded,
  turnOverAtHold,
  watchSays,
  watchSaysMs,
  shutdownCommand,
  stateOf,
} from './lib/sandbox.mjs';

const CLAIM_PATH = '/api/runner/laptop/claim';
const CLAIMED_PATH = '/api/runner/laptop/claimed';
const HEARTBEAT_PATH = '/api/sessions/heartbeat';
// hook.mjs's SESSION_ID: a session id names a file in sessions/.
const SESSION_ID = /^[A-Za-z0-9_-]{1,128}$/;

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function readJson(path) {
  try {
    return JSON.parse(readFileSync(path, 'utf8'));
  } catch {
    return null;
  }
}

function git(cwd, args, timeout = 60_000) {
  return new Promise((resolve) => {
    execFile('git', ['-C', cwd, ...args], { timeout, env: { ...process.env, GIT_TERMINAL_PROMPT: '0' } }, (error, stdout, stderr) => {
      resolve({ ok: !error, out: String(stdout ?? '').trim(), err: String(stderr ?? '').trim() });
    });
  });
}

const pinnedDesk = (env) => ((env.ALYDASH_URL ?? '').trim() !== '' ? deskUrl(env) : null);

function filesOf(dataDir, repo) {
  const dir = join(dataDir, 'runner');
  const key = repoKey(repo);
  return { dir, job: join(dir, `${key}.json`), starts: join(dir, `${key}.starts.json`), log: join(dir, `${key}.log`), logs: join(dir, 'logs') };
}

// Where this command is: the repository's top level and its `owner/name`.
async function whereAmI(cwd) {
  const top = await git(cwd, ['rev-parse', '--show-toplevel'], 5_000);
  if (!top.ok || top.out === '') return null;
  const repo = await repoOf(top.out);
  return repo === null ? null : { root: top.out, repo };
}

export async function start({ env = process.env, dataArg, cwd = process.cwd() } = {}) {
  const dataDir = pluginDataDir(env, dataArg);
  const here = await whereAmI(cwd);
  if (here === null) return { code: 0, lines: [NOT_A_REPO] };
  const entry = pickCredential(dataDir, here.repo, { desk: pinnedDesk(env) });
  if (!isLive(entry)) return { code: 0, lines: [NOT_CONNECTED] };
  // A connection from before the laptop runner: said, and nothing else done.
  if (!holdsRunnerScope(entry)) return { code: 0, lines: [RECONNECT] };

  const files = filesOf(dataDir, here.repo);
  const current = readJson(files.job);
  if (current !== null && Number.isInteger(current.watcher) && isAlive(current.watcher) && current.desk === entry.desk) {
    return { code: 0, lines: [runnerAlready(entry.appName, entry.desk)] };
  }
  ensurePrivateDir(files.dir);
  const nonce = randomUUID();
  const job = { dataDir, desk: entry.desk, repo: here.repo, root: here.root, nonce, at: Date.now(), watcher: null };
  writePrivateJson(files.job, job);
  const child = spawn(process.execPath, [fileURLToPath(import.meta.url), 'work', files.job, nonce], {
    cwd: here.root,
    detached: true,
    stdio: 'ignore',
    // The short list, not the person's shell: see workerEnv.
    env: workerEnv(env),
  });
  child.unref();
  if (Number.isInteger(child.pid) && readJson(files.job)?.nonce === nonce) writePrivateJson(files.job, { ...job, watcher: child.pid });
  return { code: 0, lines: [runnerStarted(entry.appName, entry.desk)] };
}

export async function stop({ env = process.env, dataArg, cwd = process.cwd() } = {}) {
  const dataDir = pluginDataDir(env, dataArg);
  const here = await whereAmI(cwd);
  if (here === null) return { code: 0, lines: [NOT_A_REPO] };
  const files = filesOf(dataDir, here.repo);
  const current = readJson(files.job);
  if (current === null) return { code: 0, lines: [RUNNER_NOT_RUNNING] };
  // The worker leaves at its next tick, on finding the file gone.
  rmSync(files.job, { force: true });
  return { code: 0, lines: [Number.isInteger(current.watcher) && isAlive(current.watcher) ? RUNNER_STOPPED : RUNNER_NOT_RUNNING] };
}

// ---------------------------------------------------------------------------
// ALYDAS-127, S7 (Ask 79e3e335, runner-waits). Waiting at a hold, then
// resuming the session. The rules are lib/runner.mjs's.

// The run ledgers in a worktree: `<root>/boards/<date>-<slug>.json`, the root
// one or two folders down (`docs`, `docs/superpowers`), as the pipeline is
// told it with `--root`. Each with its events, `<ledger>.events.jsonl`.
export const ledgersIn = (worktree) => ledgerFilesIn(worktree).map((path) => ({ path, run: readJson(path) }));
export function ledgerFilesIn(worktree) {
  const dirs = (at) => {
    try {
      return readdirSync(at).filter((name) => !name.startsWith('.') && name !== 'node_modules' && statSync(join(at, name)).isDirectory());
    } catch {
      return [];
    }
  };
  const roots = dirs(worktree).flatMap((one) => [join(worktree, one), ...dirs(join(worktree, one)).map((two) => join(worktree, one, two))]);
  const found = [];
  for (const root of roots) {
    let names = [];
    try {
      names = readdirSync(join(root, 'boards')).filter((name) => name.endsWith('.json')).sort();
    } catch {
      continue;
    }
    for (const name of names) found.push(join(root, 'boards', name));
  }
  return found;
}

function eventsOf(ledgerPath) {
  try {
    return readFileSync(`${ledgerPath.slice(0, -'.json'.length)}.events.jsonl`, 'utf8')
      .split('\n')
      .filter((line) => line.trim() !== '')
      .map((line) => {
        try {
          return JSON.parse(line);
        } catch {
          return null;
        }
      });
  } catch {
    return [];
  }
}

const heldKey = (held) => (held === null ? null : `${held.slug}:${held.n}:${held.attempt}`);

// ---------------------------------------------------------------------------
// ALYDAS-752, S2. The end record a session's hook left, and the beat that
// closes a run nobody else will.

const lastFileOf = (dataDir, session) => join(dataDir, 'sessions', `${session}.last.json`);

// The session's end record, or null: none, or not this session's.
function endRecordOf(dataDir, session) {
  if (typeof dataDir !== 'string' || typeof session !== 'string' || !SESSION_ID.test(session)) return null;
  const record = readJson(lastFileOf(dataDir, session));
  return record !== null && typeof record === 'object' && !Array.isArray(record) && record.session === session ? record : null;
}

// The plugin's data folder as `carry` knows it: the folder of the store
// ALYDASH_CREDENTIALS names (the worker sets it to its own data folder's),
// else CLAUDE_PLUGIN_DATA. Null when neither says.
export function dataDirOf(env) {
  const named = String(env.ALYDASH_CREDENTIALS ?? '').trim();
  if (named !== '' && isAbsolute(named)) return dirname(named);
  try {
    return pluginDataDir(env);
  } catch {
    return null;
  }
}

// The credential a session beat with: the caller's repository and desk, else
// the ones its hook recorded at its start. Null when none is live or it may
// not beat.
async function entryOf(dataDir, state, worktree, repo, desk) {
  const of = repo ?? (typeof state.repo === 'string' ? state.repo : typeof worktree === 'string' ? await repoOf(worktree) : null);
  const entry = pickCredential(dataDir, of, { desk: desk ?? (typeof state.desk === 'string' ? state.desk : null) });
  return isLive(entry) && sendsHeartbeat(entry) ? entry : null;
}

// Follow-up to S2. Before a carry-on, the desk is asked whether a person
// stopped the run since the session's last Stop hook, which no hook was there
// to hear. The ask is one pulse for the run (lib/watch.mjs pulseBody, the
// watcher's): the desk stamps the run alive and changes nothing else, takes
// no message on it, and answers stop once Stop was pressed. A desk that does
// not answer, or fails (5xx), is asked ASK_TRIES times, ASK_RETRY_MS apart,
// and then the session is resumed all the same: losing the work to a desk
// that is down is worse than one resume, which the resumed session's first
// hook stops if the run was stopped. Answers 'stop' or 'go'. The desk answers
// a pulse stop or continue and never budget (runs' heartbeat.ts, the pulse).
export const ASK_TRIES = 3;
export const ASK_RETRY_MS = 1_000;
async function askDesk(entry, state) {
  for (let tries = 1; tries <= ASK_TRIES; tries += 1) {
    const answer = await postJson(`${entry.desk}${HEARTBEAT_PATH}`, pulseBody(state), { token: entry.token }).catch(() => null);
    if (answer !== null && !(answer.status >= 500 && answer.status <= 599)) {
      const directive = answer.status >= 200 && answer.status < 300 ? answer.json?.directive : null;
      return directive?.kind === 'stop' ? 'stop' : 'go';
    }
    if (tries < ASK_TRIES) await sleep(ASK_RETRY_MS);
  }
  return 'go';
}

// As the hook does on hearing a stop: the session's state and its end record
// say stopped.
function markStopped(dataDir, session, state) {
  writePrivateJson(join(dataDir, 'sessions', `${session}.json`), { ...state, stopped: true });
  const record = endRecordOf(dataDir, session);
  if (record !== null) writePrivateJson(lastFileOf(dataDir, session), { ...record, stopped: true });
}

// The reply the run's last step (`wrapUp`) closes the run with when a carry
// that left the run open (`leaveOpen`) gave up: the give-up line, else null.
// Read off the end record carry left.
function gaveUpReplyOf(dataDir, session) {
  return endRecordOf(dataDir, session)?.gaveUp === true ? GAVE_UP : null;
}

// Ends on the desk the run of a session that is over and whose run is still
// open there: its state file is still in sessions/, with no SessionEnd
// recorded in it and no ended beat waiting to go. The beat is the session's
// last, ended (lib/carry-on.mjs closingBeat), with the git facts of its
// worktree read as the hook reads them, once the laptop has been told of
// them, and `reply` as the run's last reply when there is one to say. Then
// the session's files go, so a SessionEnd that comes late finds nothing to
// end. Answers null when there was nothing to end or nothing to send it
// with, else the desk's status (null when the beat did not reach it).
//
// F3 of the fix pass after Gate 8. With `afterStop`, a run a person stopped
// is told too (lib/carry-on.mjs closingBeat), so the run's last step can say
// after its push what origin has of a stopped run.
//
// F4. `prUrl` is the address of the run's pull request, when one was found:
// the text, or a function that asks for it, called only once there is a beat
// to send.
export async function closeRun({ dataDir, session, worktree, start = null, reply = null, repo = null, desk = null, afterStop = false, prUrl = null }) {
  if (typeof session !== 'string' || !SESSION_ID.test(session)) return null;
  const sessions = join(dataDir, 'sessions');
  const stateFile = join(sessions, `${session}.json`);
  if (existsSync(join(sessions, `${session}.end.json`))) return null;
  const state = readJson(stateFile);
  if (state === null || state.sessionId !== session) return null;
  const told = Number(readJson(join(dataDir, 'told.json'))?.sends) >= SENDS_VERSION;
  const facts =
    told && typeof worktree === 'string'
      ? await gitFacts(worktree, (dir, args) => git(dir, args, 3_000).then((said) => (said.ok ? said.out : null)), {
          startHead: typeof state.startHead === 'string' ? state.startHead : null,
          // Gate 8 (G8W2): as the hook reads it.
          startOrigin: typeof state.startOrigin === 'string' ? state.startOrigin : null,
          since: Number.isFinite(state.startedAt) ? state.startedAt : null,
        })
      : null;
  if (closingBeat(state, facts, start, reply, { afterStop }) === null) return null;
  const body = closingBeat(state, facts, start, reply, { afterStop, prUrl: typeof prUrl === 'function' ? await prUrl().catch(() => null) : prUrl });
  const entry = await entryOf(dataDir, state, worktree, repo, desk);
  if (entry === null) return null;
  const answer = await postJson(`${entry.desk}${HEARTBEAT_PATH}`, body, { token: entry.token }).catch(() => null);
  for (const name of [`${session}.json`, `${session}.watch.json`, `${session}.last.json`]) rmSync(join(sessions, name), { force: true });
  return { status: answer === null ? null : answer.status };
}

// F5 of the fix pass after Gate 8. What became of a beat sent to end a run,
// said as it happened: ended there on a 2xx, the desk's answer when it
// refused, and when it could not be reached, that it was tried.
function endedThere(what, who, status) {
  if (status === null) return `${what}; ${who} tried to end it there, and the desk could not be reached.`;
  if (status >= 200 && status < 300) return `${what}, so ${who} ended it there (${status}).`;
  return `${what}; ${who} tried to end it there, and the desk answered ${status}.`;
}

// F3. What became of the beat that tells the desk, after the push, what
// origin has of a run that was stopped and ended already.
function toldThere(status) {
  const what = 'The run was stopped on the desk before this step';
  if (status === null) return `${what}; this step tried to tell the desk what origin now has, and the desk could not be reached.`;
  if (status >= 200 && status < 300) return `${what}, so this step told the desk what origin now has (${status}).`;
  return `${what}; this step tried to tell the desk what origin now has, and the desk answered ${status}.`;
}

// A child in the foreground, its output on ours. With `until`, ended at that
// instant: answers whether it was.
function foreground(command, args, { cwd, env, until = null }) {
  return new Promise((resolve) => {
    const child = spawn(command, args, { cwd, env, stdio: ['ignore', 'inherit', 'inherit'] });
    let cut = false;
    const left = until === null ? null : until.getTime() - Date.now();
    const timer =
      left === null
        ? null
        : setTimeout(() => {
            cut = true;
            child.kill('SIGTERM');
          }, Math.max(0, left));
    child.once('error', () => {
      if (timer) clearTimeout(timer);
      resolve({ code: null, cut });
    });
    child.once('exit', (code) => {
      if (timer) clearTimeout(timer);
      resolve({ code, cut });
    });
  });
}

// The session ended. While its run's ledger says a phase waits on a hold:
// wait at it with the pipeline's own `hold` (the same token, read from
// ALYDASH_CREDENTIALS, and the same run, the ledger's slug, in the same
// session, CLAUDE_CODE_SESSION_ID), then resume the session with what was
// answered. Ends when the session ends at no hold, when a hold ends with no
// answer (a stop, or the Ask expired).
//
// Gate 8 fix (G8C-4). With `outcome`, how it ended is filed there, with this
// process's pid, before it returns: the worker reads it to tell a carry that
// ended (nothing follows) from one that died at the hold (it waits again).
//
// ALYDAS-752, S2. At no hold, the session's end record decides: a session a
// runner started whose last Stop had a command of its own still running is
// resumed, told that the command died with it, and the loop goes round, since
// the resumed session may end at a hold, end for good, or end once more with
// its command running. However it stops carrying, a run still open on the
// desk is closed first (`closeRun`), and the end record goes.
//
// Follow-up. Before each carry-on the desk is asked whether the run was
// stopped (`askDesk`): a stop means no resume, and the run is ended as the
// hook ends a stopped one, its last beat, ended, with the state and the
// record marked stopped. With `leaveOpen` (a sandbox machine's, whose last
// step pushes and then closes the run itself), carry does all of this
// but the closing: a run still open stays open, its state and its end record
// stay, a give-up is written on the record (`gaveUp`, read by
// `gaveUpReplyOf`), and one line says the run was left open.
//
// ALYDAS-780, S8. With `holdFor`, a wait at a hold is ended that many
// milliseconds in while it is still unanswered, and carry ends `paused`:
// nothing is written on the run's log, the question stays open, and the
// hold is waited at again by whoever runs carry next (a sandbox machine,
// which stops itself and is started on the answer). And the answer says how
// carry ended (`ended`), which its callers before this did not read.
//
// ALYDAS-780, after the first real machine (2 December 2026), round 2. With
// `runResumed`, a resumed session is run by the caller and not by carry:
// it is called with Claude Code's arguments for the resume (`resumeArgs`)
// and `{ cwd, env }`, and answers once that session's process is gone. A
// sandbox machine passes one that ends a resumed session whose turn is over
// at its next hold and whose process stays (claude 2.1.333), so the loop
// below comes round to that hold and waits at it. Without it, carry runs
// `claude` in the foreground and waits for it to exit, as it always did:
// the laptop worker passes none.
//
// ALYDAS-1049, S5. A watch on the run's pull request (`pipeline.py watch-pr`)
// is waited at as a hold is: the session has ended, the runner watches, and
// the session is resumed with what the watch came to. It never pauses a
// machine, since checks end by themselves; the fix limit's question is a hold
// (`--runner`: raised by the loop's own `hold`, which may pause). A session
// that comes back to the same outcome with nothing done is not resumed again.
//
// The watch the session itself started may outlive it for a moment, and only
// one watches at a time. So a watch that is refused (exit 2) while the ledger
// still waits is tried again for `watchBusy.forMs`, and then given up on with
// why, on the run's own log.
//
// ALYDAS-1029, S2. With `model`, every session carry resumes runs on it (a
// sandbox machine always passes one); without, none is named (the laptop).
const WATCH_REFUSED_EXIT = 2;
const WATCH_BUSY = Object.freeze({ forMs: 60_000, everyMs: 5_000 });
export async function carry({ worktree, session, env = process.env, outcome = null, leaveOpen = false, holdFor = null, runResumed = null, model = null, watchBusy = WATCH_BUSY }) {
  const lines = [];
  // F6 of the fix pass after Gate 8. A resume is said as it happens, before
  // the session runs, and is not kept among the lines carry ends with: main
  // prints those, so a line kept there as well was printed twice.
  const say = (line) => process.stdout.write(`${line}\n`);
  const holdEnv = { ...env, CLAUDE_CODE_SESSION_ID: session };
  const dataDir = dataDirOf(env);
  const resumed = (args) => (runResumed === null ? foreground('claude', args, { cwd: worktree, env }) : runResumed(args, { cwd: worktree, env }));
  let last = null;
  let lastWatch = null;
  // The run's watch as its ledger has it now, and the resume it asks for.
  const here = async () => headBranchOf((await git(worktree, ['symbolic-ref', '-q', 'HEAD'], 5_000)).out);
  const watchNow = (slug) => ledgersIn(worktree).find((one) => one.run?.slug === slug)?.run?.watch ?? null;
  const past = () => {
    const before = dataDir === null ? null : endRecordOf(dataDir, session);
    if (before !== null) writePrivateJson(lastFileOf(dataDir, session), { ...before, used: true });
  };
  const ends = async (ended, line, reply = null, prUrl = null) => {
    if (dataDir !== null && leaveOpen) {
      const record = endRecordOf(dataDir, session);
      if (reply !== null && record !== null) writePrivateJson(lastFileOf(dataDir, session), { ...record, gaveUp: true });
      const state = SESSION_ID.test(session) ? readJson(join(dataDir, 'sessions', `${session}.json`)) : null;
      if (closingBeat(state, null) !== null) lines.push("The session's run is still open on the desk, and is left open for the machine's last step to close.");
    } else if (dataDir !== null) {
      try {
        const closed = await closeRun({ dataDir, session, worktree, start: runStartOf(env), reply, desk: pinnedDesk(env), prUrl });
        if (closed !== null) lines.push(endedThere("The session's run was still open on the desk", 'the runner', closed.status));
      } catch (error) {
        lines.push(`The runner could not end the session's run on the desk: ${errorText(error)}`);
      }
      if (SESSION_ID.test(session)) rmSync(lastFileOf(dataDir, session), { force: true });
    }
    if (outcome !== null) {
      try {
        writePrivateJson(outcome, { pid: process.pid, ended, at: Date.now() });
      } catch {}
    }
    return { code: 0, lines: [...lines, line], ended };
  };
  for (;;) {
    const held = heldPhase(ledgersIn(worktree));
    const watched = held === null ? watchToKeep(ledgersIn(worktree), await here()) : null;
    if (watched !== null) {
      say(`Watching the checks of pull request #${watched.pr} in place of the session.`);
      const watching = async () => (await foreground('python3', [PIPELINE_SCRIPT, '--root', watched.root, 'watch-pr', watched.slug, '--runner'], { cwd: worktree, env: holdEnv })).code;
      const refused = (one) => one === WATCH_REFUSED_EXIT && watchNow(watched.slug)?.state === 'watching';
      let code = await watching();
      for (const end = Date.now() + watchBusy.forMs; refused(code) && Date.now() < end; code = await watching()) await sleep(watchBusy.everyMs);
      if (refused(code)) {
        const why = `The checks of pull request #${watched.pr} are not watched any more: another watch of this run was still going, or Phase 9 is not open, and the runner's own was refused for ${Math.round(watchBusy.forMs / 1000)} seconds.`;
        await logOnRun(watched, why, { worktree, env: holdEnv });
        return ends('unanswered', `${why} The session is not resumed.`);
      }
      if (code === WATCH_ASKED_EXIT) continue;
      if (code === STOPPED_EXIT) return ends('stopped', 'The run was stopped on the desk while its checks were watched, so the session is not resumed.');
      const watch = watchNow(watched.slug);
      const prompt = watch?.state === 'watching' || watch?.state === 'pushed' ? null : watchPrompt(watch, watched.slug);
      if (prompt === null) return ends('unanswered', `The watch on pull request #${watched.pr} ended with nothing to carry on with (${code ?? 'no exit code'}), so the session is not resumed.`);
      if (watchKey(watch) === lastWatch) return ends('held-again', `The watch on pull request #${watched.pr} came to the same thing again after the session resumed, so the runner stops here.`);
      lastWatch = watchKey(watch);
      say(`The watch on pull request #${watched.pr} ended; resuming session ${session}.`);
      past();
      await resumed(resumeArgs(prompt, session, model));
      continue;
    }
    if (held === null) {
      const record = dataDir === null ? null : endRecordOf(dataDir, session);
      const why = carryOnReason(record, { held: false });
      if (why === 'gave-up') return ends('gave-up', GAVE_UP, GAVE_UP);
      if (why !== 'resume') return ends('no-hold', 'The session ended at no hold, so there is nothing to wait for.');
      // Follow-up. A Stop pressed since the session's last Stop hook.
      const stateFile = join(dataDir, 'sessions', `${session}.json`);
      const state = readJson(stateFile);
      const entry = state !== null && state.sessionId === session && typeof state.run === 'string' ? await entryOf(dataDir, state, worktree, null, pinnedDesk(env)) : null;
      const said = entry === null ? 'go' : await askDesk(entry, state);
      if (said === 'stop') {
        // As the hook does on hearing a stop: the state and the record say
        // stopped, and the desk is told the run ended.
        markStopped(dataDir, session, state);
        await postJson(`${entry.desk}${HEARTBEAT_PATH}`, endedBeat(state), { token: entry.token }).catch(() => null);
        if (!leaveOpen) for (const name of [`${session}.json`, `${session}.watch.json`]) rmSync(join(dataDir, 'sessions', name), { force: true });
        return ends('stopped', 'The run was stopped on the desk, so the session is not resumed.');
      }
      // F2 of the fix pass after Gate 8. A session that opened its pull
      // request and left a command of its own running (a dev server)
      // delivered, and is not resumed for it. GitHub is asked as the run's
      // last step asks it (`pullRequestFor`), for the session's own branch;
      // when gh is not there or cannot answer, the session is resumed as before.
      // F8d: only a pull request that counts, on a branch that is the run's
      // (`sessionPullRequest`). With no start known, GitHub is not asked and
      // the session is resumed, as before the first fix pass.
      // ALYDAS-1049. Not while its watch handed it something to fix: the
      // pull request is there, and the work on it is not done.
      const fixing = watchHanded(ledgersIn(worktree), await here());
      const delivered = fixing ? { start: { at: 0 }, pullRequest: false, url: null } : await sessionPullRequest(worktree, env, { dataDir, session, unknownStart: 'skip' });
      if (delivered.start.at === null && !lines.includes(CARRY_START_UNKNOWN)) lines.push(CARRY_START_UNKNOWN);
      if (delivered.unsaid === true && !lines.includes(FIELDS_MISSING)) lines.push(FIELDS_MISSING);
      if (delivered.pullRequest === true) {
        return ends('delivered', 'The session has a pull request already, so it is not resumed for the command it left running.', null, delivered.url);
      }
      // Counted on the record before the session runs, so a carry that dies
      // mid-way and is started again does not resume on the same end twice.
      const next = carriedOn(record);
      writePrivateJson(lastFileOf(dataDir, session), next);
      say(`The session ended with a command of its own still running; resuming session ${session} (carry-on ${next.tries} of ${CARRY_ON_TRIES}).`);
      await resumed(resumeArgs(carryOnPrompt(record), session, model));
      continue;
    }
    if (heldKey(held) === last) {
      return ends('held-again', `Phase ${held.n} is held again on the same question after the session resumed, so the runner stops here.`);
    }
    last = heldKey(held);
    const pipeline = [PIPELINE_SCRIPT, '--root', held.root];
    const pauseAt = Number.isFinite(holdFor) && holdFor > 0 ? new Date(Date.now() + holdFor) : null;
    const waited = await foreground('python3', [...pipeline, 'hold', held.slug, String(held.n)], { cwd: worktree, env: holdEnv, until: pauseAt });
    if (waited.cut) {
      return ends('paused', `Phase ${held.n} is still waiting on the desk ${Math.round(holdFor / 1000)} seconds into its hold, so the wait stops here. The question stays open on the desk.`);
    }
    // ALYDAS-1029, Gate 6 (the lead's ruling (a)). On a machine (a wait that
    // can pause), a hold that could not be pushed did not wait: it is a pause,
    // named on the ledger, and never an unanswered hold. The laptop, which
    // never pauses, is as before.
    if (pauseAt !== null && waited.code === HOLD_NOT_PUSHED_EXIT) {
      return { ...(await ends('paused', `The hold on phase ${held.n} could not be pushed to origin, so it did not wait.`)), why: HOLD_NOT_PUSHED };
    }
    const ledger = ledgersIn(worktree).find((one) => one.run?.slug === held.slug) ?? null;
    const phase = ledger?.run?.phases?.find((one) => one?.n === held.n) ?? null;
    const outcome = holdOutcome(phase);
    if (outcome === 'unanswered') {
      return ends('unanswered', `The hold on phase ${held.n} ended with no answer to carry on with, so the session is not resumed.`);
    }
    // ALYDAS-1049. The fix limit's question: what the watch asks for next.
    const watch = phase?.n === 9 && outcome === 'sent-back' ? watchNow(held.slug) : null;
    const prompt = (watch === null ? null : watchPrompt(watch, held.slug)) ?? answerPrompt(outcome, held.n, lastDecision(eventsOf(ledger.path), held.n));
    if (watch !== null) lastWatch = null;
    say(`Phase ${held.n} was answered on the desk; resuming session ${session}.`);
    // ALYDAS-752, S2. The end record there is of the turn that ended at this
    // hold (the hold's own command was what it left running): it is not acted
    // on once the session has been resumed past it.
    past();
    await resumed(resumeArgs(prompt, session, model));
  }
}

// ---------------------------------------------------------------------------
// ALYDAS-752 and ALYDAS-753, S3. A run's last step, run whatever came before
// it. The rules are lib/wrap-up.mjs's.

// A command to its end: whether it succeeded, and what it printed.
// The words `wrapUp` says a refused push with, before git's reason.
const GIT_REFUSED = 'git refused the push: ';
// ALYDAS-1049. Work committed on a watched branch that its watch never pushed:
// where it went, or that it went nowhere. The machine is deleted after this.
const keptAside = (branch, aside) => `Work committed on ${branch} was not pushed by the watch on its pull request, so it is not in it. It is on origin as ${aside}.`;
const keptNowhere = (branch, why) => `Work committed on ${branch} was not pushed by the watch on its pull request, and origin refused it under another name too. It is only on this machine, and goes when the machine is deleted.${why === '' ? '' : ` ${why}`}`;

// A line on the run's own log, which its page shows, by pipeline.py's `log`.
// Its failure is nothing: what called this says the same on its own output.
const logOnRun = ({ root, slug }, note, { worktree, env }) =>
  ran('python3', [PIPELINE_SCRIPT, '--root', root, 'log', slug, note, '--phase', '9', '--kind', 'escalated'], { cwd: worktree, env, timeout: 180_000 });

// Whether `branch` had a watch opened in this checkout, asked of the branch
// itself: with another one checked out its ledger is not in the folder. The
// ledger committed on it may be from before the watch, so the watch's own
// lock (pipeline.py cmd_watch_pr) is what says one was opened.
async function watchedElsewhere(local, branch) {
  const dir = await local(['rev-parse', '--absolute-git-dir']);
  let locks = [];
  try {
    locks = readdirSync(dir ?? '').flatMap((name) => /^alydash-watch-(.+)\.lock$/.exec(name)?.[1] ?? []);
  } catch {}
  if (locks.length === 0) return false;
  const files = ((await local(['ls-tree', '-r', '--name-only', `refs/heads/${branch}`])) ?? '').split('\n');
  for (const file of files.filter((one) => /(?:^|\/)boards\/[^/]+\.json$/.test(one) && locks.some((slug) => one.endsWith(`-${slug}.json`)))) {
    try {
      const run = JSON.parse((await local(['show', `refs/heads/${branch}:${file}`])) ?? 'null');
      if (run?.branch === branch && locks.includes(run.slug)) return true;
    } catch {}
  }
  return false;
}

function ran(command, args, { cwd, env, timeout = 60_000 }) {
  return new Promise((resolve) => {
    execFile(command, args, { cwd, env, timeout }, (error, stdout, stderr) => {
      // ALYDAS-1029, Gate 6: and its exit code, for a pause logged whose own push failed (pauseInOrder).
      const code = !error ? 0 : typeof error.code === 'number' ? error.code : null;
      resolve({ ok: !error, code, out: String(stdout ?? '').trim(), err: String(stderr ?? '').trim() });
    });
  });
}

// The run's checkout stores no credential, so the two commands that talk to
// origin are handed GH_TOKEN in their own environment (lib/wrap-up.mjs
// gitAuthEnv): it is written to no file and is in no argument. Origin's
// address is read only to know its host and is never printed: it may hold
// a token of its own. Nothing git or gh said is printed but one
// line of a refused push, with every secret taken out.
//
//   1. What origin has is fetched, so the count below is true of now. When
//      that fails, what this checkout last saw of origin stands.
//   2. The branches (`runBranches`): HEAD's (`branchFor`: the session's own,
//      or a name made from the item and the start when HEAD is detached or on
//      main, master or origin's default),
//      and, F1 of the fix pass after Gate 8, every other local branch the
//      session committed on and left.
//   3. The pushes, never forced, each under its branch's own name:
//      `git push origin <ref>:refs/heads/<branch>`.
//   4. Whether a pull request exists for any branch the run has on origin,
//      asked of gh with the same token (`pullRequestFor`). A gh that fails is
//      "not known", which does not fail the run once a branch is on origin.
//   5. Then the run, when it is still open on the desk and at no hold, is
//      closed (`closeRun`): its beat reads the git facts after the push, and
//      carries the give-up line when carry gave up.
//
// The last line said is the verdict, and the code says whether the run
// delivered: 0, or 1 when it ended with no pull request, at no hold, and
// nobody stopped it.
export async function wrapUp({ worktree, session = '', env = process.env }) {
  const lines = [];
  const token = String(env.GH_TOKEN ?? '').trim();
  const local = async (args) => {
    const said = await git(worktree, args, 30_000);
    return said.ok ? said.out : null;
  };
  const withToken = { ...env, GIT_TERMINAL_PROMPT: '0', ...gitAuthEnv(await local(['remote', 'get-url', 'origin']), token, env) };
  const toOrigin = (args) => ran('git', ['-C', worktree, ...args], { env: withToken, timeout: 120_000 });

  // The line that says why a push was refused: git's own error, or the ref it rejected.
  const refusedWhy = (err) => {
    const said = err.split('\n').map((line) => line.trim()).filter((line) => line !== '');
    return withoutSecrets(said.find((line) => /^(fatal|error): |\[(remote )?rejected\]/.test(line)) ?? said[0] ?? '', token).slice(0, 300);
  };

  await toOrigin(['fetch', '--quiet', 'origin']);
  const originHead = await local(['symbolic-ref', '--short', '-q', 'refs/remotes/origin/HEAD']);
  const dataDir = dataDirOf(env);
  const named = dataDir !== null && SESSION_ID.test(session);
  // F8d. When the run started, so that only its own branches are pushed and
  // asked about (`runBranches`), and only a pull request that counts is.
  const started = await runStartedAt(local, { dataDir: named ? dataDir : null, session });
  if (started.at === null) lines.push(START_UNKNOWN);
  const { head, also } = await runBranches(local, {
    defaults: [originHead === null ? null : originHead.replace(/^origin\//, '')],
    item: env.ALYDASH_WORK_ITEM,
    start: env.ALYDASH_RUN_START,
    since: started.at,
  });
  const branch = head.branch;
  // ALYDAS-1049. Once a watch has opened, `watch-pr --push` alone moves the
  // branch on origin: a push here would start its checks again for a board
  // commit, or carry past the watch what it refuses. The pull request is
  // looked for at origin's commit, which is the one it holds. The rule is
  // each branch's this step would push, not only the one checked out. What was
  // committed on one beside its board is pushed under a name of its own, never
  // over a branch that is there.
  const aside = [];
  const lostAside = [];
  for (const one of [head, ...also]) {
    if (one.onOrigin !== true || !(watchedBranch(ledgersIn(worktree), one.branch) || (one !== head && (await watchedElsewhere(local, one.branch))))) continue;
    const theirs = `refs/remotes/origin/${one.branch}`;
    const files = (await local(['diff', '--name-only', `${theirs}...${one.from}`])) ?? '';
    if (files.split('\n').some((file) => file !== '' && !/(?:^|\/)boards\/[^/]+$/.test(file))) {
      const tip = await local(['rev-parse', '--verify', '--quiet', `${one.from}^{commit}`]);
      const plain = `${one.branch}-unpushed`;
      const there = await local(['rev-parse', '--verify', '--quiet', `refs/remotes/origin/${plain}`]);
      let name = there === tip ? plain : null;
      let why = '';
      for (const next of name !== null ? [] : [...(there === null ? [plain] : []), `${plain}-${String(tip).slice(0, 7)}`]) {
        const pushed = await toOrigin(['push', '--quiet', 'origin', `${tip}:refs/heads/${next}`]);
        if (pushed.ok) {
          name = next;
          break;
        }
        why = refusedWhy(pushed.err);
      }
      const said = name === null ? keptNowhere(one.branch, why) : keptAside(one.branch, name);
      (name === null ? lostAside : aside).push(said);
      const run = watchedRun(ledgersIn(worktree), one.branch);
      if (run !== null) await logOnRun(run, said, { worktree, env: { ...env, ...(session === '' ? {} : { CLAUDE_CODE_SESSION_ID: session }) } });
    }
    Object.assign(one, { from: theirs, ahead: 0 });
  }
  lines.push(...aside, ...lostAside);
  // The run's last word names it, before whatever else that is.
  const lastWord = (reply) => {
    const words = [...lostAside, ...aside, ...(reply === null ? [] : [reply])];
    return words.length === 0 ? null : [...words.join(' ')].slice(0, REPLY_LINE_MAX).join('');
  };

  const held = heldPhase(ledgersIn(worktree)) !== null;
  let state = named ? readJson(join(dataDir, 'sessions', `${session}.json`)) : null;
  // Gate 6 residuals. A Stop pressed after the session's last hook, on a run
  // carry did not carry on (it asks only before a resume), was heard by
  // nothing. So the desk is asked once more, as carry asks it (`askDesk`, with
  // its bounded retry), about a run still open there and at no hold: a stop is
  // marked as carry marks it, so the run is not failed, and the run is closed as
  // a stopped run is, after the push. A desk that cannot be reached leaves it
  // to the files, as before.
  const open = named && !held && state?.sessionId === session && typeof state.run === 'string' && state.stopped !== true && state.ended !== true && state.capped !== true;
  const asking = open ? await entryOf(dataDir, state, worktree, null, pinnedDesk(env)) : null;
  const heardStop = asking !== null && (await askDesk(asking, state)) === 'stop';
  if (heardStop) {
    markStopped(dataDir, session, state);
    state = readJson(join(dataDir, 'sessions', `${session}.json`));
  }
  const facts = {
    branch,
    ahead: head.ahead,
    onOrigin: head.onOrigin,
    headOld: head.old ?? 0,
    also,
    held,
    // A stop the session's hook heard, or carry at its ask: on the state it
    // kept, or on the end record.
    stopped: (state?.sessionId === session && state.stopped === true) || (named && endRecordOf(dataDir, session)?.stopped === true),
    gaveUpReply: named ? gaveUpReplyOf(dataDir, session) : null,
    lastReply: named ? transcriptReplyOf(dataDir, session, env) : null,
  };
  // F1. Each branch with commits origin lacks, HEAD's first, under its own
  // name, never forced; then GitHub is asked about every branch the run has
  // on origin, so a run whose HEAD moved off its branch is still found.
  const refused = [];
  for (const one of wrapUpPlan({ ...facts, pullRequest: false }).pushes) {
    const pushed = await toOrigin(['push', '--quiet', 'origin', `${one.from}:refs/heads/${one.branch}`]);
    if (pushed.ok) continue;
    refused.push(one.branch);
    const why = refusedWhy(pushed.err);
    if (why !== '') lines.push(`${GIT_REFUSED}${why}`);
  }
  const delivered = (one) => one.onOrigin === true || (Number.isInteger(one.ahead) && one.ahead > 0 && !refused.includes(one.branch));
  // F8d. Only the run's branches: HEAD's when it is the run's (or, with no
  // start known, as before), and each other one of the run's on origin.
  // Third pass (G1): a branch whose push was refused is never asked about,
  // so it is never the source of the address. And a pull request counts only
  // when its head is the branch's tip as it stands after the push.
  const asked = [...(head.runs && !refused.includes(branch) ? [branch] : []), ...also.filter((one) => delivered(one) && !refused.includes(one.branch)).map((one) => one.branch)].filter(
    (one, at, all) => all.indexOf(one) === at,
  );
  const fromOf = new Map([[branch, head.from ?? 'HEAD'], ...also.map((one) => [one.branch, one.from])]);
  const { pullRequest, url: prUrl, unsaid } = await pullRequestFor(worktree, asked, env, { since: started.at, tipOf: (one) => local(['rev-parse', '--verify', '--quiet', `${fromOf.get(one) ?? `refs/heads/${one}`}^{commit}`]) });
  if (unsaid) lines.push(FIELDS_MISSING);
  const plan = wrapUpPlan({ ...facts, pullRequest, ...(refused.length > 0 ? { pushFailed: refused } : {}) });
  if (plan.close && named) {
    try {
      const start = runStartOf(env);
      if (heardStop || facts.stopped) {
        // F3 of the fix pass after Gate 8. A stopped run is told the git facts
        // of after the push too: its last beat, ended, with what origin now
        // has. A stop this step heard ends the run with it; a stop heard
        // before (the hook's, or carry's) already ended it with the facts of
        // before the push, and the desk takes a beat for a run already ended
        // (acknowledged, its ending kept, the facts written).
        const told = await closeRun({ dataDir, session, worktree, start, reply: lastWord(null), desk: pinnedDesk(env), afterStop: true, prUrl });
        if (told !== null && heardStop) lines.push(endedThere("The run was stopped on the desk after the session's last hook", 'this step', told.status));
        else if (told !== null) lines.push(toldThere(told.status));
      } else {
        // F4: with the pull request's address, when gh found one.
        const closed = await closeRun({ dataDir, session, worktree, start, reply: lastWord(plan.reply), desk: pinnedDesk(env), prUrl });
        if (closed !== null) lines.push(endedThere("The session's run was still open on the desk", 'this step', closed.status));
      }
    } catch (error) {
      lines.push(`This step could not end the session's run on the desk: ${errorText(error)}`);
    }
  }
  return { code: lostAside.length > 0 ? 1 : plan.code, lines: [...lines, plan.line] };
}

// ALYDAS-786, S4 (786 c3, a second way). The session's last reply, read off
// its transcript once the session is over, cut as a Stop's is (replyLine), or
// null: prompts off, the laptop not told what is sent (the hook's own gate),
// or no transcript found or read. Claude Code keeps a session's transcript at
// <config dir>/projects/<the folder's name>/<session>.jsonl, the config dir
// CLAUDE_CONFIG_DIR or ~/.claude; the folder's name is not worked out here but
// looked for, the session's id being its own.
export function transcriptReplyOf(dataDir, session, env = process.env) {
  if (!sendsPrompt(env) || !SESSION_ID.test(session)) return null;
  if (!(Number(readJson(join(dataDir, 'told.json'))?.sends) >= SENDS_VERSION)) return null;
  const home = String(env.HOME ?? '').trim();
  const config = String(env.CLAUDE_CONFIG_DIR ?? '').trim() || (home === '' ? '' : join(home, '.claude'));
  if (config === '' || !isAbsolute(config)) return null;
  const projects = join(config, 'projects');
  let folders;
  try {
    folders = readdirSync(projects);
  } catch {
    return null;
  }
  for (const folder of folders) {
    const file = join(projects, folder, `${session}.jsonl`);
    if (!existsSync(file)) continue;
    try {
      return replyLine(lastReplyText(file));
    } catch {
      return null;
    }
  }
  return null;
}

// F1 of the fix pass after Gate 8. The run's branches, as the run's last step
// reads them out of its checkout (it starts on one branch or detached; any
// other local branch is one the session made). `head` is where HEAD's commits go
// (`branchFor`), `also` each other branch of the run: a branch of the
// session's own with commits origin lacks, or on origin with commits its
// default lacks, pushed from itself under its own name; and the commits a
// default branch holds (main, master, origin's default) that
// nothing else carries, under the made name, never to that branch. Counts
// leave out what the session's own branches carry, so a detached HEAD at a
// branch's tip pushes that branch once.
//
// F8d, the second fix pass. With `since` (the run's start, `runStartedAt`), a
// branch is the run's only when what it would push or stands for holds a
// commit origin's default lacks committed at or after the start
// (`sinceTheStart`): a branch the session only checked out to read, or a
// contributor's that `gh pr checkout` fetched, holds none. HEAD's entry then
// reads as nothing to push and nothing on origin (`runs: false`), and `also`
// keeps only the run's. With no start known (`since` null), HEAD's entry is
// as before and `also` is empty: HEAD's commits are never lost, and nothing
// else is pushed. Branch names are read in full (`lstrip=2`, never `short`,
// which says `heads/v1` for a branch that is also a tag).
async function runBranches(local, { defaults, item, start, since = null }) {
  const named = (current) => branchFor({ current, defaults, item, start });
  const made = named(null);
  const head = named(headBranchOf(await local(['symbolic-ref', '-q', 'HEAD'])));
  const listed = await local(['for-each-ref', '--format=%(refname:lstrip=2)', 'refs/heads']);
  const names = (listed ?? '').split('\n').map((name) => name.trim()).filter((name) => name !== '');
  const own = names.filter((name) => named(name) === name);
  const ownRefs = own.map((name) => `refs/heads/${name}`);
  const count = async (ref, not = []) => {
    const text = await local(['rev-list', '--count', ref, '--not', '--remotes=origin', ...not]);
    return text !== null && /^\d+$/.test(text) ? Number(text) : 0;
  };
  const onOrigin = async (name) => (await local(['rev-parse', '--verify', '--quiet', `refs/remotes/origin/${name}`])) !== null;
  // Origin's default branches as this checkout knows them.
  const bases = await basesOf(local, defaults);
  const theRuns = (ref, not = []) => (since === null ? Promise.resolve(true) : sinceTheStart(local, ref, [...(bases.length > 0 ? bases : ['--remotes=origin']), ...not], since));
  // The made name's commits: HEAD's when it is detached or on a default
  // branch, else a default branch's own; the first that has any.
  let madeFrom = null;
  for (const from of [...(head === made ? ['HEAD'] : []), ...names.filter((name) => !own.includes(name)).map((name) => `refs/heads/${name}`)]) {
    const ahead = await count(from, ownRefs);
    if (ahead > 0) {
      madeFrom = { branch: made, from, ahead, onOrigin: await onOrigin(made), runs: await theRuns(from, ownRefs) };
      break;
    }
  }
  // Third pass (G3): what HEAD held that origin lacks, kept as `old` when the
  // rule did not count it, so the line can say it was not pushed.
  const nothing = (branch, old = 0) => ({ branch, from: 'HEAD', ahead: 0, onOrigin: false, runs: false, old });
  let headEntry =
    head === made
      ? (madeFrom ?? { branch: made, from: 'HEAD', ahead: 0, onOrigin: await onOrigin(made), runs: await theRuns('HEAD', ownRefs) })
      : { branch: head, from: 'HEAD', ahead: await count('HEAD'), onOrigin: await onOrigin(head), runs: await theRuns('HEAD') };
  if (!headEntry.runs) headEntry = nothing(headEntry.branch, headEntry.ahead);
  if (since === null) {
    // No start known: HEAD's as before, asked about as before, and nothing else.
    return { head: { ...(head === made ? (madeFrom ?? headEntry) : headEntry), runs: true }, also: [] };
  }
  const also = [];
  for (const name of own.filter((one) => one !== head)) {
    if (!(await theRuns(`refs/heads/${name}`))) continue;
    const ahead = await count(`refs/heads/${name}`);
    const there = await onOrigin(name);
    const runs = there && bases.length > 0 && Number(await local(['rev-list', '--count', `refs/remotes/origin/${name}`, '--not', ...bases])) > 0;
    if (ahead > 0 || runs) also.push({ branch: name, from: `refs/heads/${name}`, ahead, onOrigin: there, runs: true });
  }
  if (head !== made && madeFrom !== null && madeFrom.runs) also.push(madeFrom);
  return { head: headEntry, also };
}

// The branch `git symbolic-ref -q HEAD` names (`refs/heads/<name>`), in full,
// or null when HEAD is detached.
function headBranchOf(ref) {
  return typeof ref === 'string' && ref.startsWith('refs/heads/') && ref.length > 'refs/heads/'.length ? ref.slice('refs/heads/'.length) : null;
}

// Origin's default branches as a checkout knows them: each of `defaults`,
// main and master that origin has, as `refs/remotes/origin/<name>`.
async function basesOf(local, defaults) {
  const bases = [];
  for (const name of [...new Set([...defaults.filter((one) => typeof one === 'string' && one !== ''), 'main', 'master'])]) {
    if ((await local(['rev-parse', '--verify', '--quiet', `refs/remotes/origin/${name}`])) !== null) bases.push(`refs/remotes/origin/${name}`);
  }
  return bases;
}

// ---------------------------------------------------------------------------
// F8d, the second fix pass after Gate 8. Which branches and which pull
// requests are the run's, for the run's last step, carry and the laptop
// worker alike.
//
// The run's start, in milliseconds, and where it was read:
//   'state'     the session's own state file (`sessions/<session>.json`,
//               `startedAt`, which the hook stamps at the session's first
//               SessionStart and keeps across a resume). The end record holds
//               no start (only when its Stop came), so it is not read.
//   'checkout'  else the oldest entry of HEAD's reflog in the checkout: the
//               machine's worktree or the laptop's (the worker's
//               `worktree add`), made before the
//               session began, so nothing the session made is older.
// Null, with `from` null, when neither exists (no state, no reflog).
export const START_UNKNOWN = "The run's start time could not be read, so only HEAD's branch is pushed and only an open pull request counts.";
export const CARRY_START_UNKNOWN = "The run's start time could not be read, so GitHub is not asked for a pull request and the session is resumed.";
async function runStartedAt(local, { dataDir = null, session = null } = {}) {
  if (typeof dataDir === 'string' && typeof session === 'string' && SESSION_ID.test(session)) {
    const state = readJson(join(dataDir, 'sessions', `${session}.json`));
    if (state !== null && state.sessionId === session && Number.isFinite(state.startedAt) && state.startedAt > 0) return { at: state.startedAt, from: 'state' };
  }
  const listed = await local(['reflog', 'show', '--date=unix', '--format=%gd', 'HEAD']);
  const oldest = (listed ?? '').split('\n').map((line) => line.trim()).filter((line) => line !== '').at(-1) ?? '';
  const found = /^HEAD@\{(\d+)\}$/.exec(oldest);
  return found !== null && Number(found[1]) > 0 ? { at: Number(found[1]) * 1000, from: 'checkout' } : { at: null, from: null };
}

// Whole seconds, as git and GitHub stamp their times.
const inSeconds = (ms) => Math.floor(ms / 1000);

// Whether `ref` holds a commit that none of `not` holds whose committer date
// is at or after `since`. Read off every such commit's date, never with
// `--since`, which stops walking at the first older commit.
async function sinceTheStart(local, ref, not, since) {
  const dates = await local(['log', '--format=%ct', ref, '--not', ...not]);
  return (dates ?? '').split('\n').some((line) => /^\d+$/.test(line.trim()) && Number(line.trim()) >= inSeconds(since));
}

// Whether GitHub has a pull request that counts for any of `branches`, asked
// of gh one branch at a time (`gh pr list --head <branch> --state all`, with
// each one's state, when it was made, its head commit and whether it is from
// another repository). A pull request counts when all of these hold:
//   - it is OPEN, or was made at or after `since` (F8d: a session that opened
//     its own and merged it); with `since` null, only OPEN;
//   - it is from this repository (`isCrossRepository` false), not a fork's
//     pull request that only shares the branch's name (third pass, G2);
//   - its head (`headRefOid`) is the branch's tip as `tipOf(branch)` reads it,
//     so it holds the run's work (third pass, G1): not a branch whose push
//     was refused, nor one with commits the session did not push.
// A pull request whose answer lacks either field (an older gh) does not
// count, and `unsaid` is true so the caller can say so. Answers true with the
// first that counts and its address (F4), false when every branch was
// answered with none that counts, and null when none counted and gh could
// not answer for one. Shared by the run's last step, carry (F2) and the
// laptop worker (F4), each with its own `tipOf`.
export async function pullRequestFor(worktree, branches, env = process.env, { since = null, tipOf = null } = {}) {
  const ghEnv = { ...env, GH_PROMPT_DISABLED: '1' };
  const inTime = (one) => {
    if (one.state === 'OPEN') return true;
    const made = typeof one.createdAt === 'string' ? Date.parse(one.createdAt) : Number.NaN;
    return Number.isFinite(since) && Number.isFinite(made) && inSeconds(made) >= inSeconds(since);
  };
  let unknown = false;
  let unsaid = false;
  for (const branch of branches) {
    const asked = await ran('gh', ['pr', 'list', '--head', branch, '--state', 'all', '--json', 'number,url,state,createdAt,headRefOid,isCrossRepository', '--limit', '30'], {
      cwd: worktree,
      env: ghEnv,
      timeout: 30_000,
    });
    let found = null;
    if (asked.ok) {
      try {
        const list = JSON.parse(asked.out);
        if (Array.isArray(list)) found = list.filter((one) => one !== null && typeof one === 'object');
      } catch {}
    }
    if (found === null) {
      unknown = true;
      continue;
    }
    const tip = typeof tipOf === 'function' ? await Promise.resolve(tipOf(branch)).catch(() => null) : null;
    const holdsTheWork = (one) => {
      if (typeof one.headRefOid !== 'string' || typeof one.isCrossRepository !== 'boolean') {
        unsaid = true;
        return false;
      }
      return one.isCrossRepository === false && typeof tip === 'string' && tip !== '' && one.headRefOid === tip;
    };
    const counts = (one) => inTime(one) && holdsTheWork(one);
    const counted = found.find((one) => one.state === 'OPEN' && counts(one)) ?? found.find(counts);
    if (counted !== undefined) return { pullRequest: true, url: typeof counted.url === 'string' ? counted.url : null, unsaid };
  }
  return { pullRequest: unknown ? null : false, url: null, unsaid };
}
export const FIELDS_MISSING = "GitHub's answer did not say whose branch a pull request is from or which commit it holds, so it was not counted.";

// The session's own branch, as carry (F2) and the laptop worker (F4) ask
// GitHub about it: the branch HEAD is on, or null when HEAD is detached or on
// a default branch (main, master, origin's default), which no
// pull request of the session's is from. Only HEAD: on the laptop the
// worktree shares every branch of the person's repository.
async function sessionBranchOf(worktree) {
  const current = await git(worktree, ['symbolic-ref', '-q', 'HEAD'], 5_000);
  const name = current.ok ? headBranchOf(current.out) : null;
  return name !== null && branchFor({ current: name, defaults: await defaultsOf(worktree) }) === name ? name : null;
}

async function defaultsOf(worktree) {
  const originHead = await git(worktree, ['symbolic-ref', '--short', '-q', 'refs/remotes/origin/HEAD'], 5_000);
  return [originHead.ok && originHead.out !== '' ? originHead.out.replace(/^origin\//, '') : null];
}

// F8d. The session's pull request, as carry and the laptop worker look for it:
// on the session's own branch (`sessionBranchOf`) only when that branch is the
// run's (a commit since the start that origin's default lacks), and only one
// that counts (`pullRequestFor`). `start` is what `runStartedAt` read. With no
// start known, carry does not ask (`ask: 'open'` is the worker's: only an open
// pull request on the branch counts), and the answer says `start.at` null.
export async function sessionPullRequest(worktree, env, { dataDir = null, session = null, unknownStart = 'open' } = {}) {
  const local = async (args) => {
    const said = await git(worktree, args, 30_000);
    return said.ok ? said.out : null;
  };
  const start = await runStartedAt(local, { dataDir, session });
  const branch = await sessionBranchOf(worktree);
  if (start.at === null && unknownStart === 'skip') return { start, branch, pullRequest: null, url: null };
  if (branch === null) return { start, branch, pullRequest: false, url: null };
  if (start.at !== null) {
    const bases = await basesOf(local, await defaultsOf(worktree));
    if (!(await sinceTheStart(local, `refs/heads/${branch}`, bases.length > 0 ? bases : ['--remotes=origin'], start.at))) return { start, branch, pullRequest: false, url: null };
  }
  // Third pass (G1): the local tip as it stands, so commits the session did
  // not push mean its pull request does not hold its work.
  const tipOf = (one) => local(['rev-parse', '--verify', '--quiet', `refs/heads/${one}^{commit}`]);
  return { start, branch, ...(await pullRequestFor(worktree, [branch], env, { since: start.at, tipOf })) };
}

// The address of the session's pull request, or null: none that counts, no
// branch of the run's, or gh missing or unable to answer.
async function sessionPullRequestUrl(worktree, env, { dataDir = null, session = null } = {}) {
  return typeof worktree === 'string' ? (await sessionPullRequest(worktree, env, { dataDir, session })).url : null;
}

// ---------------------------------------------------------------------------
// The worker.

function logLine(files, line) {
  try {
    appendFileSync(files.log, `${new Date().toISOString()} ${String(line).split('\n')[0].slice(0, 300)}\n`, { mode: 0o600 });
  } catch {}
}

const errorText = (error) => (error instanceof Error ? error.message : 'unknown error');

// ALYDAS-780, S8. Claude Code for a start, as the laptop worker launches it
// and as a sandbox machine does: one prompt, as the session `session`, in
// `worktree`, with `env` and nothing else, in a process group of its own,
// what it prints appended to `log`. Answers the child once it runs, with a
// promise of its exit code, or no child and the error when it could not be
// started. ALYDAS-1029: on `model` when one is given (a machine's).
async function spawnSession({ prompt, session, worktree, env, log, model = null }) {
  const out = openSync(log, 'a', 0o600);
  let child;
  try {
    child = spawn('claude', claudeArgs(prompt, session, model), { cwd: worktree, env, detached: true, stdio: ['ignore', out, out] });
  } finally {
    closeSync(out);
  }
  const exited = new Promise((resolve) => child.once('exit', (code) => resolve(code)));
  const error = await new Promise((resolve) => {
    child.once('spawn', () => resolve(null));
    child.once('error', (failed) => resolve(failed));
  });
  return error === null ? { child, exited, error: null } : { child: null, exited: null, error };
}

// The ended beat of a start whose session never ran. No hook wrote a state
// for it, so the beat is made here, for the session the start was given.
function unlaunchedBeat(id, session) {
  const body = diedBeat({ sessionId: session, run: runName(session, Date.now()), last: null }, null, id);
  return body === null ? null : { ...body, session };
}

// ALYDAS-1065. What that beat says of a start whose images could not be had:
// about its item, so its page offers to start again there, and with its one
// step failed, so the page reads Failed with the reply under it. With neither
// the desk reads a run that finished and draws no reply at all.
const STOPPED_FETCHING = 'The laptop runner stopped before this start had its images, so the agent was not started. Start again: its images are still picked.';
function notFetched(item, why) {
  return {
    ...(typeof item === 'string' && item !== '' ? { workItem: item } : {}),
    statusLine: 'Not started',
    reply: why,
    ledger: { phases: [{ n: 1, name: 'Fetch the images', status: 'failed' }] },
  };
}

// A worktree beside the repository at origin's default branch, detached: the
// session makes its own branch.
async function makeWorktree(root, path, stale = () => {}) {
  const fetched = await git(root, ['fetch', '--quiet', 'origin']);
  if (!fetched.ok) stale(fetched.err.split('\n')[0]);
  const head = await git(root, ['symbolic-ref', '--short', 'refs/remotes/origin/HEAD'], 5_000);
  let base = head.ok && head.out !== '' ? head.out : null;
  for (const candidate of base === null ? ['origin/main', 'origin/master'] : []) {
    if ((await git(root, ['rev-parse', '--verify', '--quiet', candidate], 5_000)).ok) {
      base = candidate;
      break;
    }
  }
  if (base === null) throw new Error("origin's default branch could not be found");
  const made = await git(root, ['worktree', 'add', '--detach', '--quiet', path, base]);
  if (!made.ok) throw new Error(`git worktree add failed: ${made.err.split('\n')[0]}`);
}

// Gate 8 fix (G8C-5). A start's worktree a worker began and never finished
// setting up: taken off the repository's list, and the folder removed. Only
// ever a path `worktreePath` named for that start.
async function clearWorktree(root, path) {
  await git(root, ['worktree', 'remove', '--force', '--force', path]);
  rmSync(path, { recursive: true, force: true });
  await git(root, ['worktree', 'prune']);
}

// The desk's answer to an acknowledgement: its status and its JSON body, both
// null when it did not answer.
async function acknowledge(entry, startId, began) {
  try {
    const reply = await postJson(`${entry.desk}${CLAIMED_PATH}`, { start: startId, ref: began.ref, session: began.session }, { token: entry.token });
    return { status: reply.status, json: reply.json ?? null };
  } catch {
    return { status: null, json: null };
  }
}

async function work(jobFile, nonce) {
  const job = readJson(jobFile);
  if (job === null || job.nonce !== nonce) return;
  const files = filesOf(job.dataDir, job.repo);
  ensurePrivateDir(files.logs);
  const credentials = join(job.dataDir, CREDENTIALS_FILE);
  const ours = () => readJson(jobFile)?.nonce === nonce;
  const seenOf = () => readJson(files.starts) ?? {};
  const file = (id, began) => writePrivateJson(files.starts, { ...seenOf(), [id]: began });
  // Forgotten, so the start is begun when the desk hands it again.
  const forget = (id) => {
    const { [id]: _dropped, ...rest } = seenOf();
    writePrivateJson(files.starts, rest);
  };

  // ALYDAS-511 (design D5). How long from the claim an acknowledgement the
  // desk did not answer is tried again. A suite shortens it.
  const knob = Number(process.env.ALYDASH_RUNNER_ACK_WINDOW_MS);
  const ackWindow = Number.isFinite(knob) && knob > 0 ? knob : ACK_WINDOW_MS;

  // ALYDAS-711. Said once: the names the person's opt-in listed and may not add.
  const refused = refusedEnv(process.env);
  if (refused.length > 0) logLine(files, `ALYDASH_RUNNER_ENV may not add ${refused.join(', ')}: the worker sets who a session reports as`);

  // The live entry for this repository on the job's desk, read fresh each time.
  const entryNow = () => {
    const entry = pickCredential(job.dataDir, job.repo, { desk: job.desk });
    return isLive(entry) && holdsRunnerScope(entry) ? entry : null;
  };

  // Every tick: leave when the job is no longer ours, stop each session this
  // repository's workers began whose run has ended, and (S7) wait at the hold
  // of each that ended at one. One tick at a time, so nothing is begun twice.
  //
  // ALYDAS-1110. `mayEnd` are the processes this worker may signal: those it
  // started and has looked at since, those /proc says are the same, and those
  // the session's own watcher is watching. Where there is no /proc, a pid
  // filed by a worker before this one could be another program's by now.
  const mayEnd = new Set();
  //
  // A resumed session is a carry's child: the carry is filed, the session is
  // what is watched, and ending it ends the carry (it asks the desk first).
  const watchedPid = (began) => {
    const watch = readJson(join(job.dataDir, 'sessions', `${began.session}.watch.json`));
    return watch !== null && isStillThere(watch.pid, watch.started) && isAlive(watch.watcher) ? watch.pid : null;
  };
  let leaving = false;
  let ticking = false;
  const tick = setInterval(async () => {
    if (!ours()) {
      leaving = true;
      clearInterval(tick);
      process.exit(0);
    }
    if (ticking) return;
    ticking = true;
    try {
      for (const [id, began] of Object.entries(seenOf())) {
        if (!began || !Number.isInteger(began.pid) || began.done) continue;
        const who = identityOf(began.pid, began.started, { seen: mayEnd.has(began.pid) });
        if (who === 'gone' || who === 'other') {
          const group = who === 'gone' && (mayEnd.has(began.pid) || sinceStart(began.started));
          mayEnd.delete(began.pid);
          await afterSession(id, began, { group });
          continue;
        }
        if (who === 'same' || watchedPid(began) === began.pid) mayEnd.add(began.pid);
        if (!runEnded(readJson(join(job.dataDir, 'sessions', `${began.session}.json`)))) continue;
        const pid = mayEnd.has(began.pid) ? began.pid : began.carried ? watchedPid(began) : null;
        file(id, { ...began, done: true });
        if (pid === null) {
          logLine(files, `the run of ${id} ended on the desk, and process ${began.pid} was left alone: this worker did not start it, and cannot tell that it is the session's`);
          continue;
        }
        try {
          process.kill(-pid, 'SIGTERM');
        } catch {
          try {
            process.kill(pid, 'SIGTERM');
          } catch {}
        }
        logLine(files, `stopped the session for ${id}: its run ended on the desk`);
      }
    } finally {
      ticking = false;
    }
  }, RUNNER_TICK_MS);

  // S7. A session's process ended (or the `carry` that waited for it). What
  // it left running in its process group, a hold it ran in the background
  // among them, ends with it: the hold is resumable, on the Ask it recorded.
  // If its run waits on a hold, a `carry` waits there and resumes the session;
  // else the start is done.
  //
  // Gate 8 fix (G8C-4, W7). One `carry` a held session, for as long as it
  // runs: it waits at every hold the session reaches, a send-back's next one
  // among them. A carry that ended filed how (`--outcome`, with its pid): a
  // stop, an Ask that expired, its time up, or no hold left, and nothing
  // follows it. One that filed nothing died at the hold (a reboot, a kill),
  // and while the hold is still open it is started again, once in this
  // worker's life, so an answer given later still resumes the session.
  const revived = new Set();
  const outcomeFile = (id) => join(files.logs, `${id}.carry.json`);
  //
  // ALYDAS-1110. `group` is false when the number may be a stranger's
  // by now: the pid is another process's, or it was filed before the machine
  // last started. The group of that number is then left alone.
  async function afterSession(id, began, { group = true } = {}) {
    try {
      if (group) process.kill(-began.pid, 'SIGTERM');
    } catch {}
    const known = typeof began.worktree === 'string' && typeof began.session === 'string';
    const held = known ? heldPhase(ledgersIn(began.worktree)) : null;
    // ALYDAS-752, S2. With nothing held, the end record the session's hook
    // left says whether it is carried on: by a `carry`, started as at a hold,
    // with the same outcome file and the same one revival.
    const why = known && held === null ? carryOnReason(endRecordOf(job.dataDir, began.session), { held: false }) : null;
    if (held === null && why !== 'resume') {
      // A carry that died before it could say it gave up: said here.
      await endDiedSession(id, began, why === 'gave-up' ? GAVE_UP : null);
      if (known && SESSION_ID.test(began.session)) rmSync(lastFileOf(job.dataDir, began.session), { force: true });
      file(id, { ...began, done: true });
      logLine(files, `the session for ${id} ended`);
      return;
    }
    const wait = held === null ? 'carry-on' : `wait at the hold on phase ${held.n}`;
    if (began.carried) {
      const said = readJson(outcomeFile(id));
      if (said !== null && said.pid === began.pid) {
        file(id, { ...began, done: true });
        logLine(files, `the session for ${id} ended, and the ${wait} ended (${String(said.ended)})`);
        return;
      }
      if (revived.has(id)) {
        file(id, { ...began, done: true });
        logLine(files, `the ${wait} for ${id} died again, so it is not started again`);
        return;
      }
      revived.add(id);
      logLine(files, `the ${wait} for ${id} ended with no outcome filed, so it is started again`);
    }
    rmSync(outcomeFile(id), { force: true });
    const out = openSync(join(files.logs, `${id}.log`), 'a', 0o600);
    let child;
    try {
      child = spawn(process.execPath, [fileURLToPath(import.meta.url), 'carry', began.worktree, began.session, '--outcome', outcomeFile(id)], {
        cwd: began.worktree,
        env: claudeEnv(process.env, { credentials, desk: job.desk, start: { id, item: began.item ?? '', budgetUsd: began.budgetUsd ?? null } }),
        detached: true,
        stdio: ['ignore', out, out],
      });
    } finally {
      closeSync(out);
    }
    const spawned = await new Promise((resolve) => {
      child.once('spawn', () => resolve(true));
      child.once('error', () => resolve(false));
    });
    if (!spawned) {
      logLine(files, held === null ? `could not carry on the session for ${id}` : `could not wait at the hold on phase ${held.n} for ${id}`);
      return;
    }
    child.unref();
    mayEnd.add(child.pid);
    file(id, { ...began, pid: child.pid, started: startedOf(child.pid), carried: held === null ? 'carry-on' : heldKey(held) });
    logLine(
      files,
      held === null
        ? `the session for ${id} ended with a command of its own still running, so session ${began.session} is carried on`
        : `waiting at the hold on phase ${held.n} for ${id}, to resume session ${began.session}`,
    );
  }

  // ALYDAS-523 (design D3). The ended beat a session that exited with no
  // SessionEnd never sent. Each step in its own try: whatever fails, the
  // start is still done.
  //
  // ALYDAS-752, S2. The beat is `closeRun`'s, which `carry` sends too;
  // `reply` is the give-up line when that is why the run is closed here.
  async function endDiedSession(id, began, reply = null) {
    if (typeof began.session !== 'string' || !SESSION_ID.test(began.session)) return;
    try {
      // F4 of the fix pass after Gate 8: with the address of the session's
      // pull request, when gh on this laptop knows one.
      const prUrl = () => sessionPullRequestUrl(began.worktree, process.env, { dataDir: job.dataDir, session: began.session });
      const closed = await closeRun({ dataDir: job.dataDir, session: began.session, worktree: began.worktree, start: id, reply, repo: job.repo, desk: job.desk, prUrl });
      if (closed === null) return;
      logLine(files, `the session for ${id} exited with no SessionEnd, so the runner sent its ended beat (${closed.status === null ? 'it did not reach the desk' : closed.status})`);
    } catch (error) {
      logLine(files, `could not end the session for ${id} on the desk: ${errorText(error)}`);
    }
  }

  while (!leaving && ours()) {
    clearOldImages(job.dataDir, seenOf());
    const entry = entryNow();
    if (entry === null) {
      logLine(files, 'no live connection with claim:RunStart for this repository; the runner stopped');
      break;
    }
    // Gate 8 fix (G8C-5): a start filed with no session was never begun, and
    // is begun when the desk hands it back. ALYDAS-511: one filed with its
    // session and no process was not launched (a worker stopped between the
    // acknowledgement and the launch), and is settled now. A launched session
    // was acknowledged before it was launched, so nothing is sent for it again.
    for (const [id, began] of Object.entries(seenOf())) {
      if (!began || typeof began.session !== 'string') continue;
      if (waitsToLaunch(began)) await settle(entry, id, began);
      else if (lostAtLaunch(began)) {
        // ALYDAS-734. Launched or not, it is not launched again: a second
        // claude under the one session id is worse than a start left alone.
        const { launching: _was, ...rest } = began;
        file(id, { ...rest, done: true });
        logLine(files, `${id} was launched by a worker that stopped before it filed the session's process, so it is not launched again`);
      }
    }
    const asked = Date.now();
    let reply = null;
    try {
      reply = await postJson(`${entry.desk}${CLAIM_PATH}`, { wait: CLAIM_HOLD_S, images: true }, { token: entry.token, timeoutMs: CLAIM_TIMEOUT_MS });
    } catch (error) {
      logLine(files, `the claim did not reach the desk: ${errorText(error)}`);
      await sleep(CLAIM_BACKOFF_MS);
      continue;
    }
    if (claimEnds(reply)) {
      logLine(files, `the desk refused the claim (${reply.status}): ${typeof reply.json?.error === 'string' ? reply.json.error : 'no reason given'}`);
      break;
    }
    const taken = reply.status === 200 ? startOf(reply.json) : null;
    if (taken !== null) await take(entry, taken);
    else if (reply.status !== 204) logLine(files, `the desk answered the claim ${reply.status}`);
    const spent = Date.now() - asked;
    if (taken === null && spent < CLAIM_MIN_MS) await sleep(CLAIM_MIN_MS - spent);
  }
  clearInterval(tick);
  if (ours()) rmSync(jobFile, { force: true });

  // ALYDAS-511 (design D5). Filed with its session, worktree and prompt, and
  // no process: acknowledged or being acknowledged, never launched.
  function waitsToLaunch(began) {
    return (
      !began.done && typeof began.session === 'string' && !Number.isInteger(began.pid) && typeof began.prompt === 'string' && typeof began.worktree === 'string'
    );
  }

  // ALYDAS-734. Filed as being launched, and no process filed after it: the
  // worker that launched it was stopped or killed around the spawn, so
  // whether claude runs for it is not known here.
  function lostAtLaunch(began) {
    return !began.done && began.launching === true && !Number.isInteger(began.pid);
  }

  // The start is acknowledged, and what the desk answers decides (lib
  // ackOutcome): launch on a 200 that says acknowledged; a 409 clears the
  // worktree and drops the start (`forget`), so the desk can hand it again
  // (ruled on the desk, Ask ef2b7572); no answer or a 5xx is tried again
  // until the window from the claim is over; then, and for any other answer,
  // the start is dropped the same way, its entry and worktree gone. The
  // connection (`entry`) is read once, by the caller, for the whole of this.
  //
  // ALYDAS-734. A start found with its window already over (filed by a worker
  // that stopped, picked up by one started later) is never launched: nobody
  // is waiting on a session that old. It is still acknowledged, once, since
  // the answer says how the desk reads it. A 200 that late is a start the
  // desk already took the acknowledgement of, so it reads as started with
  // nothing behind it: the session it was told of is ended there. Any other
  // answer is a start that went back to the queue, and is only dropped.
  async function settle(entry, id, began) {
    const late = Date.now() >= began.at + ackWindow;
    let status;
    let outcome;
    for (;;) {
      const reply = await acknowledge(entry, id, began);
      status = reply.status;
      outcome = ackOutcome(status, reply.json);
      if (outcome !== 'retry' || Date.now() + ACK_RETRY_MS >= began.at + ackWindow) break;
      await sleep(ACK_RETRY_MS);
      if (!ours()) return;
    }
    if (outcome === 'launch' && !late) return launch(entry, id, { ...began, acked: true, ackStatus: status });
    // A start with images may be late for the time they took: it says so.
    if (outcome === 'launch') await endUnlaunched(id, began.session, began.images === undefined ? null : notFetched(began.item, STOPPED_FETCHING));
    await clearWorktree(job.root, worktreePath(job.root, id));
    clearImages(job.dataDir, id);
    forget(id);
    if (late) {
      logLine(files, `dropped ${id}: its acknowledgement window ended before it was launched, so nothing was launched`);
      return;
    }
    if (outcome === 'refused') {
      logLine(files, `dropped ${id}: the desk refused its acknowledgement, so the start is no longer this runner's, and nothing was launched`);
      return;
    }
    const why =
      outcome === 'retry'
        ? `did not take its acknowledgement within ${Math.round(ackWindow / 1000)} s of the claim`
        : status === 200
          ? 'answered its acknowledgement 200 without saying it was acknowledged'
          : `answered its acknowledgement ${status}`;
    logLine(files, `dropped ${id}: the desk ${why}, so nothing was launched`);
  }

  // Claude Code, for a start the desk took the acknowledgement of. The prompt
  // is filed only until here. ALYDAS-734: from here until its process is
  // filed the start is filed as being launched, with no prompt, so a worker
  // that finds it so (this one died in between) does not take it for one that
  // waits to launch, and launch the session a second time.
  //
  // ALYDAS-1065, S4. Before that, the start's images are fetched, while it is
  // still filed as one that waits to launch: a worker stopped among them
  // leaves a start the next one settles, and fetches for again. One that
  // cannot be had ends the start, which says which and why, and no session.
  async function launch(entry, id, began) {
    const { prompt: told, images, ...rest } = began;
    let prompt = told;
    if (images !== undefined) {
      const got = await fetchImages({ desk: entry.desk, token: entry.token, start: id, images, dataDir: job.dataDir });
      if (!got.ok) {
        logLine(files, `did not begin ${id}: ${got.why}`);
        await endUnlaunched(id, began.session, notFetched(began.item, got.why));
        await clearWorktree(job.root, worktreePath(job.root, id));
        file(id, { ...rest, done: true });
        return;
      }
      prompt = withImages(told, got.paths);
    }
    file(id, { ...rest, launching: true });
    const { child, error } = await spawnSession({
      prompt,
      session: began.session,
      worktree: began.worktree,
      env: claudeEnv(process.env, { credentials, desk: entry.desk, start: { id, item: began.item ?? '', budgetUsd: began.budgetUsd ?? null } }),
      log: join(files.logs, `${id}.log`),
    });
    if (child === null) {
      logLine(files, `could not start claude for ${id}: ${errorText(error)}`);
      // The desk reads the start as started, and no session will report.
      await endUnlaunched(id, began.session);
      await clearWorktree(job.root, worktreePath(job.root, id));
      file(id, { ...rest, done: true });
      return;
    }
    child.unref();
    mayEnd.add(child.pid);
    file(id, { ...rest, pid: child.pid, started: startedOf(child.pid) });
    logLine(files, `began ${id} as session ${began.session} in ${began.worktree}`);
  }

  // A start acknowledged whose claude could not be launched. No hook wrote a
  // state for it, so the ended beat is made here, for the session the
  // acknowledgement named, with what there is to say of it (`said`).
  async function endUnlaunched(id, session, said = null) {
    try {
      const beat = unlaunchedBeat(id, session);
      const body = beat === null || said === null ? beat : { ...beat, ...said };
      const entry = pickCredential(job.dataDir, job.repo, { desk: job.desk });
      if (body === null || !isLive(entry) || !sendsHeartbeat(entry)) return;
      const send = (one) => postJson(`${entry.desk}${HEARTBEAT_PATH}`, one, { token: entry.token }).catch(() => null);
      const first = await send(body);
      // A desk that will not link the item still hears why, as the hook's beats do.
      const bare = itemRetry(body, first);
      const reply = bare === null ? first : await send(bare);
      logLine(files, `${id} was acknowledged and never launched, so the runner sent its ended beat (${reply === null ? 'it did not reach the desk' : reply.status})`);
    } catch (error) {
      logLine(files, `could not end ${id} on the desk: ${errorText(error)}`);
    }
  }

  async function take(entry, taken) {
    const seen = seenOf();
    // Gate 8 fix (G8C-5, W3). Filed with no session: a worker stopped or
    // killed while it set this start up, before it was acknowledged. It was
    // never begun, so it is begun now, in place of any worktree half made
    // for it.
    const unbegun = !firstDelivery(seen, taken.id) && typeof seen[taken.id]?.session !== 'string';
    if (!firstDelivery(seen, taken.id) && !unbegun) {
      // Delivered again before it was launched: settled as the loop does. Its
      // images are the ones handed over now, since each hand-over's key ends
      // the one before it.
      if (waitsToLaunch(seen[taken.id])) {
        const { images: _was, ...filed } = seen[taken.id];
        const again = { ...filed, ...(taken.images === undefined ? {} : { images: taken.images }) };
        file(taken.id, again);
        return settle(entry, taken.id, again);
      }
      // Delivered again after it was launched, or once it was done: the desk
      // took its acknowledgement before the launch, so there is nothing to say.
      return;
    }
    // ALYDAS-127, S7 (Ask 79e3e335). A held session is resumed in place, by
    // `carry`, so the desk queues no resume; a row of another kind is left.
    if (taken.kind !== 'start') {
      logLine(files, `left ${taken.id}: this runner does not resume a session yet`);
      return;
    }
    // Filed before anything runs, so a second delivery while this one is
    // being set up begins nothing. `at` is the claim, which the window runs from.
    const at = Date.now();
    file(taken.id, { session: null, ref: null, pid: null, acked: false, at });
    if (unbegun) logLine(files, `${taken.id} was filed but never begun (the worker stopped while setting it up), so it is begun now`);
    let path;
    try {
      path = worktreePath(job.root, taken.id);
      if (unbegun && existsSync(path)) await clearWorktree(job.root, path);
      if (existsSync(path)) throw new Error(`${path} is there already`);
      await makeWorktree(job.root, path, (why) => logLine(files, `origin could not be fetched for ${taken.id}, so it begins from what was fetched before: ${why}`)).catch(async (error) => {
        await clearWorktree(job.root, path);
        throw error;
      });
    } catch (error) {
      logLine(files, `could not make the worktree for ${taken.id}: ${errorText(error)}`);
      forget(taken.id);
      return;
    }
    // The session is named before it runs, so the acknowledgement can name it.
    const session = randomUUID();
    const began = { session, ref: `session-${session}`, pid: null, worktree: path, item: taken.item, budgetUsd: taken.budgetUsd, prompt: taken.prompt, ...(taken.images === undefined ? {} : { images: taken.images }), acked: false, at };
    file(taken.id, began);
    await settle(entry, taken.id, began);
  }
}

// ---------------------------------------------------------------------------
// ALYDAS-780, S8. What a sandbox machine runs: `runner.mjs sandbox`, one start
// and then the machine shuts itself down. The rules are lib/sandbox.mjs's;
// here are the processes, the network, the clock and the files.

function sandboxFiles(dataDir) {
  const dir = join(dataDir, 'sandbox');
  return { dir, state: join(dir, 'state.json'), logs: join(dir, 'logs'), bin: join(dir, 'bin') };
}

// The hour of GitHub access, asked of the desk with the run's token out of
// the credential store: `{ token }`, or `{ token: null, why }` with a
// sentence that repeats nothing the desk answered. Never kept anywhere.
// A desk that is busy (a 5xx, a 429) or cannot be reached is asked
// GIT_TOKEN_TRIES times; a refusal is final at once.
async function hourOfGitHub(env) {
  const dataDir = dataDirOf(env);
  const desk = pinnedDesk(env);
  const start = runStartOf(env);
  if (dataDir === null || desk === null || start === null) return { token: null, why: 'this is not a sandbox run: its desk, its start or its token is not named.' };
  const bare = (one) => String(one ?? '').replace(/\/+$/, '');
  const entry = readCredentials(dataDir).entries.find((one) => bare(one.desk) === bare(desk) && isLive(one)) ?? null;
  if (entry === null) return { token: null, why: "this machine holds no live token of its run's." };
  let answer = null;
  for (let tries = 1; tries <= GIT_TOKEN_TRIES; tries += 1) {
    answer = await postJson(`${desk}${GIT_TOKEN_PATH}`, { start }, { token: entry.token, timeoutMs: 30_000 }).catch(() => null);
    if (answer !== null && answer.status < 500 && answer.status !== 429) break;
    if (tries < GIT_TOKEN_TRIES) await sleep(gitTokenRetryMs(env));
  }
  if (answer === null) return { token: null, why: 'the desk could not be reached for GitHub access.' };
  if (answer.status !== 200) return { token: null, why: `the desk gave no GitHub access (it answered ${answer.status}).` };
  const lines = credentialLines(answer.json?.token);
  return lines === null ? { token: null, why: 'the desk answered with no GitHub access that could be read.' } : { token: answer.json.token, lines };
}

// `runner.mjs git-credential <scope> <get|store|erase>`: git's credential
// helper on a sandbox machine. git runs it each time it needs to sign in to
// the clone's host, and it asks the desk each time: the answer goes to git on
// stdout in git's own format, and to nothing else.
async function gitCredential(scope, operation) {
  let input = '';
  for await (const chunk of process.stdin) input += chunk;
  if (operation !== 'get') return 0;
  if (!credentialWanted(operation, input, String(scope ?? ''))) return 1;
  const got = await hourOfGitHub(process.env);
  if (got.token === null) {
    process.stderr.write(`${HELPER_SAYS}${got.why}\n`);
    return 1;
  }
  await new Promise((resolve) => process.stdout.write(got.lines, resolve));
  return 0;
}

// `runner.mjs gh <the real gh> <its arguments>`: what the `gh` first on a
// sandbox session's PATH runs. gh reads no git credential helper, so it is
// handed the hour's token in its own environment, asked of the desk for this
// one call. ALYDAS-1049: unless this call was handed one already. The desk
// gives a run 60 an hour, and a watch makes hundreds of calls, so the watch
// asks once (`gh auth token`, which prints the one it is handed) and hands it
// on in the environment of each call, never in a file.
async function gh(real, args) {
  // ALYDAS-1049. A machine's token can merge; a run never does.
  if (mergesPullRequest(args)) {
    process.stderr.write(`${HELPER_SAYS}${NEVER_MERGES}\n`);
    return 1;
  }
  const handed = String(process.env.GH_TOKEN ?? '').trim();
  const got = credentialLines(handed) === null ? await hourOfGitHub(process.env) : { token: handed };
  if (got.token === null) {
    process.stderr.write(`${HELPER_SAYS}${got.why}\n`);
    return 1;
  }
  return await new Promise((resolve) => {
    const child = spawn(real, args, { env: { ...process.env, GH_TOKEN: got.token }, stdio: 'inherit' });
    child.once('error', () => resolve(127));
    child.once('exit', (code) => resolve(code ?? 1));
  });
}

// The first `gh` on PATH that is not the plugin's own.
function realGh(path, shims) {
  for (const dir of foldersOf(path)) {
    if (dir === shims) continue;
    try {
      accessSync(join(dir, 'gh'), constants.X_OK);
      return join(dir, 'gh');
    } catch {}
  }
  return null;
}

// What the desk says of the hold the run waits at (lib/sandbox.mjs
// bootDecision's `hold`), read as the pipeline's own `hold` reads it.
async function holdOnDesk(worktree, pickup) {
  const ledgers = ledgersIn(worktree);
  const held = heldPhase(ledgers);
  if (held === null) return 'none';
  const phase = ledgers.find((one) => one.run?.slug === held.slug)?.run?.phases?.find((one) => one?.n === held.n) ?? null;
  const ask = typeof phase?.hold?.ask === 'string' ? phase.hold.ask : '';
  if (ask === '') return 'waiting';
  const query = new URLSearchParams({ id: ask, run: held.slug }).toString();
  const answer = await getJson(`${pickup.desk}/api/asks?${query}`, { token: pickup.token }).catch(() => null);
  const said = answer !== null && answer.status === 200 ? answer.json?.ask?.answer : null;
  if (typeof said !== 'string' || said === '') return 'waiting';
  // An Ask that ran out is a stop (the pipeline's EXPIRED_ANSWER).
  return said === 'expired' ? 'stopped' : 'answered';
}

export async function sandbox({ env = process.env, gaveUp = false } = {}) {
  const say = (line) => process.stdout.write(`${String(line)}\n`);
  const pickup = pickupOf(env);
  // The unit gave up on the command: marked before anything else, so a boot
  // after this one launches nothing even when this one gets no further.
  let marker = null;
  try {
    const dir = sandboxFiles(pluginDataDir(env)).dir;
    marker = join(dir, 'gave-up');
    if (gaveUp) {
      ensurePrivateDir(dir);
      writeFileSync(marker, `${new Date().toISOString()}\n`, { mode: 0o600 });
    }
  } catch {}
  // What the unit's environment held, for the session's. Then this process,
  // and everything it runs but the session, lets go of the pickup's answer
  // and the Claude sign-in.
  const base = { ...env };
  // And of any GitHub token the unit held, which `gh` would use past its hour.
  for (const name of [PICKED_UP, PICKUP_FAILED, 'GH_TOKEN', ...SANDBOX_SESSION_ENV]) delete process.env[name];

  // `why` is said with it: the line a person reads on the machine's console.
  const shutDown = async (why) => {
    const command = shutdownCommand(env, process.platform);
    if (command === null) {
      say('This is not a sandbox machine, so nothing is shut down.');
      return 0;
    }
    say(`Shutting the machine down: ${why}.`);
    const asked = await ran(command[0], command.slice(1), { env: process.env, timeout: 60_000 });
    if (!asked.ok) say('The shutdown could not be asked for, so the machine stays up until the desk stops or deletes it.');
    return 0;
  };

  if (!pickup.ok) {
    say(`This machine has no run to do: ${pickup.why}`);
    return await shutDown('it has no run to do');
  }

  const dataDir = pluginDataDir(env);
  const files = sandboxFiles(dataDir);
  for (const dir of [files.dir, files.logs, files.bin]) ensurePrivateDir(dir);
  // The run's token, in the one store a session reads it from. A later boot
  // is handed a new one, which replaces the last.
  saveCredential(dataDir, { desk: pickup.desk, appId: pickup.app.id, appName: pickup.app.name, repo: pickup.repository, token: pickup.token, expiresAt: pickup.expiresAt, scopes: [...RUN_TOKEN_SCOPES] });
  const credentials = join(dataDir, CREDENTIALS_FILE);
  // What the credential helper and the plugin's gh read, in every git and gh
  // this process runs.
  process.env.ALYDASH_CREDENTIALS = credentials;
  process.env.ALYDASH_URL = pickup.desk;
  process.env.ALYDASH_WORK_ITEM = pickup.start.item;
  const self = fileURLToPath(import.meta.url);
  const real = realGh(env.PATH, files.bin);
  if (real === null) rmSync(join(files.bin, 'gh'), { force: true });
  else {
    writeFileSync(join(files.bin, 'gh'), ghShim({ node: process.execPath, script: pathToFileURL(self).href, path: self, real }), { mode: 0o700 });
    chmodSync(join(files.bin, 'gh'), 0o700);
  }
  process.env.PATH = pathWith(files.bin, env.PATH);
  const sessionEnv = sandboxEnv(base, { credentials, desk: pickup.desk, start: pickup.start, shims: files.bin });

  // Gate 8 (correctness 12). The desk's done takes the run's token away as
  // it deletes the machine. So a 401 that follows a done the desk did not
  // answer (it took longer than this waited, or the connection went) says
  // that done was taken, and is said so.
  const told = async (path, what) => {
    let last = 'it could not be reached';
    let unanswered = false;
    for (let tries = 1; tries <= DONE_TRIES; tries += 1) {
      const answer = await postJson(`${pickup.desk}${path}`, { start: pickup.start.id }, { token: pickup.token, timeoutMs: DONE_TIMEOUT_MS }).catch(() => null);
      if (answer !== null && answer.status >= 200 && answer.status < 300) {
        say(`The desk was told ${what} (${answer.status}).`);
        return true;
      }
      if (answer !== null && answer.status === 401 && unanswered && path === DONE_PATH) {
        say(`The desk no longer takes the run's token (401) after a ${what} it did not answer: it takes the token away once it has ${what}, so ${what} is read as taken.`);
        return true;
      }
      if (answer === null) unanswered = true;
      last = answer === null ? 'it could not be reached' : `the last answered ${answer.status}`;
      if (tries < DONE_TRIES) await sleep(DONE_RETRY_MS);
    }
    say(`The desk did not take ${what} in ${DONE_TRIES} tries (${last}), so the machine shuts down regardless and the desk's own pass finds it.`);
    return false;
  };

  let state = null;
  // ALYDAS-1029, S2. The model the session runs on (lib/sandbox.mjs
  // machineModel), and the environment it is spawned with, which names it.
  const runModel = () => machineModel({ start: pickup.start, state });
  const runEnv = () => withRunModel(sessionEnv, runModel());
  // The pipeline's `log --commit` for a pause or a resume, in the run's checkout.
  const machineLog = (args) => ran('python3', args, { cwd: state.worktree, env: { ...runEnv(), CLAUDE_CODE_SESSION_ID: state.session }, timeout: 180_000 });
  const write = (next) => {
    state = { ...next, at: Date.now() };
    writePrivateJson(files.state, state);
  };

  // Gate 8 (security F9). The run the machine opens for its start before the
  // repository's setup runs, which may take 45 minutes: the desk holds an
  // item for a machine that has shown no run for 15, and past that a new
  // press deleted a machine that was working. The beat names the start, so
  // the run joins it, and the desk holds the item as it does for any live
  // run. It is the hook's own beat path and body, sent by the command since
  // no session is there yet. Its name is filed first, so a boot after a crash
  // beats the same run. It is ended once the session's own run is on the
  // desk, or with the reason when the start fails before that.
  const setupOpen = () => typeof state?.setup?.run === 'string' && state.setup.ended !== true;
  const setupBeat = (more = {}) => postJson(`${pickup.desk}${HEARTBEAT_PATH}`, { run: state.setup.run, agent: AGENT, statusLine: SETTING_UP, branch: null, start: pickup.start.id, ...more }, { token: pickup.token }).then((answer) => answer.status, () => null);
  const endSetup = async (reply = null) => {
    const status = await setupBeat({ ended: true, ...(reply === null ? {} : { reply }) });
    write({ ...state, setup: { ...state.setup, ended: true } });
    return status;
  };
  // Whether the session's hook has had the desk's answer to a beat: it files
  // its state only then, and the record of a turn's end after that. (A
  // session that ended at a hold ends its own run and takes its state away;
  // the record stays, and the pipeline's run is the one still open.)
  const sessionReported = () =>
    Number.isFinite(readJson(join(dataDir, 'sessions', `${state.session}.json`))?.lastBeatAt) || existsSync(join(dataDir, 'sessions', `${state.session}.last.json`));

  // ALYDAS-806. The machine says each step as it begins, and a step that
  // failed with its last line. One try and a few seconds: what is said here
  // never fails, holds up or decides the run, and a desk that did not take
  // it is a line on the console.
  let stepNow = null;
  const stepWaits = stepTimeoutMs(env);
  const step = async (name, { at = new Date(), failed = false, line = null } = {}) => {
    if (!failed) stepNow = name;
    const body = stepBody({ start: pickup.start.id, step: name, at, failed, line });
    const answer = await postJson(`${pickup.desk}${STEP_PATH}`, body, { token: pickup.token, timeoutMs: stepWaits }).catch(() => null);
    if (answer === null || answer.status < 200 || answer.status >= 300) {
      say(`The desk was not told the machine ${failed ? 'failed at' : 'began'} ${name} (${answer === null ? 'it could not be reached' : `it answered ${answer.status}`}). The run goes on.`);
    }
  };
  // The step going on failed: said before the done, which takes the token.
  const stepFailed = async (said) => {
    if (stepNow === null) return;
    await step(stepNow, { failed: true, line: stepLine(said, [pickup.token, ...SANDBOX_SESSION_ENV.map((name) => base[name])]) });
    stepNow = null;
  };

  // The start is over without a session to say so: a run that ended with the
  // reason, then done, then the shutdown.
  const fail = async (reason, session = null, said = reason) => {
    const why = withoutTokens(String(reason), pickup.token).slice(0, 280);
    say(why);
    await stepFailed(said);
    const body = setupOpen() ? null : unlaunchedBeat(pickup.start.id, session ?? randomUUID());
    // The run the machine opened for the setup is the one that says why.
    if (setupOpen()) say(endedThere('The start has no session', 'the machine', await endSetup(why)));
    if (body !== null) {
      const answer = await postJson(`${pickup.desk}${HEARTBEAT_PATH}`, { ...body, reply: why }, { token: pickup.token }).catch(() => null);
      say(endedThere('The start has no session', 'the machine', answer === null ? null : answer.status));
    }
    if (state !== null) write({ ...state, ended: 'failed' });
    await told(DONE_PATH, 'done');
    return await shutDown('the start failed');
  };

  // The session ended before it finished a turn (see where it is called).
  // The run is ended with the reason: the session's own run when its first
  // hook opened one, else one made for the start, as `fail` makes it. What
  // was committed, if anything was, is pushed all the same, so nothing is
  // lost with the machine. Then done, and the shutdown.
  const failSession = async (code) => {
    let tail = '';
    try {
      tail = readFileSync(join(files.logs, 'session.log'), 'utf8').slice(-4_000);
    } catch {}
    // Tokens out before the cut, so a cut never leaves half of one.
    for (const name of SANDBOX_SESSION_ENV) tail = withoutSecrets(tail, base[name]);
    const why = withoutTokens(sessionDied(code, withoutTokens(tail, pickup.token)), pickup.token).slice(0, 280);
    say(why);
    await stepFailed(tail.trim() === '' ? why : tail);
    // The session's own run, when it opened one, is the one that says why:
    // the machine's is ended first, while that one is still open.
    if (setupOpen() && sessionReported()) await endSetup();
    const closed = await closeRun({ dataDir, session: state.session, worktree: state.worktree, start: pickup.start.id, reply: why, desk: pickup.desk }).catch(() => null);
    if (closed !== null) say(endedThere("The session's run was still open on the desk", 'the machine', closed.status));
    else if (setupOpen()) say(endedThere('The session opened no run on the desk', 'the machine', await endSetup(why)));
    else {
      const body = unlaunchedBeat(pickup.start.id, state.session);
      const answer = body === null ? null : await postJson(`${pickup.desk}${HEARTBEAT_PATH}`, { ...body, reply: why }, { token: pickup.token }).catch(() => null);
      say(endedThere('The session opened no run on the desk', 'the machine', answer === null ? null : answer.status));
    }
    const wrapped = await wrapUp({ worktree: state.worktree, session: state.session, env: process.env }).catch(() => null);
    for (const line of wrapped?.lines ?? ['What the session committed, if anything, could not be pushed.']) say(line);
    write({ ...state, ended: 'failed' });
    await told(DONE_PATH, 'done');
    return await shutDown('the start failed');
  };

  // Gate 8 (desk D-1). The hold at `held` could not be pushed at a boot after
  // a pause for that: the run is ended with `why`. The run that says it is
  // the pipeline's (`heldRunEnd`), the one the item opens and the page reads
  // the start's ending on, whose session's own run ended at the hold. Then
  // what was committed is pushed when origin takes it, the state is filed
  // failed, the desk is told done (which deletes the machine), and the
  // machine shuts down.
  // Ruling b: the push first, so a refusal (`lost`) is said on the run too.
  const endNotPushed = async (held, events) => {
    const wrapped = await wrapUp({ worktree: state.worktree, session: state.session, env: process.env }).catch(() => null);
    for (const line of wrapped?.lines ?? ['What the session committed, if anything, could not be pushed.']) say(line);
    const lines = wrapped?.lines ?? [];
    const refusal = lines.find((line) => line.startsWith(GIT_REFUSED));
    const lost = wrapped === null ? '' : refusal !== undefined ? refusal.slice(GIT_REFUSED.length) : lines.some((line) => line.includes('could not be pushed, so its commits are only on this machine')) ? '' : null;
    const why = withoutTokens(holdNotPushedReply(held.n, events, lost), pickup.token);
    say(why);
    const answer = await postJson(`${pickup.desk}${HEARTBEAT_PATH}`, heldRunEnd(held, pickup.start.id, why), { token: pickup.token }).catch(() => null);
    say(endedThere(`The run of phase ${held.n}'s hold was still open on the desk`, 'the machine', answer === null ? null : answer.status));
    const { paused: _paused, ...rest } = state;
    write({ ...rest, ended: 'failed' });
    await told(DONE_PATH, 'done');
    return await shutDown('its hold could not be pushed');
  };

  // ALYDAS-780, after the first real machine (2 December 2026). A session
  // on claude 2.1.333 does not exit when its turn ends at a hold: its
  // process lives for as long as the background `hold` it ran, which is
  // until a person answers, so the wait on its exit never ended and the
  // machine never began its own wait. While a session's process (`child`,
  // in a process group of its own, `exited` the promise of its exit) is
  // alive, this looks for it at a hold with its turn over (lib/sandbox.mjs
  // turnOverAtHold, which says how that is read), seen so for
  // HOLD_SETTLE_MS, and then ends its process group, the `hold` with it:
  // SIGTERM, and SIGKILL when that has not ended it in HOLD_END_GRACE_MS.
  // Answers, once the process is gone, whether the machine ended it.
  // Round 2: one function, for the session the machine launched and for
  // each one carry resumes (`runResumed` below), which stays the same way
  // at its next hold.
  //
  // After the second real machine (3 December 2026), when the turn did not
  // end for 21 minutes after the question. A session still in a turn is
  // ended the same way once its question has been seen open on the desk for
  // HOLD_OPEN_MS (lib/sandbox.mjs holdLook, which says what "open" is and
  // where the time is counted from), and the line printed says which of the
  // two it was. And every WATCH_SAYS_MS the machine prints what it sees of
  // the session (lib/sandbox.mjs watchSays), with a phase held and with
  // none: the seconds since the session's last hook are read off the time
  // its state file was last written, which the hook does at every event.
  const endedAtItsHold = async (child, exited) => {
    let gone = false;
    const left = exited.then(() => {
      gone = true;
    });
    const times = { settleMs: HOLD_SETTLE_MS, openMs: holdOpenMs(env) };
    const saysEvery = watchSaysMs(env);
    let said = Date.now();
    let seen = null;
    while (!gone) {
      const ledgers = ledgersIn(state.worktree);
      // ALYDAS-1049. A session whose watch is waiting is ended as one at a hold is.
      const watched = heldPhase(ledgers) === null ? watchToKeep(ledgers, headBranchOf((await git(state.worktree, ['symbolic-ref', '-q', 'HEAD'], 5_000)).out)) : null;
      const held = heldPhase(ledgers) ?? watched;
      const phase = held === null ? null : (ledgers.find((one) => one.run?.slug === held.slug)?.run?.phases?.find((one) => one?.n === held.n) ?? null);
      const ask = watched !== null ? watched.ask : typeof phase?.hold?.ask === 'string' ? phase.hold.ask : '';
      const stateFile = join(dataDir, 'sessions', `${state.session}.json`);
      const turn = { record: endRecordOf(dataDir, state.session), state: readJson(stateFile), session: state.session };
      const now = Date.now();
      if (now - said >= saysEvery) {
        said = now;
        let hookAgoS = null;
        try {
          hookAgoS = Math.max(0, (now - statSync(stateFile).mtimeMs) / 1000);
        } catch {}
        say(watchSays({ held, asked: ask !== '', turnEnded: turnEnded(turn), hookAgoS }));
      }
      seen = holdLook(seen, { held, ask, turnOver: turnOverAtHold({ held, ...turn }), now }, times);
      if (seen.end !== null) {
        say(watched !== null ? `The run waits on the checks of pull request #${watched.pr}, so the machine ends the session and watches them itself.` : endsAtHoldSays(seen.end, { n: held.n, openMs: times.openMs }));
        for (const signal of ['SIGTERM', 'SIGKILL']) {
          try {
            process.kill(-child.pid, signal);
          } catch {}
          await Promise.race([left, sleep(HOLD_END_GRACE_MS)]);
          if (gone) break;
        }
        await left;
        return true;
      }
      await Promise.race([left, sleep(HOLD_LOOK_MS)]);
    }
    return false;
  };
  // Round 2. How carry runs a session it resumes on this machine: as carry
  // runs it (`claude`, its output on the command's own), but in a process
  // group of its own, so that it can be ended at its next hold with the
  // `hold` it left running, and watched as the launched session is. What it
  // left running goes with it when it ends by itself too, as it does for
  // the launched session. Answers as carry's own `foreground` does.
  const runResumed = async (args, { cwd, env: resumedEnv }) => {
    const child = spawn('claude', args, { cwd, env: resumedEnv, detached: true, stdio: ['ignore', 'inherit', 'inherit'] });
    const exited = new Promise((resolve) => {
      child.once('error', () => resolve(null));
      child.once('exit', (code) => resolve(code));
    });
    if (Number.isInteger(child.pid)) await endedAtItsHold(child, exited);
    const code = await exited;
    try {
      if (Number.isInteger(child.pid)) process.kill(-child.pid, 'SIGTERM');
    } catch {}
    return { code, cut: false };
  };

  let fileText = null;
  let unread = false;
  try {
    fileText = existsSync(files.state) ? readFileSync(files.state, 'utf8') : null;
  } catch {
    unread = true;
  }
  const read = unread ? { kind: 'corrupt' } : stateOf(fileText);
  const launchedBefore = read.kind === 'ok' && STEPS.indexOf(read.state.step) >= STEPS.indexOf('launching') && read.state.start === pickup.start.id;

  // No process of the run's session may still be at work when its session is
  // resumed or its run is wrapped up: the one this command launched (filed
  // in its state) and the one the session's hook filed for its watcher (a
  // session resumed here). Each by its pid and the instant it started, so a
  // pid given to another process since is not waited for.
  const sessionGone = async (of) => {
    const watch = readJson(join(dataDir, 'sessions', `${of.session}.watch.json`));
    const filed = [
      { pid: of.pid, started: of.started },
      { pid: watch?.pid, started: watch?.started },
    ].filter((one) => Number.isInteger(one.pid) && one.pid > 0 && one.pid !== process.pid && sinceStart(one.started));
    let said = false;
    for (;;) {
      let alive = null;
      for (const one of filed) {
        if (isStillThere(one.pid, one.started)) alive = one;
      }
      if (alive === null) return;
      if (!said) say(`Process ${alive.pid}, this run's session is still at work, so nothing is launched, resumed or wrapped up until it is gone.`);
      said = true;
      await sleep(1_000);
    }
  };

  const gaveUpBefore = marker !== null && existsSync(marker);
  // Given up: the run is ended with the reason, what there is is pushed, the
  // desk is told done, and the machine shuts down whatever came of each.
  const giveUp = async () => {
    try {
      const reason = gaveUpReason();
      say(reason);
      const known = read.kind === 'ok' && read.state.start === pickup.start.id ? read.state : null;
      if (known !== null) state = known;
      const ran = known !== null && STEPS.indexOf(known.step) >= STEPS.indexOf('launching');
      if (ran) {
        // A session still at work is ended: nothing is left to look after it.
        const watch = readJson(join(dataDir, 'sessions', `${known.session}.watch.json`));
        const filed = [known, watch].filter((one) => Number.isInteger(one?.pid) && one.pid > 0 && one.pid !== process.pid);
        for (const signal of ['SIGTERM', 'SIGKILL']) {
          let alive = false;
          for (const one of filed) {
            // Only what /proc says is the one filed (ALYDAS-1110).
            if (identityOf(one.pid, one.started) !== 'same') continue;
            alive = true;
            for (const target of [-one.pid, one.pid]) {
              try {
                process.kill(target, signal);
              } catch {}
            }
          }
          if (!alive) break;
          await sleep(2_000);
        }
      }
      if (ran && setupOpen() && sessionReported()) await endSetup();
      const closed = ran ? await closeRun({ dataDir, session: known.session, worktree: known.worktree, start: pickup.start.id, reply: reason, desk: pickup.desk }).catch(() => null) : null;
      if (closed !== null) say(endedThere("The session's run was still open on the desk", 'the machine', closed.status));
      else if (setupOpen()) say(endedThere('The start has no run of a session open on this machine', 'the machine', await endSetup(reason)));
      else {
        const body = unlaunchedBeat(pickup.start.id, randomUUID());
        const answer = await postJson(`${pickup.desk}${HEARTBEAT_PATH}`, { ...body, reply: reason }, { token: pickup.token }).catch(() => null);
        say(endedThere('The start has no run open on this machine', 'the machine', answer === null ? null : answer.status));
      }
      if (ran && existsSync(known.worktree)) {
        const wrapped = await wrapUp({ worktree: known.worktree, session: known.session, env: process.env }).catch(() => null);
        for (const line of wrapped?.lines ?? ['What the session committed could not be pushed.']) say(line);
      }
      if ((await told(DONE_PATH, 'done')) && state !== null) write({ ...state, ended: 'failed' });
    } catch (error) {
      say(`Giving up did not get to its end: ${errorText(error)}`);
    }
    return await shutDown('the runner gave up');
  };
  if (bootDecision({ pickup, state: read, hold: null, gaveUp: gaveUp || gaveUpBefore }).act === 'gave-up') return await giveUp();

  // No sign-in, no session: not a crash to be tried again. The run is ended
  // for it, with the run's token, and the machine shuts down once.
  if (!signedIn(base)) return await fail(NO_SIGN_IN);

  let hold = null;
  if (launchedBefore) {
    await sessionGone(read.state);
    hold = await holdOnDesk(read.state.worktree, pickup);
  }
  const decision = bootDecision({ pickup, state: read, hold });
  if (decision.act === 'fail') return await fail(decision.says);
  if (read.kind === 'ok') state = read.state;

  if (decision.act === 'first-boot' || decision.act === 'set-up') {
    const clone = join(String(env.HOME ?? ''), 'alydash-sandbox', pickup.repository.split('/')[1]);
    if (state === null) {
      // First boot began before this command could say so: its own time.
      let began = null;
      try {
        began = beganOf(readFileSync(String(env.ALYDASH_SANDBOX_BEGAN_FILE ?? BEGAN_FILE), 'utf8'));
      } catch {}
      await step('installing', { at: began ?? new Date() });
      write({ v: 1, start: pickup.start.id, repository: pickup.repository, clone, worktree: worktreePath(clone, pickup.start.id), session: randomUUID(), item: pickup.start.item, budgetUsd: pickup.start.budgetUsd, skill: pickup.skill, model: machineModel({ start: pickup.start, state: null }), step: 'new' });
    }
    // ALYDAS-1065, S5. The start's images, before anything longer is begun:
    // fetched at every boot that is still setting up, since the key is that
    // boot's and the prompt names the files.
    let prompt = pickup.start.prompt;
    if (pickup.start.images !== undefined) {
      await step('fetching-images');
      const got = await fetchImages({ desk: pickup.desk, token: pickup.token, start: pickup.start.id, images: pickup.start.images, dataDir });
      if (!got.ok) return await fail(got.why, state.session);
      prompt = withImages(prompt, got.paths);
      say(`Fetched ${got.paths.length} ${got.paths.length === 1 ? 'image' : 'images'}.`);
    }
    try {
      if (state.step === 'new') {
        await step('cloning');
        // No token is in the address, an argument or a file: git asks the
        // helper, and no other helper of the machine's is asked or told.
        rmSync(state.clone, { recursive: true, force: true });
        mkdirSync(dirname(state.clone), { recursive: true });
        const url = cloneUrlOf(pickup.repository);
        const gitEnv = { ...process.env, GIT_TERMINAL_PROMPT: '0' };
        const asked = await ran('git', ['ls-remote', '--get-url', url], { env: gitEnv, timeout: 10_000 });
        const scope = credentialScope(asked.ok ? asked.out : url) ?? credentialScope(url);
        const helper = `!"${process.execPath}" "${self}" git-credential ${scope}`;
        const cloned = await ran('git', ['-c', 'credential.helper=', '-c', `credential.${scope}.helper=${helper}`, 'clone', '--quiet', url, state.clone], { env: gitEnv, timeout: 30 * 60_000 });
        if (!cloned.ok) return await fail(cloneFailed(cloned.err), state.session, cloned.err);
        for (const [name, value] of [['credential.helper', ''], [`credential.${scope}.helper`, helper], ['user.name', GIT_IDENTITY.name], ['user.email', GIT_IDENTITY.email]]) {
          const set = await git(state.clone, ['config', '--local', name, value], 5_000);
          if (!set.ok) throw new Error("git would not take the clone's configuration.");
        }
        write({ ...state, step: 'cloned' });
        say(`Cloned ${pickup.repository}.`);
      }
      if (state.step === 'cloned') {
        await step('setting-up');
        // A worktree a boot before this one began and did not finish.
        if (existsSync(state.worktree)) await clearWorktree(state.clone, state.worktree);
        await makeWorktree(state.clone, state.worktree);
        const script = join(state.worktree, 'scripts', 'sandbox-setup.sh');
        if (existsSync(script)) {
          if (state.setup === undefined) write({ ...state, setup: { run: runName(state.session, Date.now()) } });
          if (setupOpen()) {
            const status = await setupBeat();
            say(status !== null && status >= 200 && status < 300 ? `The desk was told the machine is setting the repository up (${status}).` : `The desk could not be told the machine is setting the repository up (${status === null ? 'it could not be reached' : `it answered ${status}`}); the setup runs all the same.`);
          }
          say("Running the repository's scripts/sandbox-setup.sh.");
          const log = join(files.logs, 'setup.log');
          const out = openSync(log, 'a', 0o600);
          let code = null;
          let late = false;
          const limit = setupLimitMs(env);
          try {
            code = await new Promise((resolve) => {
              // In a group of its own, so what it started is stopped with it.
              const child = spawn('bash', [script], { cwd: state.worktree, env: process.env, detached: true, stdio: ['ignore', out, out] });
              const timer = setTimeout(() => {
                late = true;
                for (const target of [-child.pid, child.pid]) {
                  try {
                    process.kill(target, 'SIGKILL');
                  } catch {}
                }
              }, limit);
              child.once('error', () => {
                clearTimeout(timer);
                resolve(null);
              });
              child.once('exit', (exit) => {
                clearTimeout(timer);
                resolve(exit);
              });
            });
          } finally {
            closeSync(out);
          }
          if (late) return await fail(setupTimedOut(limit), state.session);
          if (code !== 0) {
            const whole = readFileSync(log, 'utf8');
            return await fail(setupFailed(code, whole.slice(-4_000)), state.session, whole.slice(-4_000));
          }
        }
        write({ ...state, step: 'ready' });
      }
    } catch (error) {
      return await fail(`The machine could not make the run's checkout: ${errorText(error)}`, state.session);
    }
    // One session, for the one start. Filed as being launched before it is,
    // so a restart never launches a second.
    write({ ...state, step: 'launching' });
    await step('session-started');
    const { child, exited, error } = await spawnSession({ prompt, session: state.session, worktree: state.worktree, env: runEnv(), log: join(files.logs, 'session.log'), model: runModel() });
    if (child === null) return await fail(`Claude Code could not be started on the machine: ${errorText(error)}`, state.session);
    write({ ...state, step: 'launched', pid: child.pid, started: startedOf(child.pid) });
    say(`Began ${pickup.start.id} as session ${state.session} in ${state.worktree}.`);
    // The machine's own run for the setup is ended as soon as the session's
    // run is on the desk, and not before: the start always has a run open.
    let over = false;
    const handedOn = (async () => {
      while (setupOpen() && !over) {
        if (sessionReported()) await endSetup();
        else await sleep(500);
      }
    })();
    // ALYDAS-780, after the first real machine (2 December 2026). And it is
    // ended when its turn is over at a hold and its process stays
    // (`endedAtItsHold`, above). Everything after its exit runs as it does
    // for a session that ended at a hold by itself.
    const atHold = endedAtItsHold(child, exited);
    const code = await exited;
    over = true;
    await handedOn;
    const endedAtHold = await atHold;
    // What the session left running goes with it.
    try {
      process.kill(-child.pid, 'SIGTERM');
    } catch {}
    await sessionGone(state);
    // Gate 8 (correctness 5). A session that ended before it finished a turn
    // did no run: a sign-in Claude Code could not use, an account over its
    // usage, a crash at launch. No hook of it ran at all, or it ended with a
    // failing exit and neither a turn's end nor the session's was recorded.
    // That is a failed start with a reason, and never a run that is done.
    const hookFile = (suffix) => join(dataDir, 'sessions', `${state.session}${suffix}`);
    const reported = ['.json', '.last.json', '.end.json'].some((suffix) => existsSync(hookFile(suffix)));
    const turned = existsSync(hookFile('.last.json')) || existsSync(hookFile('.end.json')) || readJson(hookFile('.json'))?.ended === true;
    // ALYDAS-780, after the first real machine (2 December 2026). A session
    // the machine ended at its hold finished its turn, whatever its exit
    // code says of the signal and whatever its SessionEnd hook has taken
    // away since: it is not a failed start.
    if (!endedAtHold && (!reported || (code !== 0 && !turned))) return await failSession(code);
  } else {
    // ALYDAS-806. Started again with its hold answered: the same session is
    // carried on, and that is a step of its own.
    if (decision.act === 'resume') await step('session-resumed');
    say(
      decision.act === 'resume'
        ? `Started again, and the hold was answered on the desk: session ${state.session} carries on.`
        : decision.act === 'wait'
          ? 'Started again, and the hold is not answered yet: waiting at it again.'
          : decision.act === 'finish'
            ? 'Started again, and the run is over: wrapping up.'
            : `Started again: session ${state.session} is carried on by the rules of a run that ended.`,
    );
  }

  // A session that reported in the instant it ended, or at a boot before
  // this one that was cut short: its own run is on the desk, so the machine's
  // run for the setup is ended here.
  if (setupOpen() && sessionReported()) await endSetup();

  // The session ended. The carry rules decide what follows: carried on now,
  // held at a question, or over. A run filed as over already is only wrapped
  // up.
  if (state.ended !== 'done' && state.ended !== 'failed') {
    // ALYDAS-1029, S2. A boot that follows a pause logs that the machine
    // resumed on the run's ledger, committed and pushed, before carry can
    // spawn Claude, and once per boot.
    const { carried } = await resumeInOrder({
      state,
      held: heldPhase(ledgersIn(state.worktree)),
      log: machineLog,
      say: (line) => say(withoutTokens(line, pickup.token)),
      carry: () => carry({ worktree: state.worktree, session: state.session, env: runEnv(), leaveOpen: true, holdFor: selfStopMs(env), runResumed, model: runModel() }),
    });
    for (const line of carried.lines) say(line);
    if (afterCarry(carried.ended) === 'pause') {
      const held = heldPhase(ledgersIn(state.worktree));
      // Gate 8 (desk D-1). The hold could not be pushed at the boot after a
      // pause for the same reason at the same phase: ended, never paused
      // again, so the desk's pass does not start the machine for it again.
      if (notPushedAgain({ paused: state.paused, why: carried.why ?? null, phase: held?.n ?? null })) {
        const ledger = ledgersIn(state.worktree).find((one) => one.run?.slug === held.slug) ?? null;
        return await endNotPushed(held, ledger === null ? [] : eventsOf(ledger.path));
      }
      write({ ...state, paused: { at: Date.now(), phase: held?.n ?? null, why: carried.why ?? null } });
      // Before the machine stops: every branch the session committed on goes
      // to origin, as the run's last step pushes at a hold (the run stays
      // open). So a Stop pressed while the machine is off, which deletes it,
      // loses no commit. A push that was refused is written on the run's own
      // log, where its board and its beats read it, and the machine pauses
      // all the same.
      // ALYDAS-1029, S2. The pause is logged on the run's ledger and
      // committed first, so the push carries it.
      const { pushed } = await pauseInOrder({
        held,
        why: carried.why ?? null,
        log: machineLog,
        say: (line) => say(withoutTokens(line, pickup.token)),
        push: () => wrapUp({ worktree: state.worktree, session: state.session, env: process.env }).catch(() => null),
      });
      for (const line of pushed?.lines ?? []) say(line);
      const lost = pushed === null ? 'What the session committed could not be pushed before the machine paused.' : (pushed.lines.find((line) => line.includes('could not be pushed')) ?? null);
      if (lost !== null && held !== null) {
        const note = `The machine paused with commits that are only on it. ${lost}`.slice(0, 600);
        await foreground('python3', [PIPELINE_SCRIPT, '--root', held.root, 'log', held.slug, note, '--phase', String(held.n)], { cwd: state.worktree, env: { ...sessionEnv, CLAUDE_CODE_SESSION_ID: state.session } });
      }
      await told(PAUSING_PATH, 'the machine is pausing');
      return await shutDown('the run waits at a hold');
    }
    await sessionGone(state);
  }
  if (state.ended !== 'failed') {
    const wrapped = await wrapUp({ worktree: state.worktree, session: state.session, env: process.env });
    for (const line of wrapped.lines) say(line);
    const { paused: _paused, ...rest } = state;
    write({ ...rest, ended: 'done' });
  }
  await told(DONE_PATH, 'done');
  return await shutDown('the run is over');
}

function dataArgOf(argv) {
  const at = argv.indexOf('--data');
  return at === -1 ? undefined : argv[at + 1];
}

async function main(argv) {
  try {
    if (argv[0] === 'work' && argv[1] && argv[2]) {
      await work(argv[1], argv[2]);
      return 0;
    }
    if (argv[0] === 'carry' && argv[1] && argv[2]) {
      const filed = argv.indexOf('--outcome');
      const outcome = filed === -1 || !argv[filed + 1] ? null : argv[filed + 1];
      // ALYDAS-832. Its one flag is --outcome, with the file after it. Any
      // other is refused by name before carry does anything.
      const stray = argv.slice(3).find((arg, at, rest) => arg.startsWith('--') && arg !== '--outcome' && rest[at - 1] !== '--outcome');
      if (stray !== undefined) throw new Error(`carry does not take ${stray}.`);
      const { code, lines } = await carry({ worktree: argv[1], session: argv[2], outcome });
      for (const line of lines) process.stdout.write(`${line}\n`);
      return code;
    }
    if (argv[0] === 'sandbox') return await sandbox({ gaveUp: argv.includes('--gave-up') });
    if (argv[0] === 'git-credential') return await gitCredential(argv[1], argv[2]);
    if (argv[0] === 'gh' && argv[1]) return await gh(argv[1], argv.slice(2));
    const run = argv[0] === 'stop' ? stop : start;
    const { code, lines } = await run({ dataArg: dataArgOf(argv) });
    for (const line of lines) process.stdout.write(`${line}\n`);
    return code;
  } catch (error) {
    process.stdout.write(`${errorText(error)}\n`);
    return 1;
  }
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const code = await main(process.argv.slice(2));
  await new Promise((resolve) => process.stdout.write('', resolve));
  process.exit(code);
}
