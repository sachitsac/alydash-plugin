// ALYDAS-780, S8 (design D1, D3, D5, D7). The rules of `runner.mjs sandbox`:
// what a sandbox machine runs. One machine is made for one start. Its unit
// runs the command at every boot, after `pickup.mjs` traded the machine's
// proof for the run's token (infra/sandbox/README.md). The command runs that
// one start and then shuts the machine down:
//
//   first boot    clone the repository with a credential helper that asks the
//                 desk for an hour of GitHub access each time git asks, make
//                 the run's worktree, run the repository's own
//                 `scripts/sandbox-setup.sh`, launch one Claude Code session.
//   a hold        once the session has ended at a pipeline hold, wait
//                 SELF_STOP_MS for the answer. Answered: the same session
//                 carries on. Not answered: say so to the desk and shut down.
//                 (A session whose turn is over at a hold and whose process
//                 has not exited is ended by the command: `turnOverAtHold`.
//                 So is one still in a turn once the hold's question has
//                 been open for HOLD_OPEN_MS: `holdLook`.)
//   a later boot  nothing is cloned, set up or claimed: the state on disk
//                 says which session to carry on, and the desk is asked
//                 whether its hold was answered.
//   the end       push, find the pull request, close the run, tell the desk
//                 the run is done, shut down. The desk deletes the machine.
//
// This file is what it decides, state in and action out, so
// tests/plugin/sandbox.test.ts can hold it as tables. runner.mjs is the
// processes, the network, the clock and the files.

import { delimiter, isAbsolute } from 'node:path';
import { REPLY_LINE_MAX, STATES_BUDGET } from './session.mjs';
import { DEFAULT_MODEL, PIPELINE_SCRIPT, claudeEnv, modelOr, startOf } from './runner.mjs';
import { WRAP_UP_FOLLOWS } from './carry-on.mjs';
import { withoutSecrets } from './wrap-up.mjs';
import { withoutEscapes, withoutTokenShapes } from './scrub.mjs';

// Design D1: a machine whose run waits on an answer stops itself this long
// into the wait. The desk states the same figure (runner-sandboxed's
// stated-times.ts SELF_STOP_MS); the plugin cannot import the desk, so the
// suite holds the two to each other.
export const SELF_STOP_MS = 5 * 60 * 1000;
// A suite shortens the wait with this, as the laptop worker's is shortened.
export const SELF_STOP_KNOB = 'ALYDASH_SANDBOX_SELF_STOP_MS';
// What the command runs to shut the machine down, in place of its own: a
// suite's stand-in. An absolute path.
export const SHUTDOWN_KNOB = 'ALYDASH_SANDBOX_SHUTDOWN';

// How often the desk is told the run is done before the machine shuts down
// regardless: the desk's pass deletes a machine whose run ended.
export const DONE_TRIES = 3;
export const DONE_RETRY_MS = 5_000;
// How long one such call may take. The desk's done deletes the machine
// through AWS before it answers, inside the ten seconds its function is
// given; the plugin's three seconds for a hook's call was never enough.
export const DONE_TIMEOUT_MS = 12_000;

// How often the desk is asked for the hour of GitHub access when it is busy
// (a 5xx, a 429) or cannot be reached, and the wait before each new ask.
// A refusal (any other 4xx) is asked once. git and gh wait on the answer,
// so the whole of it stays well inside a session's Bash limit.
export const GIT_TOKEN_TRIES = 3;
export const GIT_TOKEN_RETRY_MS = 10_000;
// A suite shortens the wait with this.
export const GIT_TOKEN_RETRY_KNOB = 'ALYDASH_SANDBOX_GIT_TOKEN_RETRY_MS';

// The repository's own setup is stopped this long in, and the start fails:
// inside the hour the desk gives a machine to show a run (runner-sandboxed's
// reconcile rule, a machine no run carries).
export const SETUP_LIMIT_MS = 45 * 60 * 1000;
export const SETUP_LIMIT_KNOB = 'ALYDASH_SANDBOX_SETUP_LIMIT_MS';

// How many starts of the command in a boot the machine's unit allows before
// it gives up (infra/sandbox/first-boot.sh, StartLimitBurst; its test holds
// the two together). The unit then runs `sandbox --gave-up` once.
export const CRASH_LIMIT = 4;
export const gaveUpReason = () => `The machine's runner crashed ${CRASH_LIMIT} times in a row, so the run was ended and the machine shut down.`;

// Who a machine's commits are by, in the clone's own configuration. It is
// not a person and not an address anybody holds (`.invalid` is reserved).
// The GitHub App's own bot identity would be the better one: the desk's
// git-token answer does not carry it, and would need one more field,
// `committer: { name, email }`.
export const GIT_IDENTITY = Object.freeze({ name: 'Alydash Sandboxed runner', email: 'sandboxed-runner@noreply.alydash.invalid' });

