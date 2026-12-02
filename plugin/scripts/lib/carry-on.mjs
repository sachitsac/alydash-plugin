// ALYDAS-752, S2. Carrying a session on. A headless session (`claude -p`) is
// over when its turn ends, and on GitHub Actions the action ends it at the end
// of its first turn. So a session a runner started that began its test suite
// in the background and ended its turn to wait was simply over, and the
// command died with it. These are the rules for resuming such a session; the
// hook (hook.mjs) and the runner (runner.mjs carry, and the laptop worker) are
// the I/O.
//
// At every Stop the hook writes a small end record beside the session's state
// file, `sessions/<session>.last.json`: what a Stop hook is handed that the
// state does not keep. Measured on 30 November 2026 with claude 2.1.332, a
// Stop hook's input has `background_tasks`, a list of
// `{ id, type, status, description, command }`, and `last_assistant_message`,
// the whole last reply. The record keeps each running command's id and type,
// and whether the reply ended with the line a run that cannot finish is asked
// for. It keeps no command's text and none of the reply.
//
// A session is resumed only when all of this holds (`carryOnReason`):
//
//   - a runner started it (ALYDASH_RUN_START was set for it);
//   - no person stopped its run, it was not turned away by the run cap, and it
//     is not held over its budget;
//   - no pipeline phase waits on a hold, which has its own path (runner.mjs
//     carry waits at it);
//   - at its last Stop, a shell command of its own was still running;
//   - its last reply did not end with the `Could not finish: ` line;
//   - it has been carried on fewer than CARRY_ON_TRIES times.
//
// A session that ended early with nothing of its own running is not resumed.
//
// ALYDAS-780, after the first real machine (2 December 2026). A correction
// to the first lines above, which were measured on claude 2.1.332. On
// 2.1.333 a headless session whose turn ended with a command still running
// in the background does not exit: its process stays for as long as the
// command runs, and it is then given another turn. The end record is written
// at the Stop all the same, and a sandbox machine reads it, beside the
// state's `idle`, to tell a session whose turn is over at a hold from one
// still at work (lib/sandbox.mjs turnOverAtHold). These rules are unchanged.

import { COULD_NOT_FINISH } from './could-not-finish.mjs';
import { diedBeat, runStartOf } from './session.mjs';

// How many times one session is carried on. The third end with its command
// still running gives up, and says so on the run.
export const CARRY_ON_TRIES = 2;

export const GAVE_UP = 'Carried on twice and it ended each time with its own command still running. Stopped here.';

// Why a session is not resumed, in the order they are asked. `resume` is the
// one answer that resumes it.
export const CARRY_ON_REASONS = Object.freeze([
  'no-record',
  'stopped',
  'capped',
  'budget',
  'not-a-runner-start',
  'held',
  'no-new-stop',
  'could-not-finish',
  'nothing-running',
  'gave-up',
]);

// The kind of background task that counts. A shell command is what the
// criterion names, the one kind measured, and the one the resumed session can
// be told to check on. A monitor is a watcher that is left running by design,
// so every session that left one would be resumed twice and then given up on.
// A subagent is not a command, cannot be checked on the same way, and its
// type's name was never measured.
const COUNTS = 'shell';
const TASK_ID = /^[A-Za-z0-9_.:-]{1,80}$/;

const isObject = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);

// The session's own shell commands still running, as a Stop hook's
// `background_tasks` lists them: each one's id and type, and no more.
export function runningOf(tasks) {
  if (!Array.isArray(tasks)) return [];
  return tasks
    .filter((task) => isObject(task) && task.type === COUNTS && task.status === 'running' && typeof task.id === 'string' && TASK_ID.test(task.id))
    .map((task) => ({ id: task.id, type: task.type }));
}

// Whether a reply ends with a line that starts with the marker. `text` is the
// whole reply (a Stop hook's `last_assistant_message`), never the opening the
// desk is sent.
export function saidCouldNotFinish(text) {
  if (typeof text !== 'string') return false;
  const lines = text.split('\n').map((line) => line.replace(/\r$/, '')).filter((line) => line.trim() !== '');
  return lines.length > 0 && lines.at(-1).startsWith(COULD_NOT_FINISH);
}

// What the hook writes: at a Stop, what that Stop saw; on any other hook (a
// stop from the desk heard there), the record before it with the state's
// stopped, capped and held said again. `given` is the start a runner set for
// the session (null for one a person started), the record already there, and
// the time. The count of carry-ons is kept from the record before, which
// runner.mjs adds to (`carriedOn`), while it is this session's.
export function endRecord(input, state, given = {}) {
  const session = String(input?.session_id ?? state?.sessionId ?? '');
  const before = isObject(given.before) && given.before.session === session ? given.before : null;
  const atStop = input?.hook_event_name === 'Stop';
  const tries = Number.isInteger(before?.tries) && before.tries > 0 ? before.tries : 0;
  return {
    session,
    at: Number.isFinite(given.now) ? given.now : Date.now(),
    start: typeof given.start === 'string' && given.start !== '' ? given.start : null,
    running: atStop ? runningOf(input.background_tasks) : runningOf(before?.running?.map((task) => ({ ...task, status: 'running' }))),
    couldNotFinish: atStop ? saidCouldNotFinish(input.last_assistant_message) : before?.couldNotFinish === true,
    stopped: state?.stopped === true,
    capped: state?.capped === true,
    held: state?.held === true,
    tries,
    // A Stop is a new end; anything else leaves what carry did with it.
    used: atStop ? false : before?.used === true,
  };
}

