// ALYDAS-18, S4, design §3. The one script behind all the hooks in
// hooks/hooks.json. The decisions are lib/session.mjs's; this is the I/O:
//
//   node hook.mjs               a hook: the event's JSON on stdin, the hook's
//                               JSON (or nothing) on stdout
//   node hook.mjs --send FILE   the detached ended beat, which outlives
//                               Claude Code's cancel of a SessionEnd hook
//                               (probe Q4)
//   node hook.mjs --watch FILE NONCE
//                               ALYDAS-263: the session's watcher, one per
//                               session, which pulses while the Claude Code
//                               process lives and exits when it is gone
//   node hook.mjs --flush FILE [SUBAGENTS]
//                               ALYDAS-674, S1: two seconds after a
//                               SubagentStart, one pulse naming the
//                               session's builders
//                               (lib/watch.mjs). S2: and after any other
//                               builder fact; SUBAGENTS is the folder
//                               Claude Code keeps the session's subagents'
//                               meta files in, passed here and written in
//                               no file
//
//   node hook.mjs --watch FILE NONCE [SUBAGENTS]
//                               ALYDAS-674, S5: the watcher's pulse names the
//                               session's builders, each open one with its
//                               transcript's last change, read in SUBAGENTS
//                               (passed here, as to the flush, and written in
//                               no file)
//
// It always exits 0, so a desk that is down never holds up a session. Every
// error is one line on stderr, and no line it writes carries the token or a
// header. The token is read from credentials.json and sent only to the desk
// that entry names; no other file ever holds it.
//
// Gate 8: a prompt or a session start also tells the person how a
// `/alydash:connect` in this repository ended, once (connect.mjs
// takeDecidedLines), and a session start says when the connection is gone
// (an expired entry here, or a 401 in session.mjs).
//
// ALYDAS-265. It reads two more things and sends neither: the prompt, of
// which lib/session.mjs keeps the first line and nothing else, and the
// session's transcript, of which lib/usage.mjs keeps sums. A laptop is told
// once what a connected session sends (`SENDS_NOTICE`), and no prompt line is
// sent before it has been.
//
// ALYDAS-515, S1. On Stop and SessionEnd it reads the transcript's tail once
// more, for the last reply's text, of which lib/session.mjs keeps the first
// paragraph's opening and sends it where a prompt line may go; and three git
// facts (lib/outcome.mjs), read locally, never fetched.
//
// ALYDAS-524 (design D4). SessionStart also reads HEAD, which lib/session.mjs
// keeps in the state as the run's start (`startHead`), and Stop and SessionEnd
// read origin's default branch beside the other git facts, so the desk is
// told when the session committed straight onto it (`onDefault`). Each read
// is one more git call in the round the hook already makes, inside its ten
// seconds.
//
// ALYDAS-379, S2. A credential for a desk built without runs (its `scopes`
// lack the heartbeat's, lib/credentials.mjs sendsHeartbeat) gets no beat from
// any hook, the detached sender or the watcher, and so no refusal line at
// every prompt. Everything else a hook says (setup, a decided connect, a gone
// connection) and the session's CLAUDE_ENV_FILE line stay. Nothing is sent,
// so the laptop is not told what is sent, and no session file or watcher is
// kept.
//
// ALYDAS-752, S2. At every Stop, and on any hook that hears a stop from the
// desk, it writes the session's end record beside its state,
// `sessions/<session>.last.json` (lib/carry-on.mjs endRecord): whether a
// shell command of the session's own was still running, whether its reply
// ended with the line a run that cannot finish is asked for, and whether the
// run was stopped, capped or held over its budget. A runner reads it to
// decide whether to resume the session. At SessionEnd, when the record says
// the runner will carry the session on (or give up on it, which the runner
// says on the run), no ended beat is sent and the state is left as it was,
// not marked ended: the resumed session then beats as the same run, and the
// runner sends the beat that closes it. A session that ended at a pipeline
// hold ends its run as it always did.
//
// ALYDAS-752, S3 follow-up. The same at SessionEnd for a session whose runner
// said its last step follows (ALYDASH_RUN_WRAP_UP=1, which a sandbox machine
// sets and the laptop worker never does): no ended beat, and the state and the end
// record kept, whatever the record says, a person's stop included. That step
// pushes first and then closes the run, so the closing beat says pushed.
//
// ALYDAS-807. PreToolUse is heard too: the start of a tool. lib/session.mjs
// keeps the tool's name and the instant in the state and sends nothing, so
// no message is taken at the start of a long command. The watcher's next
// pulse says the two off the state, once the laptop is told SENDS_VERSION 5.
// Nothing else of a tool is read here: not its input.