// What pickup.mjs hands the command (infra/sandbox/pickup.mjs): the desk's
// whole answer as JSON, or the sentence that says why there is none.
export const PICKED_UP = 'ALYDASH_SANDBOX_PICKED_UP';
export const PICKUP_FAILED = 'ALYDASH_SANDBOX_PICKUP_FAILED';
// The repository, as `owner/name`, from the instance's tag.
export const REPOSITORY = 'ALYDASH_SANDBOX_REPOSITORY';

export const GIT_TOKEN_PATH = '/api/runner/sandboxed/git-token';
export const PAUSING_PATH = '/api/runner/sandboxed/pausing';
// ALYDAS-806. Where the machine says each step it begins, and how long it
// waits to be heard: one try, since what it says never decides the run.
export const STEP_PATH = '/api/runner/sandboxed/step';
// ALYDAS-808. The whole of what a step's report carries, built in one place
// so infra/sandbox/README.md can name every field of it and a test hold the
// two together (tests/what-leaves-the-machine.test.ts).
export function stepBody({ start, step, at, failed = false, line = null }) {
  return { start, step, at: at.toISOString(), ...(failed ? { failed: true, ...(line === null ? {} : { line }) } : {}) };
}
export const STEP_TIMEOUT_MS = 5_000;
// Gate 6 (2026-12-03). A suite's knob, read by `runner.mjs sandbox` alone: a
// desk that never answers is waited on for this long, a step.
export const STEP_TIMEOUT_KNOB = 'ALYDASH_SANDBOX_STEP_TIMEOUT_MS';
export const STEP_LINE_MAX = 300;
// Where first boot writes the instant it began (infra/sandbox/first-boot.sh),
// which is when installing began: the machine can say nothing before it has
// its token, so it says this after the pickup, with the true time.
export const BEGAN_FILE = '/opt/alydash-sandbox/first-boot-began';
export function beganOf(text) {
  const at = Date.parse(String(text ?? '').trim());
  return Number.isFinite(at) ? new Date(at) : null;
}
export const DONE_PATH = '/api/runner/sandboxed/done';

// What a run's token holds, as the desk mints it (runner-sandboxed's
// pickup.ts RUN_TOKEN_SCOPES; tests/sandboxed-token-posts-evidence.test.ts
// holds the two to each other).
// ALYDAS-1080, S2: and proposes items, the Phase 9 follow-ups.
export const RUN_TOKEN_SCOPES = Object.freeze(['heartbeat:AgentSession', 'raise:Ask', 'read:WorkItem', 'attach:Attachment', 'tick:Criterion', 'read:Run', 'propose:Proposal']);

const REPOSITORY_NAME = /^[A-Za-z0-9_-]+\/[A-Za-z0-9._-]+$/;
const isObject = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);
const text = (value) => (typeof value === 'string' ? value.trim() : '');

export const NOT_TOLD = 'This machine was not told its desk, its start or its repository.';
export const NO_ANSWER = 'This machine was handed no answer from the desk and no reason why.';
export const NOT_AN_ANSWER = "The desk's answer to the pickup could not be read, so there is nothing to run.";
export const ANOTHER_START = "The desk's answer to the pickup is for another start than this machine's.";

// The pickup as the command reads it out of its environment: the desk, the
// repository, the run's token and the start to run, or the one sentence that
// says why there is none. No sentence here holds a value of the answer.
export function pickupOf(env) {
  const failed = text(env?.[PICKUP_FAILED]);
  const desk = text(env?.ALYDASH_URL).replace(/\/+$/, '');
  const startId = text(env?.ALYDASH_RUN_START);
  const repository = text(env?.[REPOSITORY]);
  if (desk === '' || startId === '' || !REPOSITORY_NAME.test(repository)) return { ok: false, why: failed === '' ? NOT_TOLD : oneLine(failed) };
  if (failed !== '') return { ok: false, why: oneLine(failed) };
  const raw = text(env?.[PICKED_UP]);
  if (raw === '') return { ok: false, why: NO_ANSWER };
  let answer = null;
  try {
    answer = JSON.parse(raw);
  } catch {}
  const start = isObject(answer) ? startOf(answer) : null;
  if (!isObject(answer) || typeof answer.token !== 'string' || answer.token === '' || typeof answer.expiresAt !== 'string' || !isObject(answer.app) || start === null) {
    return { ok: false, why: NOT_AN_ANSWER };
  }
  if (typeof answer.app.id !== 'string' || typeof answer.app.name !== 'string') return { ok: false, why: NOT_AN_ANSWER };
  if (start.id !== startId) return { ok: false, why: ANOTHER_START };
  return {
    ok: true,
    desk,
    repository,
    token: answer.token,
    expiresAt: answer.expiresAt,
    app: { id: answer.app.id, name: answer.app.name },
    start,
    skill: typeof answer.start.skill === 'string' ? answer.start.skill : '',
  };
}

const oneLine = (value) => String(value).replace(/\s+/g, ' ').trim().slice(0, 300);

// The steps of a first boot, in order. A machine stopped part way goes on
// from the step it filed.
export const STEPS = Object.freeze(['new', 'cloned', 'ready', 'launching', 'launched']);