// `resume`, or why not. `facts.held` is whether a phase of the run's ledger
// waits on a hold, which the caller reads (lib/runner.mjs heldPhase): it must
// be said, and anything but false reads as held.
export function carryOnReason(record, facts) {
  if (!isObject(record)) return 'no-record';
  if (record.stopped === true) return 'stopped';
  if (record.capped === true) return 'capped';
  if (record.held === true) return 'budget';
  if (typeof record.start !== 'string' || record.start === '') return 'not-a-runner-start';
  if (facts?.held !== false) return 'held';
  // Carry already resumed the session on this record, and no Stop has come
  // since: the resumed session died before one, and what it left is not known.
  if (record.used === true) return 'no-new-stop';
  if (record.couldNotFinish === true) return 'could-not-finish';
  if (!Array.isArray(record.running) || record.running.length === 0) return 'nothing-running';
  if (!Number.isInteger(record.tries) || record.tries < 0 || record.tries >= CARRY_ON_TRIES) return 'gave-up';
  return 'resume';
}

// The line the run is closed with when carrying on gave up, or null.
export function gaveUp(record, facts) {
  return carryOnReason(record, facts) === 'gave-up' ? GAVE_UP : null;
}

// Whether the SessionEnd hook leaves the run open: the session is about to be
// carried on, or would be but for the bound. Either way the runner closes the
// run, with the give-up line when it gave up, so the hook sends no ended beat.
export function leavesOpen(record, facts) {
  const why = carryOnReason(record, facts);
  return why === 'resume' || why === 'gave-up';
}

// ALYDAS-752, S3 follow-up. On GitHub Actions the job's last step
// (`runner.mjs wrap-up`) pushes what the session committed and then closes
// the run, so its closing beat says what origin has. A run the hook ended at
// SessionEnd was closed before that push, saying not pushed, and its state
// and end record went with it, a person's stop among them. So run.yml tells
// each session it runs that the step follows, with ALYDASH_RUN_WRAP_UP=1,
// and the hook of a session told so sends no ended beat at SessionEnd and
// keeps its state and its end record. Only for a session a runner started
// (ALYDASH_RUN_START), and not while a phase waits on a hold: a session that
// ended at a hold ends its own run as it always did. The laptop worker never
// sets the name (lib/runner.mjs claudeEnv), so nothing changes there.
// `facts.held` must be said, and anything but false reads as held.
export const WRAP_UP_FOLLOWS = 'ALYDASH_RUN_WRAP_UP';
export function leftForWrapUp(env, facts) {
  return String(env?.[WRAP_UP_FOLLOWS] ?? '') === '1' && runStartOf(env) !== null && facts?.held === false;
}

// The record once the runner has resumed the session on it.
export function carriedOn(record) {
  return { ...record, tries: (Number.isInteger(record?.tries) && record.tries > 0 ? record.tries : 0) + 1, used: true };
}

// The resumed session's one prompt. F7 of the fix pass after Gate 8: it
// never orders the command run again in the foreground, since Claude Code
// refuses a foreground sleep chain and a server never finishes. It asks what
// the command came to, a re-run and a wait only for one that finishes.
export function carryOnPrompt(_record) {
  return (
    'Your turn ended while a command of your own was still running in the background, and the command ended with it. ' +
    'Nobody is at the keyboard, and ending your turn ends the session. First check what that command came to. ' +
    'Run it again and wait for it only if it is one that finishes, such as a test suite or a build; a server or a watcher never finishes, so do not wait on one. ' +
    'Then finish the work you were given: commit it, push the branch and open the pull request. ' +
    `If you cannot finish, end your last reply with one line that starts with "${COULD_NOT_FINISH}" and says why.`
  );
}

// The beat that closes a run nobody else will: the session's last beat, ended
// (lib/session.mjs diedBeat, with its rules for a run already ended, stopped
// or never shown), with the git facts the runner read, and `reply` as the
// run's last reply when there is one to say (the give-up line). The line is
// the runner's own sentence, not the session's text, so it goes whatever
// ALYDASH_SEND_PROMPT says.
//
// F3 of the fix pass after Gate 8. With `afterStop`, a run a person stopped
// has one too: its stop's ended beat went before the job's last step pushed,
// with the facts of then, and this one says what origin has now. A run
// turned away by the run cap, or with no run to name, still has none.
//
// F4 of the fix pass after Gate 8. With `prUrl`, the address of the pull
// request the runner found for the run (gh's `url`), so the desk's grace for
// a run's own word applies: `prUrl` on the heartbeat body, which the desk
// takes when it starts with http:// or https://, is plain text, and is at
// most PR_URL_MAX long (runs' heartbeat-body.ts). Anything else is left off.
export const PR_URL_MAX = 2_000;
const CONTROL = /[\u0000-\u001f\u007f-\u009f\u2028\u2029]/;
export function prUrlOf(value) {
  if (typeof value !== 'string') return null;
  const url = value.trim();
  return url.length <= PR_URL_MAX && /^https?:\/\/\S/.test(url) && !CONTROL.test(url) ? url : null;
}
export function closingBeat(state, git, start = null, reply = null, { afterStop = false, prUrl = null } = {}) {
  const given = afterStop === true && state !== null && typeof state === 'object' && state.stopped === true ? { ...state, stopped: false } : state;
  const body = diedBeat(given, git, start);
  if (body === null) return null;
  if (typeof reply === 'string' && reply !== '') body.reply = reply;
  const url = prUrlOf(prUrl);
  if (url !== null) body.prUrl = url;
  return body;
}