import { execFile, spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { appendFileSync, existsSync, linkSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { basename, dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { takeDecidedLines } from './connect.mjs';
import {
  CREDENTIALS_FILE,
  ensurePrivateDir,
  hasWork,
  isLive,
  isRevoked,
  markRevoked,
  pickCredential,
  sendsHeartbeat,
  writePrivateJson,
} from './lib/credentials.mjs';
import { DESK_TIMEOUT_MS, connectionOf, deskUrl, postJson, probeConnection } from './lib/desk.mjs';
import { REPLY_PATH, heldSecrets, repliedFile, turnReplies } from './lib/reply.mjs';
import { repoOf } from './lib/repo.mjs';
import { endRecord, leavesOpen, leftForWrapUp } from './lib/carry-on.mjs';
import { PIPELINE_SCRIPT, heldPhase } from './lib/runner.mjs';
import { refusedWhileWatching, watchOpen } from './lib/pr-watch.mjs';
import { notSetUp, notSetUpNotice } from './lib/setup-state.mjs';
import {
  DISCONNECTED_NOTICE,
  HOOK_EVENTS,
  accessOffNotice,
  SENDS_NOTICE,
  SENDS_VERSION,
  applyReply,
  decide,
  endedBeat,
  itemRetry,
  replyLine,
  runStartOf,
  toolEnded,
  toolSinceOf,
  sendsPrompt,
  switchedOffSentence,
  toldNow,
} from './lib/session.mjs';
import {
  BUILDER_ID,
  BUILDER_TYPE_MAX,
  buildersDir,
  buildersField,
  factsOf,
  oneLine,
  readBuilders,
  settleFailures,
  subagentsOf,
  sweepOpen,
  transcriptActivity,
  withActivity,
  writeFacts,
} from './lib/builders.mjs';
import { gitFacts, lastReplyText, replyFingerprint, stopReplyText, transcriptHolds } from './lib/outcome.mjs';
import { readUsage, withDeskPrices } from './lib/usage.mjs';
import { keepDeskPrices, pricesFolderOf, readDeskPrices } from './lib/desk-prices.mjs';
import {
  WATCH_TICK_MS,
  isAlive,
  needsWatcher,
  pulseBody,
  pulseEnds,
  sessionProcess,
  tickDue,
  tickTimeout,
  watchStep,
} from './lib/watch.mjs';

const EVENTS = new Set(HOOK_EVENTS);
// The hooks whose systemMessage the person sees before their next turn: where
// a decided connect is announced.
const ANNOUNCES = new Set(['SessionStart', 'UserPromptSubmit']);
// A SessionStart that continues the same session, which has been told already.
const SAME_SESSION = new Set(['compact', 'clear']);
// A session id names a file, so it is held to what Claude Code writes (a UUID).
const SESSION_ID = /^[A-Za-z0-9_-]{1,128}$/;
// ALYDAS-265. Where a laptop keeps that it was told what is sent.
const TOLD_FILE = 'told.json';
// ALYDAS-808. The command that answers a message, beside this file.
const REPLY_SCRIPT = join(dirname(fileURLToPath(import.meta.url)), 'reply.mjs');
// How many repositories the laptop remembers having been told are not set up.
const SETUP_TOLD_MAX = 50;

const say = (line) => process.stderr.write(`alydash: ${String(line).split('\n')[0].slice(0, 300)}\n`);

function heartbeatUrl(desk) {
  return `${desk}/api/sessions/heartbeat`;
}

// The live credential for this repository. With ALYDASH_URL set it must be
// for that desk exactly; unset, the entry's own desk is used. Either way the
// token goes only to the desk the entry names.
const pinnedDesk = (env) => ((env.ALYDASH_URL ?? '').trim() !== '' ? deskUrl(env) : null);

// ALYDAS-387. Unpinned, a repository connected to two desks (one with runs,
// one without) beats to a desk that takes the beat. ALYDAS-445 (CR-1): the
// choice is lib/credentials.mjs pickCredential, which setup and status make
// too, so the hook never sends a person to a setup that reads another desk.
// Null when nothing live is there: `picked` is then the entry that ran out,
// if any.
function liveCredential(dataDir, repo, desk) {
  const picked = pickCredential(dataDir, repo, { desk });
  return { picked, entry: isLive(picked) ? picked : null };
}

// ALYDAS-450. What the desk says of this entry's token, asked once (lib/
// desk.mjs probeConnection): 'revoked' for a 401, 'switched-off' for agent
// access switched off for the app (Gate 8, W4), and so on; a desk that cannot
// be reached is one line on stderr and reads as 'unknown'. Gate 8 (W3): what
// the desk said is recorded on the entry (heard), so a live entry on another
// desk is picked ahead of a revoked one.
async function connectionOnDesk(entry, heard) {
  try {
    const said = connectionOf(await probeConnection(entry.desk, entry.token));
    heard(said);
    return said;
  } catch (error) {
    say(`could not ask the desk whether this connection is live: ${error instanceof Error ? error.message : 'unknown error'}`);
    return 'unknown';
  }
}

// git's trimmed output, or null when it failed or (unless `empty`) printed
// nothing. ALYDAS-515: `empty` tells a blank answer from a failure.
function git(cwd, args, { empty = false } = {}) {
  return new Promise((resolve) => {
    execFile('git', ['-C', cwd, ...args], { timeout: 3000 }, (error, stdout) => {
      const text = String(stdout ?? '').trim();
      resolve(error || (text === '' && !empty) ? null : text);
    });
  });
}

// ALYDAS-515, S1 (design D1, D2). What a session that stopped came to, read on
// Stop and SessionEnd only. The reply's text is read only where it may be sent
// (ALYDASH_SEND_PROMPT on, and the laptop told what is sent), the git facts
// only once the laptop is told (the switch holds back text alone), each read in its
// own try: a transcript that cannot be read costs the reply and nothing else.
//
// ALYDAS-786, Gate 7. `fromInput` is whether a Stop's reply came from its
// input, for the fingerprint the hook keeps of it (`stopReplyFingerprint`).
// At SessionEnd, with such a fingerprint kept (`fingerprint`), the
// transcript's last reply is read only when the transcript holds that line
// (lib/outcome.mjs transcriptHolds); a transcript still behind it gives no
// reply, so the desk keeps the Stop's.
async function outcomeOf(event, input, cwd, env, told, start, fingerprint = null) {
  if (event !== 'Stop' && event !== 'SessionEnd') return {};
  let lastReply = null;
  let fromInput = false;
  if (sendsPrompt(env) && told) {
    try {
      // ALYDAS-786, S2. On Stop, the input's own final message first: the
      // transcript may not hold it yet.
      const given = event === 'Stop' ? stopReplyText(input) : null;
      fromInput = given !== null;
      const caughtUp = event !== 'SessionEnd' || fingerprint === null || transcriptHolds(input.transcript_path, fingerprint, replyLine);
      lastReply = given ?? (caughtUp ? lastReplyText(input.transcript_path) : null);
    } catch (error) {
      say(`could not read the session's last reply: ${error instanceof Error ? error.message : 'unknown error'}`);
    }
  }
  // Gate 8 (W6). Nor are the git facts read before the laptop is told of them.
  if (!told) return { lastReply, fromInput, git: null };
  let facts = null;
  try {
    facts = await gitFacts(cwd, (dir, args) => git(dir, args, { empty: true }), start);
  } catch (error) {
    say(`could not read the session's commit: ${error instanceof Error ? error.message : 'unknown error'}`);
  }
  return { lastReply, fromInput, git: facts };
}

// The branch. `symbolic-ref` first, because `rev-parse --abbrev-ref HEAD`
// fails on a branch with no commit yet (measured: a fresh `git init`); then
// `rev-parse`, which says `HEAD` when detached.
async function branchOf(cwd) {
  return (await git(cwd, ['symbolic-ref', '--short', '-q', 'HEAD'])) ?? git(cwd, ['rev-parse', '--abbrev-ref', 'HEAD']);
}

// told.json as an object, whatever is in it: the two things a laptop is told
// once (`sends`, `setup`) are written back together, neither over the other.
function toldOf(toldFile) {
  const read = readJson(toldFile);
  return read !== null && typeof read === 'object' && !Array.isArray(read) ? read : {};
}

function readJson(path) {
  try {
    return JSON.parse(readFileSync(path, 'utf8'));
  } catch {
    return null;
  }
}

async function post(desk, token, body) {
  try {
    return await postJson(heartbeatUrl(desk), body, { token });
  } catch (error) {
    say(`the heartbeat did not reach the desk: ${error instanceof Error ? error.message : 'unknown error'}`);
    return null;
  }
}

// Gate 8 of ALYDAS-806 (2026-12-03, machine S1). A Stop's replies, one
// after another, inside one limit for all of them: each had 3 s of its own,
// so a desk slow to take replies cost a turn with four messages 12 s. Once
// the limit is spent the rest are not sent.
const TURN_REPLIES_MS = DESK_TIMEOUT_MS;
async function sendTurnReplies(desk, token, bodies) {
  const until = Date.now() + TURN_REPLIES_MS;
  for (const [index, body] of bodies.entries()) {
    const left = until - Date.now();
    if (left <= 0) {
      const rest = bodies.length - index;
      say(`the desk was slow to take replies, so the turn's last words were not sent for ${rest} more message${rest === 1 ? '' : 's'}`);
      return;
    }
    try {
      await postJson(`${desk}${REPLY_PATH}`, body, { token, timeoutMs: left });
    } catch (error) {
      say(`could not send the turn's last words as a reply: ${error instanceof Error ? error.message : 'unknown error'}`);
    }
  }
}

function reportRefusal(answer) {
  if (!answer || (answer.status >= 200 && answer.status < 300)) return;
  const reason = typeof answer.json?.error === 'string' ? answer.json.error : 'no reason given';
  say(`the desk refused the heartbeat (${answer.status}): ${reason}`);
}

// The detached ended beat. The file names the desk and repository, never the
// token, which is read again from credentials.json here.
function spawnSender(sendFile) {
  spawn(process.execPath, [fileURLToPath(import.meta.url), '--send', sendFile], {
    detached: true,
    stdio: 'ignore',
  }).unref();
}

async function send(sendFile) {
  const job = readJson(sendFile);
  rmSync(sendFile, { force: true });
  if (!job) return;
  const { entry } = liveCredential(job.dataDir, job.repo, job.desk);
  if (!entry) return;
  // ALYDAS-379, S2. Read again here, so a credential replaced since the hook
  // by one for a desk without runs is sent nothing.
  if (sendsHeartbeat(entry)) reportRefusal(await post(entry.desk, entry.token, job.body));
  if (job.deleteState) rmSync(job.stateFile, { force: true });
}

// ALYDAS-263. Starts this session's watcher unless one is running. The watch
// file is the claim: it names the session's process, the watcher's nonce and,
// once started, its pid. It is made with a link, which fails if the file is
// there, so of two hooks at once (parallel tool calls) one starts a watcher
// and the other leaves. Like the sender's file, it names the desk and the
// repository and never the token.
//
// ALYDAS-674, S5. The subagents' folder goes to the watcher in its argv, as
// to the flush, so its pulse can say when each builder's transcript last
// changed; no file holds it.
async function ensureWatcher(watchFile, job, subagents = null) {
  const now = Date.now();
  if (!needsWatcher(readJson(watchFile), now)) return;
  const session = sessionProcess();
  if (session === null) return;
  const nonce = randomUUID();
  const claim = { ...job, ...session, nonce, at: now, watcher: null };
  const temp = `${watchFile}.${nonce}.tmp`;
  rmSync(watchFile, { force: true });
  try {
    writePrivateJson(temp, claim);
    linkSync(temp, watchFile);
  } catch {
    return;
  } finally {
    rmSync(temp, { force: true });
  }
  const child = spawn(process.execPath, [fileURLToPath(import.meta.url), '--watch', watchFile, nonce, ...(subagents === null ? [] : [subagents])], {
    detached: true,
    stdio: 'ignore',
  });
  child.unref();
  // The watcher's pid, so the next hook sees it running.
  // Only while the claim is still this hook's.
  if (Number.isInteger(child.pid) && readJson(watchFile)?.nonce === nonce) {
    writePrivateJson(watchFile, { ...claim, watcher: child.pid });
  }
}

// The watcher. Every WATCH_TICK_MS it asks whether its session is still there
// (lib/watch.mjs watchStep) and once a minute it pulses; it exits within a
// tick of the session's process going, of a SessionEnd, or of another watcher
// taking its place, and takes its watch file with it if the file is still
// its own.
// ALYDAS-1029, S8: a ledger tick still running then is let finish first (at
// most TICK_TIMEOUT_MS), after the watch file has gone.
//
// ALYDAS-674, S5. Each pulse names the session's builders once the laptop is
// told it sends them (P3), each open one with its transcript's last change
// (`buildersFor`), so the desk reads Quiet per builder; and a watcher that
// replaces a killed one names them all again at its first pulse (c4). The
// session's builders folder is the state file's neighbour. A watcher's pulse
// is sent only while a watcher runs, by definition (P2), and a pulse takes no
// message.
function watchedBuilders(job, subagents) {
  if (typeof job?.stateFile !== 'string' || typeof job?.dataDir !== 'string') return null;
  const sessionId = basename(job.stateFile, '.json');
  if (!SESSION_ID.test(sessionId)) return null;
  const told = toldNow(readJson(join(job.dataDir, TOLD_FILE)));
  return buildersFor(dirname(job.stateFile), sessionId, told, { subagents, describe: told && sendsPrompt(process.env) }).builders ?? null;
}

// ALYDAS-1029, S8 (criterion 10). The ledger's tick (lib/watch.mjs tickDue),
// run in the session's cwd with the watcher's own environment, which is the
// hook's and so Claude Code's: ALYDASH_RUN_START included. Not awaited by the
// pulse. Resolves when its process exits, however it went: a pipeline.py
// without `tick`, no python3, a refused push or a timeout each cost this try
// and nothing else, and the watcher writes nothing of it anywhere. Its output
// is not piped (`stdio: 'ignore'`): a child it leaves holding a pipe, such as
// a hung push, would otherwise keep the tick in flight past its timeout.
function runTick(cwd) {
  return new Promise((resolve) => {
    try {
      const child = spawn('python3', [PIPELINE_SCRIPT, 'tick'], {
        cwd,
        env: { ...process.env, GIT_TERMINAL_PROMPT: '0' },
        stdio: 'ignore',
        timeout: tickTimeout(process.env),
      });
      child.on('exit', () => resolve());
      child.on('error', () => resolve());
    } catch {
      resolve();
    }
  });
}

// ALYDAS-1110. Whether the session is on a pipeline run, by the rule `tick`
// itself goes by: a ledger in the checkout records its branch and has not
// ended. Ledgers of other runs come with a repository, and are not its.
async function onLiveRun(cwd) {
  if (!process.env.ALYDASH_RUN_START || typeof cwd !== 'string' || cwd === '') return false;
  const branch = await git(cwd, ['branch', '--show-current']);
  if (!branch) return false;
  const [{ ledgersIn }, { hasLiveRun }] = await Promise.all([import('./runner.mjs'), import('./lib/runner.mjs')]);
  return hasLiveRun(ledgersIn((await git(cwd, ['rev-parse', '--show-toplevel'])) ?? cwd), branch);
}

async function watch(watchFile, nonce, subagents = null) {
  let lastPulseAt = null;
  // ALYDAS-1029, S8. The tick in flight, if any.
  let ticking = null;
  for (;;) {
    const job = readJson(watchFile);
    const state = job ? readJson(job.stateFile) : null;
    const step = watchStep({ job, nonce, state, now: Date.now(), lastPulseAt });
    if (step === 'exit') break;
    if (step === 'pulse') {
      const { entry } = liveCredential(job.dataDir, job.repo, job.desk);
      // ALYDAS-379, S2. A desk without runs has no run to keep alive.
      if (!entry || !sendsHeartbeat(entry)) break;
      // ALYDAS-807. And the tool the session is running and since when, once
      // the laptop is told it sends them, read as the builders' told is.
      const told = toldNow(readJson(join(job.dataDir, TOLD_FILE)));
      // ALYDAS-1029, S8. Started before the pulse is sent and not awaited, so
      // a slow push never holds up a pulse.
      if (tickDue({ runStart: process.env.ALYDASH_RUN_START, cwd: job.cwd, running: ticking !== null, ledger: await onLiveRun(job.cwd) })) {
        ticking = runTick(job.cwd).then(() => {
          ticking = null;
        });
      }
      if (pulseEnds(await post(entry.desk, entry.token, pulseBody(state, watchedBuilders(job, subagents), { told })))) break;
      lastPulseAt = Date.now();
    }
    await new Promise((resolve) => setTimeout(resolve, WATCH_TICK_MS));
  }
  if (readJson(watchFile)?.nonce === nonce) rmSync(watchFile, { force: true });
  // A tick still running is let finish (its timeout still holds), so a commit
  // or push is never cut off half way by the session going.
  if (ticking !== null) await ticking;
}

// Gate 8, D5. The session's environment names where the credential is (a
// path only; the skills read the credential from it, S5). In its own try, so
// an env file that cannot be written never costs the session its card.
function exportCredentials(env, dataDir) {
  if ((env.CLAUDE_ENV_FILE ?? '') === '') return;
  try {
    const path = join(dataDir, CREDENTIALS_FILE).replaceAll("'", `'\\''`);
    appendFileSync(env.CLAUDE_ENV_FILE, `export ALYDASH_CREDENTIALS='${path}'\n`);
  } catch (error) {
    say(`could not write CLAUDE_ENV_FILE: ${error instanceof Error ? error.message : 'unknown error'}`);
  }
}

// The hook's JSON, with the notices put first in its systemMessage.
function print(output, notices) {
  const said = [...notices, ...(output?.systemMessage ? [output.systemMessage] : [])];
  const whole = said.length > 0 ? { ...(output ?? {}), systemMessage: said.join('\n') } : output;
  if (whole) process.stdout.write(`${JSON.stringify(whole)}\n`);
}

// A session's three files in sessions/: its state, an ended beat waiting to
// go, and its watcher's claim. Removed the one way wherever this session can
// no longer beat: nothing reads them again, and the watcher leaves at its
// next tick on finding its file gone. `sessionId` is held to SESSION_ID by the
// caller, so each path stays in sessions/. ALYDAS-388 c1 (scope lost), and
// ALYDAS-388 Gate 8 W2 (credential run out, removed, or its store gone).
//
// ALYDAS-674, S1. And its builders' fact files and its flush's claim.
// ALYDAS-752, S2. And its end record.
function forgetSession(dataDir, sessionId) {
  const sessions = join(dataDir, 'sessions');
  for (const name of [`${sessionId}.json`, `${sessionId}.end.json`, `${sessionId}.watch.json`, `${sessionId}.flush.json`, `${sessionId}.last.json`]) {
    rmSync(join(sessions, name), { force: true });
  }
  rmSync(buildersDir(sessions, sessionId), { recursive: true, force: true });
}

// ALYDAS-752, S2. Whether the runner will carry this session on, or give up
// on it, asked at SessionEnd of the end record its last Stop left. Only then
// is the run's ledger read for a phase that waits on a hold (runner.mjs
// ledgersIn, as `carry` reads it, in the worktree the session is in): a
// session that ended at a hold left the hold's own command running, and ends
// its run as it always did. A ledger that cannot be read is no hold, and the
// runner, which reads it again, closes whatever the hook left open.
//
// ALYDAS-752, S3 follow-up. And whether the run's last step will close it:
// the runner said that step follows (lib/carry-on.mjs leftForWrapUp), which the
// record need not agree to. Then a stopped run's state and end record stay
// too, for that step to read the stop from.
async function leftOpenAtEnd(record, state, sessionId, cwd, env) {
  if (state === null || typeof state !== 'object' || state.sessionId !== sessionId) return false;
  const mine = record !== null && typeof record === 'object' && record.session === sessionId ? record : null;
  if (!leavesOpen(mine, { held: false }) && !leftForWrapUp(env, { held: false })) return false;
  let held = false;
  try {
    const { ledgersIn } = await import('./runner.mjs');
    held = heldPhase(ledgersIn((await git(cwd, ['rev-parse', '--show-toplevel'])) ?? cwd)) !== null;
  } catch (error) {
    say(`could not read the run's ledger: ${error instanceof Error ? error.message : 'unknown error'}`);
  }
  return leavesOpen(mine, { held }) || leftForWrapUp(env, { held });
}

// ALYDAS-674, S1. A subagent this session started (the SubagentStart hook):
// its id, its type and when, written once to its own fact file with `wx`, so
// a second start of the same agent, or six hooks at once, lose nothing and
// need no lock. Nothing else of the hook's input is kept: not its prompt, its
// prompt id or its transcript's path.
function recordBuilderStart(sessions, sessionId, input, now) {
  const id = typeof input.agent_id === 'string' ? input.agent_id : '';
  const type = oneLine(input.agent_type, BUILDER_TYPE_MAX);
  if (!BUILDER_ID.test(id) || type === null) return false;
  const dir = join(buildersDir(sessions, sessionId), id);
  ensurePrivateDir(dir);
  try {
    writeFileSync(join(dir, 'start.json'), JSON.stringify({ id, type, at: new Date(now).toISOString() }), { flag: 'wx', mode: 0o600 });
  } catch (error) {
    if (error?.code !== 'EEXIST') throw error;
  }
  return true;
}

// The builders a beat names, once the laptop is told it sends them (P3);
// none (and no key) otherwise, or when the session started none. ALYDAS-674,
// S2: a failure waiting by its tool use id is matched first, and each
// builder's description is named only when `describe` (told, and
// ALYDASH_SEND_PROMPT on), read from its PostToolUse or its meta file in
// `subagents`.
function buildersFor(sessions, sessionId, told, { subagents = null, describe = false } = {}) {
  if (!told) return {};
  const dir = buildersDir(sessions, sessionId);
  settleFailures(dir, subagents);
  // ALYDAS-674, S5. Each open one with its transcript's last change, which
  // the desk reads Quiet by, on every body that names builders.
  const list = withActivity(buildersField(readBuilders(dir, { subagents, describe: describe && told })), (id) => transcriptActivity(subagents, id));
  return list.length === 0 ? {} : { builders: list };
}

// ALYDAS-674, S2. The fact an event writes about a builder (lib/builders.mjs
// factsOf), and a flush claimed for it as a start claims one. Answers
// whether it wrote one.
function recordBuilderFacts(event, input, { sessions, sessionId, describe }) {
  const facts = factsOf(event, input, { at: Date.now(), describe });
  if (facts.length === 0) return false;
  const dir = buildersDir(sessions, sessionId);
  ensurePrivateDir(dir);
  writeFacts(dir, facts);
  settleFailures(dir, subagentsOf(input.transcript_path));
  return true;
}

// ALYDAS-674, S1 (P2). The flush: a detached child the SubagentStart hook
// starts, so the hook exits at once. Its claim file, made with `wx`, is held
// by one flush at a time (a claim older than FLUSH_STALE_MS is a flush that
// died, and is taken over), so six starts at once send one pulse. It waits
// FLUSH_MS, gives up its claim, and then folds every fact file there is, so
// a start that landed while it waited is named too.
const FLUSH_MS = 2_000;
const FLUSH_STALE_MS = 10_000;

function claimFlush(flushFile, job) {
  for (let tries = 0; tries < 2; tries += 1) {
    try {
      writeFileSync(flushFile, JSON.stringify({ ...job, at: Date.now() }), { flag: 'wx', mode: 0o600 });
      return true;
    } catch (error) {
      if (error?.code !== 'EEXIST') throw error;
      let age = 0;
      try {
        age = Date.now() - statSync(flushFile).mtimeMs;
      } catch {
        continue;
      }
      if (age < FLUSH_STALE_MS) return false;
      rmSync(flushFile, { force: true });
    }
  }
  return false;
}

function spawnFlush(flushFile, subagents) {
  spawn(process.execPath, [fileURLToPath(import.meta.url), '--flush', flushFile, ...(subagents === null ? [] : [subagents])], {
    detached: true,
    stdio: 'ignore',
  }).unref();
}

// The pulse is sent only when the laptop is told it sends builders and the
// session's watcher runs (its pid in the watch file is alive): a session with
// no watcher is between turns that will beat, and its next ordinary beat
// names the builder. Like the sender, the credential is read again here from
// the claim's desk and repository, never written down.
async function flush(flushFile, subagents) {
  await new Promise((resolve) => setTimeout(resolve, FLUSH_MS));
  const job = readJson(flushFile);
  rmSync(flushFile, { force: true });
  if (!job) return;
  if (!toldNow(readJson(join(job.dataDir, TOLD_FILE)))) return;
  const watching = readJson(job.watchFile);
  if (!isAlive(watching?.watcher)) return;
  const state = readJson(job.stateFile);
  // No beat has landed, so the desk has no run to pulse.
  if (state === null || typeof state !== 'object' || state.lastBeatAt === null || state.lastBeatAt === undefined || state.stopped || state.capped) return;
  // The hook's environment, which a detached child keeps: no description
  // with ALYDASH_SEND_PROMPT off.
  const { builders } = buildersFor(job.sessions, job.sessionId, true, { subagents, describe: sendsPrompt(process.env) });
  if (!builders) return;
  const { entry } = liveCredential(job.dataDir, job.repo, job.desk);
  if (!entry || !sendsHeartbeat(entry)) return;
  // Told, by the return above: the pulse says the session's tool too (ALYDAS-807).
  reportRefusal(await post(entry.desk, entry.token, { ...pulseBody(state, null, { told: true }), builders }));
}

// Whether the checkout `cwd` is in has a run with an open watch on its branch.
async function watchOpenIn(cwd) {
  const top = await git(cwd, ['rev-parse', '--show-toplevel']);
  if (top === null) return false;
  const { ledgersIn } = await import('./runner.mjs');
  return watchOpen(ledgersIn(top), await branchOf(cwd));
}

async function hook(env) {
  const input = JSON.parse(readFileSync(0, 'utf8'));
  const event = input?.hook_event_name;
  if (!EVENTS.has(event)) return;
  // ALYDAS-1049, S3. While the run watches its pull request, a push or a merge
  // typed by hand is refused, whatever this session is connected to. The
  // ledger is read only for a command that is one of the two.
  if (event === 'PreToolUse' && input.tool_name === 'Bash') {
    const why = refusedWhileWatching(input.tool_input?.command);
    if (why !== null && (await watchOpenIn(typeof input.cwd === 'string' && input.cwd !== '' ? input.cwd : process.cwd()))) {
      print({ hookSpecificOutput: { hookEventName: event, permissionDecision: 'deny', permissionDecisionReason: why } }, []);
      return;
    }
  }
  const dataDir = (env.CLAUDE_PLUGIN_DATA ?? '').trim();
  if (dataDir === '') return;
  const hasCredentials = existsSync(join(dataDir, CREDENTIALS_FILE));
  const announces = ANNOUNCES.has(event) && existsSync(join(dataDir, 'connect'));
  const sessionId = String(input.session_id ?? '');
  if (!SESSION_ID.test(sessionId)) return;
  // ALYDAS-388 Gate 8 W2: a store removed mid-session leaves nothing to beat
  // with, so this session's files go too.
  if (!hasCredentials && !announces) {
    forgetSession(dataDir, sessionId);
    return;
  }
  const cwd = typeof input.cwd === 'string' && input.cwd !== '' ? input.cwd : process.cwd();

  const repo = await repoOf(cwd);
  if (repo === null) return;
  const notices = announces ? takeDecidedLines(dataDir, repo) : [];
  const { picked, entry } = hasCredentials ? liveCredential(dataDir, repo, pinnedDesk(env)) : { picked: null, entry: null };
  if (!entry) {
    // ALYDAS-388 Gate 8 W2: no live credential for this repository (run out,
    // removed, or none on a pinned desk), so this session cannot beat, on any
    // event and not only SessionEnd, as on the scope-loss path below.
    forgetSession(dataDir, sessionId);
    // Gate 8, COR-7: the entry for this repository has run out, so this
    // session will not show. Said when the session starts.
    if (
      event === 'SessionStart' &&
      !SAME_SESSION.has(input.source) &&
      picked !== null
    ) {
      notices.push(DISCONNECTED_NOTICE);
    }
    print(null, notices);
    return;
  }

  // ALYDAS-265. Whether this laptop has been told what a connected session
  // sends. The hook that tells it sends no prompt line itself: the line
  // starts with the next prompt, after the notice has been on screen.
  const toldFile = join(dataDir, TOLD_FILE);
  const told = toldNow(readJson(toldFile));
  const beats = sendsHeartbeat(entry);
  if (beats && !told && ANNOUNCES.has(event)) {
    try {
      writePrivateJson(toldFile, { ...toldOf(toldFile), sends: SENDS_VERSION });
      notices.push(SENDS_NOTICE);
    } catch (error) {
      say(`could not record what this laptop was told: ${error instanceof Error ? error.message : 'unknown error'}`);
    }
  }

  // ALYDAS-313's follow-up. A connected repository that lacks what
  // /alydash:setup installs is told so when a session starts in it, once for
  // the repository: connecting puts sessions on Now and nothing more, and an
  // empty Timeline is otherwise the first anyone hears of it.
  // ALYDAS-385: not on a desk without Work, which has no board for setup to
  // point the repository at (`hasWork`, read off the scopes connect filed).
  if (event === 'SessionStart' && !SAME_SESSION.has(input.source) && hasWork(entry)) {
    try {
      const before = toldOf(toldFile);
      const named = Array.isArray(before.setup) ? before.setup.filter((one) => typeof one === 'string') : [];
      const key = repo.toLowerCase();
      const root = named.includes(key) ? null : await git(cwd, ['rev-parse', '--show-toplevel']);
      const missing = root === null ? [] : notSetUp(root, entry.desk);
      if (missing.length > 0) {
        writePrivateJson(toldFile, { ...toldOf(toldFile), setup: [...named, key].slice(-SETUP_TOLD_MAX) });
        notices.push(notSetUpNotice(missing));
      }
    } catch (error) {
      say(`could not check this repository's setup: ${error instanceof Error ? error.message : 'unknown error'}`);
    }
  }

  // Gate 8 (W3). What the desk said of this entry's token, kept on the entry:
  // revoked, or taken again. In its own try, as a store that cannot be
  // written costs only the ranking.
  const recordRevoke = (said) => {
    if (said !== 'revoked' && !(said === 'live' && isRevoked(entry))) return;
    try {
      markRevoked(dataDir, entry, said === 'revoked' ? new Date() : null);
    } catch (error) {
      say(`could not record what the desk said of this connection: ${error instanceof Error ? error.message : 'unknown error'}`);
    }
  };

  // ALYDAS-379, S2. A desk without runs: no beat, no session file, no watcher.
  // ALYDAS-388: and none left behind by a session that beat before its
  // credential was replaced by one without the heartbeat's scope.
  if (!beats) {
    forgetSession(dataDir, sessionId);
    // ALYDAS-450. No beat goes to this desk, so no 401 ever said a revoked
    // token: a session start asks, once, and says so as the 401 to a beat
    // does.
    if (event === 'SessionStart' && !SAME_SESSION.has(input.source)) {
      const said = await connectionOnDesk(entry, recordRevoke);
      if (said === 'revoked') notices.push(DISCONNECTED_NOTICE);
      else if (said === 'switched-off') notices.push(accessOffNotice(entry.appName));
    }
    if (event === 'SessionStart') exportCredentials(env, dataDir);
    print(null, notices);
    return;
  }

  const sessions = join(dataDir, 'sessions');
  ensurePrivateDir(sessions);
  const stateFile = join(sessions, `${sessionId}.json`);
  const sendFile = join(sessions, `${sessionId}.end.json`);
  const watchFile = join(sessions, `${sessionId}.watch.json`);

  // ALYDAS-674, S1. A subagent started: its fact file, and a flush that
  // pulses it two seconds on. No beat and no `decide`: a subagent starting
  // is no turn of the session's. The fact is kept whatever the laptop was
  // told; what is sent waits for it (the flush and `buildersFor`).
  //
  // ALYDAS-674, S2. A subagent's stop, and an Agent call's failure, the same
  // way: a fact, a flush, and no `decide`. PostToolUse on Agent (its
  // description, and whether it runs in the background) and on TaskStop (a
  // stop) write their fact here and then go on through `decide` as today,
  // for the tool line. A description is kept only once the laptop is told
  // and with ALYDASH_SEND_PROMPT on (P3).
  const subagents = subagentsOf(input.transcript_path);
  const flushFor = () => {
    const flushFile = join(sessions, `${sessionId}.flush.json`);
    if (claimFlush(flushFile, { dataDir, desk: entry.desk, repo, sessions, sessionId, stateFile, watchFile })) spawnFlush(flushFile, subagents);
  };
  const describe = told && sendsPrompt(env);
  if (event === 'SubagentStart' || event === 'SubagentStop' || event === 'PostToolUseFailure') {
    const recorded = event === 'SubagentStart'
      ? recordBuilderStart(sessions, sessionId, input, Date.now())
      : recordBuilderFacts(event, input, { sessions, sessionId, describe });
    if (recorded) flushFor();
    // ALYDAS-807, Gate 6 (2026-12-03). A tool that failed fires this and no
    // PostToolUse, whatever the tool (hooks.json answers every tool's, where
    // it answered the Agent tool's alone): its start is cleared in the
    // state, as its start was kept, and the watcher's next pulse says so.
    // Nothing is sent and no message is taken, and nothing of the failure
    // but that it happened is read.
    if (event === 'PostToolUseFailure') {
      const kept = readJson(stateFile);
      if (kept?.sessionId === sessionId && toolSinceOf(kept) !== null) writePrivateJson(stateFile, toolEnded(kept));
    }
    print(null, notices);
    return;
  }
  if (event === 'PostToolUse' && recordBuilderFacts(event, input, { sessions, sessionId, describe })) flushFor();

  // ALYDAS-807. The start of a tool: keep its name and the instant in the
  // session's state and go. This runs before every tool, so it reads no
  // usage and asks git nothing more, sends nothing and starts nothing; a
  // session with no state yet gets one from its next event, as before.
  if (event === 'PreToolUse') {
    const kept = readJson(stateFile);
    if (kept?.sessionId === sessionId) {
      const { state: begun } = decide(event, { ...input, told }, kept, Date.now(), { ALYDASH_SEND_PROMPT: env.ALYDASH_SEND_PROMPT });
      if (begun !== null) writePrivateJson(stateFile, begun);
    }
    print(null, notices);
    return;
  }

  const before = readJson(stateFile);
  // ALYDAS-752, S2. A session the runner is about to carry on does not end
  // its run: no ended beat, and the state as its last Stop left it. Its
  // watcher's claim goes as at any end, and the resumed session starts one.
  const lastFile = join(sessions, `${sessionId}.last.json`);
  if (event === 'SessionEnd' && (await leftOpenAtEnd(readJson(lastFile), before, sessionId, cwd, env))) {
    rmSync(watchFile, { force: true });
    return;
  }
  // The session's tokens and cost, from its transcript, in its own try: a
  // transcript that cannot be read costs the session its numbers and no more.
  // ALYDAS-861, S9: priced by the desk's prices this laptop keeps for the
  // entry's desk, with the plugin's own behind them; none kept is `PRICES`.
  const pricesFolder = pricesFolderOf(env);
  let usage = null;
  try {
    usage = readUsage(input.transcript_path, before?.sessionId === sessionId ? before.usage : null, withDeskPrices(readDeskPrices(pricesFolder, entry.desk)));
  } catch (error) {
    say(`could not read the session's usage: ${error instanceof Error ? error.message : 'unknown error'}`);
  }

  const now = Date.now();
  // ALYDAS-451, F11: `work`, so a desk without Work is sent no item.
  const mine = before?.sessionId === sessionId ? before : null;
  // ALYDAS-524. The outcome's git facts, the branch and (at SessionStart) the
  // run's starting HEAD, read at once.
  // Gate 8 (G8W2): and origin's default tip as the laptop knows it.
  const start = {
    startHead: typeof mine?.startHead === 'string' ? mine.startHead : null,
    startOrigin: typeof mine?.startOrigin === 'string' ? mine.startOrigin : null,
    since: Number.isFinite(mine?.startedAt) ? mine.startedAt : null,
  };
  const fingerprint = typeof mine?.stopReplyFingerprint === 'string' ? mine.stopReplyFingerprint : null;
  const [{ fromInput = false, ...outcome }, branch, head, originHead] = await Promise.all([
    outcomeOf(event, input, cwd, env, told, start, fingerprint),
    branchOf(cwd),
    event === 'SessionStart' ? git(cwd, ['rev-parse', 'HEAD']) : Promise.resolve(null),
    event === 'SessionStart' ? git(cwd, ['rev-parse', '--verify', '-q', 'refs/remotes/origin/HEAD']) : Promise.resolve(null),
  ]);
  const decided = decide(event, { ...input, branch, head, originHead, usage, told, work: hasWork(entry), desk: entry.desk, repo, ...outcome }, before, now, {
    ALYDASH_WORK_ITEM: env.ALYDASH_WORK_ITEM,
    ALYDASH_SEND_PROMPT: env.ALYDASH_SEND_PROMPT,
    // ALYDAS-127, S5: the desk's start, which the laptop runner sets.
    ALYDASH_RUN_START: env.ALYDASH_RUN_START,
    // ALYDAS-780, Gate 8 (fix 10): and its budget, where the runner says to state it.
    ALYDASH_RUN_BUDGET: env.ALYDASH_RUN_BUDGET,
    ALYDASH_RUN_STATES_BUDGET: env.ALYDASH_RUN_STATES_BUDGET,
  });
  let state = decided.state;
  if (state === null) {
    print(null, notices);
    return;
  }
  // ALYDAS-786, Gate 7. A Stop whose reply came from its input keeps the
  // fingerprint of the line it sent (`state.reply`, as `decide` cut it),
  // which SessionEnd reads the transcript against; a later Stop replaces it,
  // and one whose reply came from the transcript, or that sent none, clears
  // it.
  if (event === 'Stop') {
    const kept = fromInput ? replyFingerprint(state.reply) : null;
    if (kept === null) delete state.stopReplyFingerprint;
    else state.stopReplyFingerprint = kept;
  }
  // ALYDAS-674, S5. A SessionStart that starts a new run (`startup`, or a
  // stopped run resumed) starts it with no builders: what the session's
  // folder held belongs to the run before, which keeps it on the desk. A
  // resume that keeps its run keeps them, and its beat names them again
  // (Gate 8, C2: the open ones closed as `ended`, below).
  if (event === 'SessionStart' && !(mine !== null && mine.run === state.run)) {
    rmSync(buildersDir(sessions, sessionId), { recursive: true, force: true });
    rmSync(join(sessions, `${sessionId}.flush.json`), { force: true });
  }
  // ALYDAS-674, S1. Every beat a hook sends names the session's builders,
  // the SessionEnd beat too, once the laptop is told.
  // A copy: the state `decide` answered keeps no builders.
  // ALYDAS-674, S2. The SessionEnd beat closes every builder still open, as
  // `ended`, after a failure waiting for its builder has found it.
  // Gate 8 (C2, the lead's pick on Ask d8807a25). A resume (`claude
  // --resume`) is a new process: a builder the old one left open died with
  // it, so it is closed the same way before the start's beat names it. A
  // compact or a clear is the same process, and its builders stay open.
  if (event === 'SessionEnd' || (event === 'SessionStart' && input?.source === 'resume')) {
    settleFailures(buildersDir(sessions, sessionId), subagents);
    sweepOpen(buildersDir(sessions, sessionId), now);
  }
  const beat = decided.beat ? { ...decided.beat, ...buildersFor(sessions, sessionId, told, { subagents, describe }) } : null;

  const detach = (body, deleteState) => {
    writePrivateJson(sendFile, { dataDir, desk: entry.desk, repo, stateFile, deleteState, body });
    spawnSender(sendFile);
  };

  if (event === 'SessionEnd') {
    // Written first, then handed to a detached child: Claude Code cancels a
    // SessionEnd hook that takes more than a moment, and this exits at once.
    writePrivateJson(stateFile, state);
    // ALYDAS-263. The watcher leaves at its next tick, on finding no file.
    rmSync(watchFile, { force: true });
    if (beat) detach(beat, true);
    else rmSync(stateFile, { force: true });
    // ALYDAS-674, S1. The ended beat has named them; nothing reads them again.
    rmSync(buildersDir(sessions, sessionId), { recursive: true, force: true });
    rmSync(join(sessions, `${sessionId}.flush.json`), { force: true });
    // ALYDAS-752, S2. The end record of a session a runner started is the
    // runner's to read and remove (it counts the carry-ons). Any other
    // session's goes with its state, and so does one of a run that was
    // stopped or never shown, which nothing carries on.
    const record = readJson(lastFile);
    if (typeof record?.start !== 'string' || state.stopped || state.capped) rmSync(lastFile, { force: true });
    return;
  }

  let reply = null;
  if (beat) {
    reply = await post(entry.desk, entry.token, beat);
    const retry = itemRetry(beat, reply);
    if (retry) {
      const again = await post(entry.desk, entry.token, retry);
      reply = again && { ...again, droppedItem: beat.workItem };
    }
    reportRefusal(reply);
    // Gate 8 (W3). A 401 that is not the switch is the desk no longer taking
    // the token; a beat it takes is the token taken.
    if (reply?.status === 401 && switchedOffSentence(reply) === null) recordRevoke('revoked');
    else if (reply !== null && reply.status >= 200 && reply.status < 300) recordRevoke('live');
    // ALYDAS-861, S9. The desk's prices, kept for the next hook's count. A
    // reply without them (an older desk) leaves what was kept. In its own
    // try: a file that cannot be written costs the next count its desk
    // prices and nothing else.
    if (reply !== null && reply.status >= 200 && reply.status < 300 && Array.isArray(reply.json?.prices)) {
      try {
        keepDeskPrices(pricesFolder, entry.desk, reply.json.prices);
      } catch (error) {
        say(`could not keep the desk's prices: ${error instanceof Error ? error.message : 'unknown error'}`);
      }
    }
  }
  // ALYDAS-808. A message the desk hands this session is shown with the
  // command that answers it, where a reply may be sent at all: the laptop
  // told replies are sent, and prompt text on. And the Stop that ends a turn
  // files the turn's last words as the answer to each message the session
  // was shown since the last Stop and did not answer by the command. Before
  // this Stop's own message is taken, so a message first shown here waits
  // for the words of the turn that follows it. The desk keeps a turn's words
  // only for a session of its own (never one driving a pipeline run), and
  // its answer either way ends the matter: nothing is asked twice.
  //
  // Gate 8 of ALYDAS-806 (2026-12-03, machine S1). The replies are made here
  // and sent below, after the directive is applied and the state and the end
  // record are written: sent here, a desk slow to take them held all three
  // back past the 10 s Claude Code gives a hook.
  const mayReply = told && sendsPrompt(env);
  let turnBodies = [];
  if (event === 'Stop') {
    const noted = repliedFile(sessions, sessionId);
    if (mayReply && Array.isArray(state.asked) && state.asked.length > 0) {
      const done = readJson(noted);
      const replied = done?.run === state.run && Array.isArray(done.ids) ? done.ids : [];
      turnBodies = turnReplies(state, outcome.lastReply ?? null, { token: entry.token, replied, secrets: heldSecrets(env) });
    }
    rmSync(noted, { force: true });
    if (state.asked !== undefined) state = { ...state, asked: [] };
  }
  const applied = applyReply(event, reply, state, { appName: entry.appName, ...(mayReply ? { replyCommand: (id) => `node "${REPLY_SCRIPT}" ${id} "<your answer>"` } : {}) });
  state = applied.state;
  writePrivateJson(stateFile, state);
  if (applied.followUp === 'ended-beat') detach(endedBeat(state), false);
  // ALYDAS-752, S2. What this Stop saw, for the runner; and on any other
  // hook, that the run was stopped or turned away. In its own try: a record
  // that cannot be written costs the session a carry-on and nothing else.
  if (event === 'Stop' || state.stopped || state.capped) {
    try {
      writePrivateJson(lastFile, endRecord(input, state, { start: runStartOf(env), before: readJson(lastFile), now }));
    } catch (error) {
      say(`could not write the session's end record: ${error instanceof Error ? error.message : 'unknown error'}`);
    }
  }

  // Gate 8 of ALYDAS-806 (machine S1). The turn's replies, with one limit
  // for all of them (`TURN_REPLIES_MS`), and none at all when the desk did
  // not answer this Stop's own beat: it is not there to take them, and each
  // would wait its own 3 s to find that out. Not asked again either way: a
  // later turn's words are no answer to these messages.
  if (turnBodies.length > 0) {
    if (beat !== null && reply === null) say("the desk did not answer this turn's end, so the turn's last words were not sent as a reply");
    else await sendTurnReplies(entry.desk, entry.token, turnBodies);
  }

  // Gate 8, D5: after the beat.
  if (event === 'SessionStart') exportCredentials(env, dataDir);
  print(applied.output, notices);

  // ALYDAS-263. From any hook, so a session that began before the plugin was
  // updated, or whose watcher died, is watched from its next one. Last, after
  // the hook has printed, and in its own try: a watcher that cannot start
  // costs the session nothing but its Idle.
  if (!state.stopped && !state.capped && state.lastBeatAt !== null) {
    try {
      await ensureWatcher(watchFile, { dataDir, desk: entry.desk, repo, stateFile, cwd }, subagents);
    } catch (error) {
      say(`could not start the session's watcher: ${error instanceof Error ? error.message : 'unknown error'}`);
    }
  }
}

async function main(argv) {
  try {
    if (argv[0] === '--send' && argv[1]) await send(argv[1]);
    else if (argv[0] === '--watch' && argv[1] && argv[2]) await watch(argv[1], argv[2], argv[3] ?? null);
    else if (argv[0] === '--flush' && argv[1]) await flush(argv[1], argv[2] ?? null);
    else await hook(process.env);
  } catch (error) {
    say(error instanceof Error ? error.message : 'the hook failed');
  }
  // A pipe on macOS is written asynchronously, so the lines are flushed before
  // the exit below.
  await new Promise((resolve) => process.stdout.write('', () => process.stderr.write('', resolve)));
  return 0;
}

// Exits as soon as it is done: fetch's keep-alive would otherwise hold the
// hook open.
process.exit(await main(process.argv.slice(2)));