// The state file as read: `none` when there is no file (`text` null),
// `corrupt` when it is not this command's, else the state.
export function stateOf(fileText) {
  if (fileText === null || fileText === undefined) return { kind: 'none' };
  let state = null;
  try {
    state = JSON.parse(fileText);
  } catch {}
  const whole =
    isObject(state) &&
    state.v === 1 &&
    typeof state.start === 'string' &&
    typeof state.repository === 'string' &&
    typeof state.clone === 'string' &&
    typeof state.worktree === 'string' &&
    typeof state.session === 'string' &&
    (state.model === undefined || typeof state.model === 'string') &&
    STEPS.includes(state.step);
  return whole ? { kind: 'ok', state } : { kind: 'corrupt' };
}

// ALYDAS-1029, S2 (design D1). The model a machine launches and resumes its
// session on: the start's, else the one its state file kept (a resume whose
// pickup names none), else DEFAULT_MODEL. A machine never launches without one.
export function machineModel({ start, state }) {
  return modelOr(start?.model) ?? modelOr(state?.model) ?? DEFAULT_MODEL;
}

// The name the spawned session is told its model by.
export const RUN_MODEL = 'ALYDASH_RUN_MODEL';
// The session's environment with its model, set last, so a value the unit's
// environment held never stands in its place.
export const withRunModel = (env, model) => ({ ...env, [RUN_MODEL]: model });

// ALYDAS-1029, S2 (design D4, criterion 4). The pipeline's own command that
// logs a machine's pause or resume on the run's ledger, commits the run's
// board files and pushes them (the skill's `log --kind paused|resumed
// --commit`), for the phase the run waits at.
// ALYDAS-1029, Gate 6: `why`, when given, is the line's words in place of
// "machine <kind>".
export function machineLogArgs(held, kind, why = null) {
  return [PIPELINE_SCRIPT, '--root', held.root, 'log', held.slug, why ?? `machine ${kind}`, '--kind', kind, '--commit'];
}

// ALYDAS-1029, Gate 6 (the lead's ruling (a)). The pipeline's `hold` exits
// NOT_PUSHED when origin's branch could not be made to show the hold: it
// does not wait. A machine pauses on it as on a wait cut short, with this
// line on the ledger, and its own pause push (which holds the run's
// credential) carries the board to origin. Nothing is asked on the desk, so
// the desk's pass starts the machine again, and that boot runs `hold` again
// (the session is not run): it pushes before it waits.
//
// Gate 8 (desk D-1). When that `hold` cannot push either, at the same phase,
// the machine does not pause a second time (`notPushedAgain`): the run the
// item opens is ended with `holdNotPushedReply` (`heldRunEnd`) and the desk
// is told done, so a person reads why and the machine is not started again.
export const HOLD_NOT_PUSHED_EXIT = 7;
export const HOLD_NOT_PUSHED = 'The hold could not be pushed, so the machine paused.';

// Whether a carry that ended `why` at `phase` follows a pause the state file
// kept for the same reason at the same phase.
export function notPushedAgain({ paused, why, phase }) {
  return why === HOLD_NOT_PUSHED && paused?.why === HOLD_NOT_PUSHED && phase !== null && phase !== undefined && paused?.phase === phase;
}

// The ended beat for the run the pipeline beats for the held ledger (its
// slug, as pipeline.py beat_body names it, and its agent, AGENT_NAME there),
// with `reply` as the run's last reply: that is the run the item opens, and
// the page says the start's ending there once every run of it has ended.
const PIPELINE_AGENT = 'feature-pipeline';
export function heldRunEnd(held, start, reply) {
  return { run: held.slug, agent: PIPELINE_AGENT, statusLine: oneLine(`Phase ${held.n} · ended: the hold could not be pushed`), start, ended: true, reply };
}

// The words the pipeline's `hold` puts before git's reason on the run's log
// (pipeline.py say_hold_not_pushed).
const NOT_PUSHED_SAID = 'so origin does not show it held: ';
// The run's last reply when it is ended so: the reason from the pipeline's
// last line of it on the run's log for phase `n` (`events`, the ledger's
// events), else that none was recorded.
//
// Gate 8 (desk D-1, the lead's ruling b). `lost`, when the machine's own push
// was refused as well: git's reason (`wrapUp`'s "git refused the push" line,
// its secrets out), or '' when it gave none. The commits only on the machine
// go with it at the done, so the reply says so. The whole is held to the
// reply's REPLY_MAX code points, each reason cut to its share, so neither
// part is lost to the other.
export const REPLY_MAX = 280;
const LOST_SAID = ' Its last commits could not be pushed either, so they are lost with the machine: ';
const cutTo = (text, max) => {
  const points = [...text];
  return points.length <= max ? text : `${points.slice(0, Math.max(0, max - 1)).join('')}…`;
};
export function holdNotPushedReply(n, events, lost = null) {
  const note = (events ?? []).filter((event) => event?.phase === n && event.event === 'wrong' && typeof event.note === 'string' && event.note.includes(NOT_PUSHED_SAID)).at(-1)?.note ?? null;
  const reason = (note === null ? '' : oneLine(note.slice(note.indexOf(NOT_PUSHED_SAID) + NOT_PUSHED_SAID.length))) || 'no reason was recorded.';
  const opening = `The run stopped because its hold at phase ${n} could not be pushed to origin: `;
  if (lost === null) return cutTo(`${opening}${reason}`, REPLY_MAX);
  const refused = oneLine(lost) || 'git gave no reason.';
  const room = REPLY_MAX - [...opening].length - [...LOST_SAID].length - 1;
  const half = Math.floor(room / 2);
  const cut = cutTo(reason, Math.max(half, room - [...refused].length));
  const first = /[.!?…]$/.test(cut) ? cut : `${cut}.`;
  return `${opening}${first}${LOST_SAID}${cutTo(refused, room + 1 - [...first].length)}`;
}

// The one line said when that command failed. It never stops the pause or
// the resume.
export function machineLogFailed(kind, err) {
  const last = String(err ?? '').split('\n').map((line) => line.trim()).filter((line) => line !== '').at(-1) ?? 'it said nothing';
  return oneLine(`The machine could not record on the run's ledger that it ${kind}: ${last}`);
}

// A pause, in order: the line logged and committed, then the push, so the
// pushed branch says the machine paused. `log(args)` runs the pipeline and
// answers `{ ok, err }`; `push()` is the run's push. With no phase held
// there is no run to log on, and only the push is made.
// `say` is told the line, when there is one, before the push.
// ALYDAS-1029, Gate 6. `why` names the pause on its line (HOLD_NOT_PUSHED);
// and a line committed whose own push failed (the pipeline's exit
// NOT_PUSHED) is not a failure here, since the push that follows carries it.
export async function pauseInOrder({ held, log, push, say = () => {}, why = null }) {
  const line = held === null ? null : await logged(log, held, 'paused', why, true);
  if (line !== null) say(line);
  return { line, pushed: await push() };
}

// A boot that follows a pause (its state file records one), in order: the
// line logged and committed, then carry, which may spawn Claude. Once per
// boot, so the two never write the checkout at once.
export async function resumeInOrder({ state, held, log, carry, say = () => {} }) {
  const line = state?.paused !== undefined && state?.paused !== null && held !== null ? await logged(log, held, 'resumed') : null;
  if (line !== null) say(line);
  return { line, carried: await carry() };
}

const logged = async (log, held, kind, why = null, pushFollows = false) => {
  try {
    const answer = await log(machineLogArgs(held, kind, why));
    return answer?.ok || (pushFollows && answer?.code === HOLD_NOT_PUSHED_EXIT) ? null : machineLogFailed(kind, answer?.err);
  } catch (error) {
    return machineLogFailed(kind, error instanceof Error ? error.message : '');
  }
};

// The reason a start is failed with on a machine that was given no Claude
// sign-in: the stack's secret is empty, or could not be read or carried.
export const NO_SIGN_IN = "This machine could not read its Claude sign-in (is its value in the stack's secret?), so no session could be started and the run was ended.";
// Whether the unit's environment holds every name a session signs in with.
export const signedIn = (env) => SANDBOX_SESSION_ENV.every((name) => String(env?.[name] ?? '').trim() !== '');

export const STATE_UNREADABLE = "This machine's state file could not be read, so its run cannot be carried on.";
export const STATE_OF_ANOTHER = "This machine's state file is for another start, so its run cannot be carried on.";

// What the command does at a boot. `pickup` is `pickupOf`'s, `state` is
// `stateOf`'s, and `hold` is what the desk said of the hold the run waits
// at, asked only for a state whose session was launched: 'answered',
// 'waiting' (not answered, or the desk could not say), 'stopped' (its
// question expired, which is a stop) or 'none' (no phase waits).
//
//   refuse      the pickup failed: say its sentence once and shut down. The
//               desk's pass deletes the machine. Nothing is tried again.
//   first-boot  no state: clone, set up, launch.
//   fail        the state cannot be trusted: close the start with the
//               reason, tell the desk done, shut down.
//   set-up      stopped while it was being set up: go on from that step.
//   resume      the hold was answered: the same session carries on.
//   wait        not answered: wait SELF_STOP_MS again, then pause again.
//   finish      stopped or over: wrap up, tell the desk done, shut down.
//   carry       launched and nothing held: the carry rules decide.
//   gave-up     `gaveUp`: the unit gave up on the command, at this boot or
//               one before it (the mark is on disk). No session is launched
//               or resumed: the run is ended with the reason, what there is
//               is pushed, the desk is told done, and the machine shuts down.
export function bootDecision({ pickup, state, hold, gaveUp = false }) {
  if (!pickup?.ok) return { act: 'refuse', says: pickup?.why ?? NO_ANSWER };
  if (gaveUp === true) return { act: 'gave-up', says: gaveUpReason() };
  if (state.kind === 'none') return { act: 'first-boot', says: '' };
  if (state.kind !== 'ok') return { act: 'fail', says: STATE_UNREADABLE };
  if (state.state.start !== pickup.start.id || state.state.repository !== pickup.repository) return { act: 'fail', says: STATE_OF_ANOTHER };
  if (state.state.ended === 'done' || state.state.ended === 'failed') return { act: 'finish', says: '' };
  // Filed as being launched and no further: launched or not, it is not
  // launched a second time (the laptop worker's rule, lostAtLaunch).
  if (STEPS.indexOf(state.state.step) < STEPS.indexOf('launching')) return { act: 'set-up', says: '' };
  if (hold === 'answered') return { act: 'resume', says: '' };
  if (hold === 'waiting') return { act: 'wait', says: '' };
  if (hold === 'stopped') return { act: 'finish', says: '' };
  return { act: 'carry', says: '' };
}

// How long into a hold the machine stops itself: SELF_STOP_MS, or the knob
// when it is a positive number.
export function selfStopMs(env) {
  const knob = Number(text(env?.[SELF_STOP_KNOB]) === '' ? Number.NaN : env[SELF_STOP_KNOB]);
  return Number.isFinite(knob) && knob > 0 ? knob : SELF_STOP_MS;
}

const positive = (env, knob, otherwise) => {
  const given = Number(text(env?.[knob]) === '' ? Number.NaN : env[knob]);
  return Number.isFinite(given) && given > 0 ? given : otherwise;
};
// The status line of the run a machine opens for its start before the
// repository's setup runs (runner.mjs sandbox): the desk then sees a run
// joined, and holds the item for it as it does for any live run.
export const SETTING_UP = 'Claude Code · setting up the repository';
export const setupLimitMs = (env) => positive(env, SETUP_LIMIT_KNOB, SETUP_LIMIT_MS);
export const gitTokenRetryMs = (env) => positive(env, GIT_TOKEN_RETRY_KNOB, GIT_TOKEN_RETRY_MS);
export const stepTimeoutMs = (env) => positive(env, STEP_TIMEOUT_KNOB, STEP_TIMEOUT_MS);

// What the credential helper says on its error output when the desk gave no
// GitHub access, and what a failed clone's reason is read from: git prints
// the helper's line and then its own "could not read Username", which says
// nothing of why.
export const HELPER_SAYS = 'alydash-sandbox: ';
export function cloneFailed(err) {
  const said = String(err ?? '').split('\n').map((line) => line.trim()).filter((line) => line !== '');
  const helper = said.find((line) => line.startsWith(HELPER_SAYS));
  const why = helper !== undefined ? helper.slice(HELPER_SAYS.length) : (said.find((line) => /^(fatal|error): /.test(line)) ?? said.at(-1) ?? 'git said nothing.');
  return `The repository could not be cloned on the machine: ${why}`;
}

// The reason a start is failed with when the setup ran past its limit.
export function setupTimedOut(ms) {
  const minutes = ms / 60_000;
  const long = minutes >= 1 ? `${Math.round(minutes)} minutes` : `${Math.round(ms / 1000)} seconds`;
  return `The repository's scripts/sandbox-setup.sh did not finish on the machine in ${long}, so it was stopped.`;
}

// What follows the way a carry ended (runner.mjs carry's `ended`): `pause`
// when the hold was still unanswered at the end of the wait, and `finish`
// for every other end, which is a run that is over on this machine.
export function afterCarry(ended) {
  return ended === 'paused' ? 'pause' : 'finish';
}

// ALYDAS-780, after the first real machine (2 December 2026). The machine
// sat at a hold for 26 minutes and never stopped itself. Measured that day
// with claude 2.1.333, the version machines install: a headless session
// (`claude -p`) whose turn ended with a command still running in the
// background does not exit. It stays alive for as long as the command runs
// and is then given another turn. At a hold that command is the pipeline's
// `hold`, which runs until a person answers, so the session's process never
// ended, the command never got past waiting on it, and the wait of
// SELF_STOP_MS never began. (lib/runner.mjs and lib/carry-on.mjs say a
// headless session is over when its turn ends, measured on 2.1.332. On
// 2.1.333 its turn ends and its process stays.)
//
// So while the session it launched is alive, the command looks for a session
// that is at a hold with its turn over, and ends that session's process
// group, the background `hold` with it. What follows is what followed a
// session that ended at a hold by itself: carry waits at the hold.
//
// Whether the turn is over is read from what the session's own hook wrote,
// and both of these must hold beside a phase held on the ledger:
//
//   - the end record of a Stop is there and is this session's
//     (`sessions/<session>.last.json`): a turn of it has ended;
//   - the session's state says idle (`sessions/<session>.json`): the hook
//     sets it at a Stop and clears it at every prompt, wake and tool call
//     (lib/session.mjs decide), so idle beside an end record says the last
//     thing the session did was end a turn. An end record left by an earlier
//     turn, with a new turn under way, reads as not idle.
//
// The record's time is not compared with the time the phase was blocked.
// `hold` runs in the background and pushes the branch and asks the desk
// before it blocks the phase, so the Stop of the turn that ran it can come
// first, and a rule that wanted the Stop after the block would then never
// end the session: the machine would sit as it did. The record's list of
// running commands is not asked for either, since a Stop that listed none
// beside a live session and a held phase is still a turn that is over.
// Where the two disagree this rule ends the session, which costs a turn that
// carry starts again with the answer, and never leaves a machine running.
export function turnOverAtHold({ held, record, state, session }) {
  if (held === null || held === undefined) return false;
  return turnEnded({ record, state, session });
}
// The two of them that are the session's own, with nothing asked of a hold:
// what the machine says of the session it watches (`watchSays`).
export function turnEnded({ record, state, session }) {
  if (typeof session !== 'string' || session === '') return false;
  if (record === null || typeof record !== 'object' || record.session !== session) return false;
  if (state === null || typeof state !== 'object' || state.sessionId !== session) return false;
  return state.idle === true;
}
// How often the command looks, and how long the session must have been seen
// that way before it is ended: a session that exits at its hold by itself
// (claude before 2.1.333) is on its way out, its SessionEnd hook running,
// and is not signalled in the middle of it.
export const HOLD_LOOK_MS = 1_000;
export const HOLD_SETTLE_MS = 3_000;
// How long a session asked to end (SIGTERM) is given before it is killed.
export const HOLD_END_GRACE_MS = 10_000;

// ALYDAS-780, after the second real machine (3 December 2026). The rule
// above ended the session and the machine stopped five minutes later, as
// designed, but 26 minutes after the question and not six: the question
// reached the desk at 12:48 UTC and the session's turn did not end until
// 13:09 (best guess: it waited on `hold` in the foreground through two
// ten-minute command timeouts). So the machine no longer waits for the turn
// to end. A question that has been open for HOLD_OPEN_MS ends the session
// whatever the session is doing, and the machine waits at the hold itself.
//
// "Open" is a phase held on the ledger with its Ask recorded on it
// (`hold.ask`), and not the held phase alone. Read in pipeline.py's
// cmd_hold on 3 December 2026: `hold` blocks the phase first (the ledger is
// saved blocked), then pushes the branch when it had not pushed already,
// beats, and only then asks the desk, waiting out a desk that answers 429;
// the Ask's id is written on the ledger once the desk has taken it. So a
// phase can read as held for as long as that takes with no question on the
// desk and the branch not pushed, and a count from the held phase could end
// a session before anyone had anything to answer. The Ask's id on the ledger
// says both happened.
//
// The time is counted from the look that first saw that question, by the
// machine's own clock. The ledger does hold a time (the phase's `ended`, the
// instant it was blocked), and it is not used: it is the block and not the
// question, which can come much later, and a `hold` run again on a phase
// that is blocked already stamps nothing, so that time can be as old as the
// first hold was. A hold that is answered, a phase no longer held, or
// another question (the next attempt's) is no longer that question: the
// count starts again from nothing, and nothing is ended.
export const HOLD_OPEN_MS = 60_000;
// A suite shortens the time with this. Only `runner.mjs sandbox` reads it.
export const HOLD_OPEN_KNOB = 'ALYDASH_SANDBOX_HOLD_OPEN_MS';
export const holdOpenMs = (env) => positive(env, HOLD_OPEN_KNOB, HOLD_OPEN_MS);

// One look of the watcher, as a rule: `before` is what the look before it
// answered (null at the first), `held` is lib/runner.mjs heldPhase's, `ask`
// the Ask's id on that phase's hold or nothing, `turnOver` is
// `turnOverAtHold`'s, `now` the clock. Answers what to hand the next look
// (since when the turn has been seen over, and which question has been seen
// open since when) and `end`: null, or why the session is ended now.
//
//   turn-over      the fast path, as it was: the turn seen over at a held
//                  phase for `settleMs`.
//   question-open  the same question seen open for `openMs`, the session
//                  still in a turn.
//
// Both at one look is said as the turn being over.
export function holdLook(before, { held, ask, turnOver, now }, { settleMs = HOLD_SETTLE_MS, openMs = HOLD_OPEN_MS } = {}) {
  const isHeld = held !== null && held !== undefined;
  const key = isHeld && typeof ask === 'string' && ask !== '' ? `${held.slug}:${held.n}:${held.attempt}:${ask}` : null;
  const turnOverSince = isHeld && turnOver === true ? (before?.turnOverSince ?? now) : null;
  const open = key === null ? null : before?.open?.key === key ? before.open : { key, since: now };
  const end = turnOverSince !== null && now - turnOverSince >= settleMs ? 'turn-over' : open !== null && now - open.since >= openMs ? 'question-open' : null;
  return { turnOverSince, open, end };
}
// What the machine prints as it ends a session at a hold: which of the two it was.
export function endsAtHoldSays(end, { n, openMs = HOLD_OPEN_MS }) {
  if (end === 'question-open') {
    return `Phase ${n} waits on the desk and its question has been open for ${Math.round(openMs / 1000)} seconds while the session was still busy, so the machine ends the session and waits at the hold itself.`;
  }
  return `Phase ${n} waits on the desk and the session's turn is over, but its process has not ended, so the machine ends it and waits at the hold itself.`;
}

// ALYDAS-780, after the second real machine (3 December 2026). Nobody could
// say what the machine saw in those 21 minutes: its console is the only view
// inside one. So while a session runs the machine prints one line every
// WATCH_SAYS_MS, with a phase held and with none. The line is fixed words
// and whole numbers: a phase is its number, never the run's name, and
// nothing of a prompt, a tool's input, a token or a ledger's words is in it.
export const WATCH_SAYS_MS = 60_000;
// A suite shortens the minute with this. Only `runner.mjs sandbox` reads it.
export const WATCH_SAYS_KNOB = 'ALYDASH_SANDBOX_WATCH_SAYS_MS';
export const watchSaysMs = (env) => positive(env, WATCH_SAYS_KNOB, WATCH_SAYS_MS);
// `held` is heldPhase's, `asked` whether its Ask is on the ledger,
// `turnEnded` is `turnEnded`'s, and `hookAgoS` the seconds since the
// session's hook last wrote its state (null when it has written none).
export function watchSays({ held, asked, turnEnded: ended, hookAgoS }) {
  const question = asked === true ? 'its question is on the desk' : 'its question is not on the desk yet';
  const attempt = Number.isInteger(held?.attempt) ? `attempt ${held.attempt}, ` : '';
  const phase =
    held === null || held === undefined ? 'no phase is held' : Number.isInteger(held.n) ? `phase ${held.n} is held (${attempt}${question})` : `a phase is held (${question})`;
  const hook = Number.isFinite(hookAgoS) && hookAgoS >= 0 ? `its last hook event was ${Math.round(hookAgoS)} seconds ago` : 'it has run no hook yet';
  return `Watching the session: ${phase}, its turn has ${ended === true ? 'ended' : 'not ended'}, and ${hook}.`;
}

// The names a sandbox session is given beyond the laptop's list: the one
// Claude Code signs in with, which the unit's environment holds.
export const SANDBOX_SESSION_ENV = Object.freeze(['CLAUDE_CODE_OAUTH_TOKEN']);
// Never a session's, whatever a list names: the pickup's answer holds the
// run's token, which a session reads from the credential store. And no GitHub
// token (ALYDAS-1049): the plugin's `gh` uses one it is handed, so one that
// stood here would be used past its hour.
const NEVER = [PICKED_UP, PICKUP_FAILED, 'GH_TOKEN'];

// The environment of a sandbox session, and of the wait at its holds. The
// laptop's own rule (lib/runner.mjs claudeEnv: the short list, the names
// ALYDASH_RUNNER_ENV lists, the five of the start, the two Bash limits),
// with four things of a machine's:
//
//   - ALYDASH_RUN_STATES_BUDGET=1 for a start with a budget, so the
//     session's hook states that budget on its beats (lib/session.mjs
//     statedBudgetOf): the machine's own run joined the start first, and the
//     desk would give the session's run the app's default;
//   - CLAUDE_CODE_OAUTH_TOKEN is named on the list handed on, so the
//     session and every session resumed from it are given the sign-in;
//   - ALYDASH_RUN_WRAP_UP=1, since the command pushes and then closes the
//     run itself, as its last step;
//   - `shims` first on PATH, the folder of the plugin's own `gh`, which asks
//     the desk for the hour's GitHub token each time it is run without one.
//
// Anything else the unit's environment holds is not passed.
export function sandboxEnv(base, { credentials, start, desk, shims }) {
  const listed = String(base?.ALYDASH_RUNNER_ENV ?? '').split(',').map((name) => name.trim()).filter((name) => name !== '');
  const names = [...new Set([...listed, ...SANDBOX_SESSION_ENV])];
  const from = { ...base, ALYDASH_RUNNER_ENV: names.join(',') };
  for (const name of NEVER) delete from[name];
  const env = claudeEnv(from, { credentials, start, desk });
  delete env[STATES_BUDGET];
  if (env.ALYDASH_RUN_BUDGET !== '') env[STATES_BUDGET] = '1';
  return { ...env, PATH: pathWith(shims, base?.PATH), [WRAP_UP_FOLLOWS]: '1' };
}

// ALYDAS-1110. A PATH's folders, and one with `first` ahead of the rest, once.
// Parted by what the system parts them by: a colon, and on Windows, where a
// folder's own name holds one, a semicolon.
export const foldersOf = (path, parting = delimiter) => String(path ?? '').split(parting).filter((dir) => dir !== '');
export const pathWith = (first, path, parting = delimiter) => [first, ...foldersOf(path, parting).filter((dir) => dir !== first)].join(parting);

// The plugin's own `gh`: this script's `gh` command, handed the real one and
// what it was asked. Run by the Node at hand, with no shell (ALYDAS-1110), and
// in the process it was started as, so a signal to it is a signal to the call.
export const ghShim = ({ node, script, path, real }) =>
  `#!${node}\nprocess.argv = [process.execPath, ${JSON.stringify(path)}, 'gh', ${JSON.stringify(real)}, ...process.argv.slice(2)];\nimport(${JSON.stringify(script)});\n`;

// The repository's address on GitHub. No token is ever part of it.
export const cloneUrlOf = (repository) => `https://github.com/${repository}.git`;

// The scheme and host an address is asked at, as git's credential
// configuration is keyed: `https://github.com`.
export function credentialScope(url) {
  try {
    const parsed = new URL(String(url));
    return parsed.protocol === 'https:' || parsed.protocol === 'http:' ? `${parsed.protocol}//${parsed.host}` : null;
  } catch {
    return null;
  }
}

// Whether the helper answers what git asked: only a `get`, and only for the
// one scheme and host the clone is from (`scope`). git tells every helper of
// a credential that worked (`store`) or did not (`erase`): neither is
// answered, and nothing is kept.
export function credentialWanted(operation, input, scope) {
  if (operation !== 'get') return false;
  const asked = Object.fromEntries(
    String(input ?? '')
      .split('\n')
      .map((line) => line.replace(/\r$/, ''))
      .filter((line) => line.includes('='))
      .map((line) => [line.slice(0, line.indexOf('=')), line.slice(line.indexOf('=') + 1)]),
  );
  return typeof asked.protocol === 'string' && typeof asked.host === 'string' && `${asked.protocol}://${asked.host}` === scope;
}

// The answer in git's credential format, or null for a token the format
// cannot carry on one line.
export function credentialLines(token) {
  if (typeof token !== 'string' || token === '' || /[\u0000-\u001f\u007f]/.test(token)) return null;
  return `username=x-access-token\npassword=${token}\n`;
}

// What shuts the machine down. On a machine it is the one command the unit's
// user may run as root (infra/sandbox/first-boot.sh, its sudoers line). The
// knob names a stand-in. Anywhere else there is nothing to run: a laptop is
// never shut down by this.
export function shutdownCommand(env, platform) {
  const knob = text(env?.[SHUTDOWN_KNOB]);
  if (knob !== '') return isAbsolute(knob) ? [knob] : null;
  return platform === 'linux' ? ['sudo', '-n', '/usr/sbin/shutdown', '-h', 'now'] : null;
}

// The reason a start is failed with when the repository's own setup failed:
// its exit and the last line it wrote, cut to what a run's reply carries.
// A sentence that is safe to say and to send: the run's own token is taken
// out, and so is anything shaped like a token, since a reason can end in a
// line a repository's setup or git printed. GitHub's tokens, a Claude
// sign-in, a desk token, and what follows `Bearer` or `Basic` in a header.
export function withoutTokens(text, token) {
  return withoutTokenShapes(withoutSecrets(text, token));
}

// ALYDAS-806. The machine's last line, for a step that failed: the last line
// that says anything, with each secret the machine holds taken out, then
// every token by its shape, then cut. The desk scrubs and cuts it again.
//
// Gate 8 (2026-12-03, security S1). A terminal's escape sequences are taken
// out whole and first: a token after a colour code was the middle of a word
// to every shape, a held secret a code splits was not its value, and a line
// that is only a colour's reset says nothing.
export function stepLine(text, secrets = []) {
  const last = withoutEscapes(String(text ?? '')).split('\n').map((line) => line.trim()).filter((line) => line !== '').at(-1);
  if (last === undefined) return null;
  let out = last;
  for (const secret of secrets) out = withoutSecrets(out, secret);
  // ALYDAS-806 (2026-12-03). By character, as the desk cuts it again: a cut
  // by UTF-16 unit ended the line on half of one.
  return [...withoutTokens(out, '')].slice(0, STEP_LINE_MAX).join('');
}

export function setupFailed(code, tail) {
  const said = String(tail ?? '').split('\n').map((line) => line.trim()).filter((line) => line !== '');
  const how = Number.isInteger(code) ? `exit ${code}` : 'it did not finish';
  const head = `The repository's scripts/sandbox-setup.sh failed on the machine (${how})`;
  const last = said.at(-1);
  return (last === undefined ? `${head}.` : `${head}: ${last}`).slice(0, REPLY_LINE_MAX);
}

// The reason a start is failed with when Claude Code ended before its
// session finished a turn: a sign-in it could not use, an account over its
// usage, a crash at launch. Its exit, what a person can check, and the end of
// what it printed, as much as a run's reply carries: the log itself goes with
// the machine. `tail` is handed over with its tokens taken out already
// (`withoutTokens`), so a cut never leaves half of one.
export function sessionDied(code, tail) {
  const how = Number.isInteger(code) ? `exit ${code}` : 'it was killed';
  const head = `Claude Code ended on the machine before its session finished a turn (${how}). Check the Claude sign-in in the stack's secret, and the account's usage.`;
  const said = String(tail ?? '').replace(/\s+/g, ' ').trim();
  if (said === '') return `${head} It printed nothing.`;
  const lead = `${head} It last printed: `;
  const room = REPLY_LINE_MAX - lead.length;
  return `${lead}${said.length > room ? `...${said.slice(-(room - 3))}` : said}`;
}
