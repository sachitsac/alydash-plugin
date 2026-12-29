// ALYDAS-127, S5 (design D5). The laptop runner's rules: what `/alydash:runner`
// checks before it starts a worker, and what the worker (`runner.mjs work`)
// does with each start the desk hands it. The worker is the loop and the
// processes; this file is what it decides, kept pure where it can be, so
// tests/plugin/runner.test.ts can hold it.
//
// For each start the desk hands over (`POST /api/runner/laptop/claim`, the
// laptop runner module's long-poll), the worker:
//
//   1. dedupes it by its id: delivery is at least once (a claim the desk does
//      not hear acknowledged goes back to the queue after two minutes), so a
//      start this laptop already began is acknowledged again, never begun
//      twice (`firstDelivery`);
//   2. makes a worktree beside the repository, `../<repo>-<start>`, from
//      origin's default branch (`worktreePath`);
//   3. names the session up front (a uuid; Ask ddad76ac, amendment 45) and
//      acknowledges the start with it (`POST /api/runner/laptop/claimed`)
//      before anything runs (ALYDAS-511, design D5): the desk's answer says
//      whether to launch, try again, or let the start go (`ackOutcome`);
//   4. on a 200, runs Claude Code there on the person's own subscription,
//      `claude -p "<prompt>" --permission-mode auto --session-id <uuid>`,
//      with a named list of variables and no more (ALYDAS-711): SESSION_ENV,
//      what the person lists in ALYDASH_RUNNER_ENV, the five the worker
//      sets for the session's hooks and the pipeline, and Claude Code's two
//      Bash time limits at 30 minutes (`claudeEnv`);
//   5. stops the process once the run has ended: the session's own hook
//      records the desk's stop in its state file (lib/session.mjs
//      applyReply, `stopped`), and `runEnded` reads it.

import { basename, dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { imagesOf } from './images.mjs';

// The scope a start is claimed with, the laptop runner module's grant
// (connect.mjs RUNNER_SCOPE, which connect asks for).
export const RUNNER_SCOPE = 'claim:RunStart';

// Seconds the worker asks the desk to hold a claim while nothing is pending
// (`{ "wait": 25 }`; the desk holds none unless asked).
export const CLAIM_HOLD_S = 25;
// Seconds the worker gives the desk to answer a claim: the desk holds it up
// to 25 s, and the route may take 30.
export const CLAIM_TIMEOUT_MS = 35_000;
// A claim answered sooner than this (nothing pending on a desk that does not
// hold, or a refusal) is not asked again before it is up.
export const CLAIM_MIN_MS = 2_000;
// After a desk that could not be reached.
export const CLAIM_BACKOFF_MS = 15_000;
// How often the worker looks at its running sessions.
export const RUNNER_TICK_MS = 2_000;
// The desk's ACK_WINDOW_MS (runs' run-start-state.ts), copied: how long from
// the claim an acknowledgement the desk did not answer is tried again.
export const ACK_WINDOW_MS = 2 * 60 * 1000;
// Between two tries of an acknowledgement.
export const ACK_RETRY_MS = 5_000;

// The desk's START_ID (runs' run-start-state.ts), copied: an id it would
// never hand out is never made into a path.
const START_ID = /^[A-Za-z0-9_-]{1,100}$/;

export const NOT_A_REPO = 'Run /alydash:runner inside the GitHub repository of an app on your desk.';
export const NOT_CONNECTED = 'This repository is not connected to a desk. Run /alydash:connect first, then /alydash:runner.';
export const RECONNECT =
  'This connection cannot take work from the desk: it was made before the laptop runner. Reconnect with /alydash:connect, then run /alydash:runner again.';
// What the person reads when the worker starts. It says the session's
// variables are a named list (ALYDAS-711), since a session that cannot sign in
// for want of one fails where nobody is looking; commands/runner.md says the same.
export const runnerStarted = (appName, desk) =>
  `The laptop runner is taking work for ${oneLine(appName)} from ${desk}. Each start runs as a Claude Code session in a worktree beside this repository. A session is given a named list of variables, not your whole shell: if it needs another (the one Claude Code signs in with, for example), list its name in ALYDASH_RUNNER_ENV before you start the runner. Stop it with /alydash:runner stop.`;
export const runnerAlready = (appName, desk) => `The laptop runner is already taking work for ${oneLine(appName)} from ${desk}.`;
export const RUNNER_STOPPED = 'The laptop runner stopped taking work here. Sessions it started carry on until they end.';
export const RUNNER_NOT_RUNNING = 'No laptop runner is taking work here.';

const oneLine = (text) => String(text).replace(/\s+/g, ' ').trim();

// Whether a stored connection may claim a start: its filed scopes name the
// runner's. Strict, unlike the hook's reading of scopes: an entry from before
// connect filed its scopes was made before this scope existed, so it lacks it.
export function holdsRunnerScope(entry) {
  const scopes = entry?.scopes;
  return Array.isArray(scopes) && scopes.includes(RUNNER_SCOPE);
}

// The key a repository's worker files are kept under, in the plugin's data
// directory: `owner/name` in lower case, with no separator a path would read.
export function repoKey(repo) {
  return String(repo).toLowerCase().replace(/[^a-z0-9._-]+/g, '__');
}

// ALYDAS-1029, S2 (design D1). The model a Sandboxed session runs on when
// neither its start nor the machine's state file names one.
export const DEFAULT_MODEL = 'claude-opus-5-6';

// A model as given, trimmed, or null for none.
export const modelOr = (value) => (typeof value === 'string' && value.trim() !== '' ? value.trim() : null);

// A start the desk handed over, as the worker takes it, or null for one it
// cannot run: an id it would never hand out, or no prompt. `model` is the
// one the start names, or null: the laptop launches with none, and a machine
// falls back (lib/sandbox.mjs machineModel). ALYDAS-1065: `images` is what
// the desk said of its images (lib/images.mjs), left out for a start with none.
export function startOf(json) {
  const start = json?.start;
  if (start === null || typeof start !== 'object') return null;
  if (typeof start.id !== 'string' || !START_ID.test(start.id)) return null;
  if (typeof start.prompt !== 'string' || start.prompt.trim() === '') return null;
  const key = typeof start.subject?.key === 'string' ? start.subject.key : '';
  const budget = typeof start.budgetUsd === 'number' && Number.isFinite(start.budgetUsd) && start.budgetUsd > 0 ? start.budgetUsd : null;
  const images = imagesOf(start.images);
  return { id: start.id, kind: start.kind === 'resume' ? 'resume' : 'start', prompt: start.prompt, item: key, budgetUsd: budget, model: modelOr(start.model), ...(images === null ? {} : { images }) };
}

// Where a start's worktree goes: beside the repository, never inside it (a
// worktree inside the checkout is read by its guards and its tools), named
// for the repository and the start.
export function worktreePath(root, startId) {
  if (!START_ID.test(String(startId))) throw new Error('A start id names no worktree.');
  return join(dirname(root), `${basename(root)}-${startId}`);
}

// Claude Code's arguments for a start: one prompt, non-interactive, in auto
// permission mode as ruled (Ask ddad76ac), as the session this worker named.
// ALYDAS-1029: on `model` when one is given (a machine always gives one), put
// before the session's flag; the laptop gives none and keeps its own model.
export function claudeArgs(prompt, sessionId, model = null) {
  return ['-p', prompt, '--permission-mode', 'auto', ...modelArgs(model), '--session-id', sessionId];
}

const modelArgs = (model) => (modelOr(model) === null ? [] : ['--model', modelOr(model)]);

// ALYDAS-711 (design D4). The names of the worker's own environment a session
// is given, when the worker has them. SSH_AUTH_SOCK is a capability, not a
// setting: it lets the session's git push through the person's ssh agent.
// GNUPGHOME is one too: it names where the person's gpg keys are, so the
// session's git can sign commits and tags as them.
export const SESSION_ENV = Object.freeze([
  'HOME', 'USER', 'LOGNAME', 'PATH', 'SHELL', 'TMPDIR', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TZ',
  'SSH_AUTH_SOCK', 'XDG_CONFIG_HOME', 'CLAUDE_CONFIG_DIR', 'PNPM_HOME', 'COREPACK_HOME',
  'HTTP_PROXY', 'HTTPS_PROXY', 'NO_PROXY', 'http_proxy', 'https_proxy', 'no_proxy', 'NODE_EXTRA_CA_CERTS',
  'TERM', 'XDG_CACHE_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'NVM_DIR', 'VOLTA_HOME', 'FNM_DIR', 'ASDF_DIR', 'PYENV_ROOT', 'GNUPGHOME',
]);

// The names ALYDASH_RUNNER_ENV may not add: they say who the session reports
// as. The desk token, and the five the worker sets.
export const REFUSED_ENV = Object.freeze([
  'ALYDASH_SESSION_TOKEN', 'ALYDASH_CREDENTIALS', 'ALYDASH_RUN_START', 'ALYDASH_WORK_ITEM', 'ALYDASH_RUN_BUDGET', 'ALYDASH_URL',
]);

// ALYDAS-752, S1. Nobody is at the keyboard of a session a runner started.
// Claude Code stops a command of the session's at 600 seconds unless both of
// its Bash time limits are raised (measured on 30 November 2026 with claude
// 2.1.332: a 720 second command was stopped at 600, and finished with both at
// 1800000). So every session is given both at 30 minutes, as values the
// worker sets: they are not names on SESSION_ENV, and a value in the worker's
// shell, or a name listed in ALYDASH_RUNNER_ENV, changes neither. They are
// not on REFUSED_ENV, which is the names that say who a session reports as.
export const BASH_TIME_LIMIT_MS = 30 * 60 * 1000;
export const SESSION_LIMITS = Object.freeze({
  BASH_MAX_TIMEOUT_MS: String(BASH_TIME_LIMIT_MS),
  BASH_DEFAULT_TIMEOUT_MS: String(BASH_TIME_LIMIT_MS),
});

const listedIn = (base) => String(base?.ALYDASH_RUNNER_ENV ?? '').split(',').map((name) => name.trim());

// The names listed in ALYDASH_RUNNER_ENV that are refused, each once, in the
// order listed: what the worker's log says.
export function refusedEnv(base) {
  return [...new Set(listedIn(base).filter((name) => REFUSED_ENV.includes(name)))];
}

// The session's environment (ALYDAS-711, design D4). Not the worker's own:
// only the names on SESSION_ENV, ALYDASH_SEND_PROMPT (the person's switch,
// which the session's hook reads), the names the person lists in
// ALYDASH_RUNNER_ENV (comma separated, each trimmed; a name on REFUSED_ENV
// is not passed), and that list itself, so the process that waits at a hold
// gives the session it resumes the same.
// Everything else the worker's shell holds is dropped, ALYDASH_SESSION_TOKEN
// and ANTHROPIC_API_KEY among it. Then the five the worker sets, each from
// the start and never inherited, so a value left in the person's shell never
// names another start or desk, and the two Bash time limits (SESSION_LIMITS),
// set last of all so nothing copied from the shell stands in their place:
//
//   ALYDASH_CREDENTIALS  where the plugin's credential store is (a path; the
//                        skills read the token from it)
//   ALYDASH_RUN_START    the start, which every beat names (hook.mjs,
//                        pipeline.py) so the desk joins the run to it
//   ALYDASH_WORK_ITEM    the item's key, which every beat names
//   ALYDASH_RUN_BUDGET   the start's budget in dollars, empty for none
//   ALYDASH_URL          the desk the worker claimed the start from, so the
//                        session reports with the store's entry for that desk
export function claudeEnv(base, { credentials, start, desk }) {
  const listed = listedIn(base).filter((name) => !REFUSED_ENV.includes(name));
  const env = {};
  for (const name of [...SESSION_ENV, 'ALYDASH_SEND_PROMPT', 'ALYDASH_RUNNER_ENV', ...listed]) {
    if (name !== '' && Object.hasOwn(base, name) && base[name] !== undefined) env[name] = base[name];
  }
  return {
    ...env,
    ALYDASH_CREDENTIALS: credentials,
    ALYDASH_RUN_START: start.id,
    ALYDASH_WORK_ITEM: start.item,
    ALYDASH_RUN_BUDGET: start.budgetUsd === null ? '' : String(start.budgetUsd),
    ALYDASH_URL: desk,
    ...SESSION_LIMITS,
  };
}

// The worker's own environment (Gate 8, Ask 3b6a0440). The worker is started
// with the same short list a session gets, not the person's whole shell: it
// lives for hours, a session can find its pid, and its own git runs whatever
// hooks and helpers the repository's config names. So what `ps` shows of the
// worker, and what its git children inherit, is the list, the names the
// person listed in ALYDASH_RUNNER_ENV (the worker hands those on), and the
// worker's own knob. This stops inheritance. It does not stop a process of
// the same user reading another shell's environment; a sandbox does that.
export const WORKER_KNOBS = Object.freeze(['ALYDASH_RUNNER_ACK_WINDOW_MS']);

export function workerEnv(base) {
  const listed = listedIn(base).filter((name) => !REFUSED_ENV.includes(name));
  const env = {};
  for (const name of [...SESSION_ENV, 'ALYDASH_SEND_PROMPT', 'ALYDASH_RUNNER_ENV', ...WORKER_KNOBS, ...listed]) {
    if (name !== '' && Object.hasOwn(base, name) && base[name] !== undefined) env[name] = base[name];
  }
  return env;
}

// ALYDAS-511 (design D5). What the worker does with the desk's answer to an
// acknowledgement, by its status, null for no answer, and its JSON body:
// `launch` claude (200, and the body the desk's route answers on success,
// `{ acknowledged: true }`, runner-laptop routes/claimed.ts); `refused`, the
// start is no longer this token's (409); `retry` (no answer, or the desk
// failed, 5xx); `drop` the start for anything else, a 200 with any other body
// among it: a page or a proxy in front of the desk is not the desk saying yes.
export function ackOutcome(status, json) {
  if (status === 200) return isAcknowledged(json) ? 'launch' : 'drop';
  if (status === 409) return 'refused';
  if (status === null || (status >= 500 && status <= 599)) return 'retry';
  return 'drop';
}

const isAcknowledged = (json) => json !== null && typeof json === 'object' && !Array.isArray(json) && json.acknowledged === true;

// The worker's dedupe, by start id: `seen` is what it filed of the starts it
// began (`{ [id]: { session, ref } }`). A start in it is acknowledged again
// with what was filed and begun no second time.
export function firstDelivery(seen, id) {
  return !Object.prototype.hasOwnProperty.call(seen ?? {}, id);
}

// Whether a session's run has ended, read off the state file its own hook
// keeps (`sessions/<session id>.json`): the desk answered stop.
export function runEnded(state) {
  return state !== null && typeof state === 'object' && state.stopped === true;
}

// Whether the desk's answer to a claim ends the worker: the token is not
// taken (401), or may not claim (403: the scope, or the runner switched off).
export function claimEnds(reply) {
  return reply?.status === 401 || reply?.status === 403;
}

// ---------------------------------------------------------------------------
// ALYDAS-127, S7 (Ask 79e3e335, runner-waits). A desk-started run does not
// end at a hold. A `claude -p` session that reaches one ends its turn, and
// the hold it ran ends with it, leaving the phase blocked with its Ask
// recorded on the run's ledger. The runner then waits at that hold itself
// (`runner.mjs carry`): it runs the pipeline's own `hold` again, which reads
// back the Ask the session recorded and beats as the session's run, with the
// same token. Once a person answers, `hold` closes or reopens the phase, and
// the runner resumes the same session with the answer as its next prompt
// (`resumeArgs`). A stop or an expired Ask ends the hold as it does today,
// and nothing is resumed.
//
// ALYDAS-780, after the first real machine (2 December 2026). A correction:
// that was claude 2.1.332. On 2.1.333 the session's turn ends at the hold
// and its process does not, and the hold it ran lives on with it until a
// person answers. A sandbox machine ends such a session itself, the hold
// with it, and then waits as above (lib/sandbox.mjs turnOverAtHold).

// The plugin's own pipeline, the one the start's prompt runs
// (/alydash:feature-pipeline): its `hold` is what the runner waits with.
export const PIPELINE_SCRIPT = fileURLToPath(new URL('../../skills/feature-pipeline/scripts/pipeline.py', import.meta.url));

// Claude Code's arguments for the session resumed after a hold: the answer
// as its one prompt, in the same permission mode, as the same session, on
// `model` when one is given (as claudeArgs).
export function resumeArgs(prompt, sessionId, model = null) {
  return ['-p', prompt, '--permission-mode', 'auto', ...modelArgs(model), '--resume', sessionId];
}

// The phase a run's ledger says waits on a hold, as the pipeline's own
// `waits_on_a_hold` reads it: blocked, with a `hold` the hold command wrote
// (a phase blocked by hand has none). `ledgers` is `[{ path, run }]`, each
// ledger at `<root>/boards/<date>-<slug>.json`; the first that waits wins.
export const hasLiveRun = (ledgers, branch) =>
  branch !== '' && ledgers.some(({ run }) => typeof run?.slug === 'string' && run.slug !== '' && run.branch === branch && !['done', 'skipped'].includes(run.phases?.find?.((phase) => phase?.n === 9)?.status));
export function heldPhase(ledgers) {
  for (const { path, run } of ledgers ?? []) {
    if (run === null || typeof run !== 'object' || typeof run.slug !== 'string' || !Array.isArray(run.phases)) continue;
    for (const phase of run.phases) {
      if (phase?.status !== 'blocked' || phase.hold === null || typeof phase.hold !== 'object' || !Number.isInteger(phase.n)) continue;
      const attempt = Number.isInteger(phase.hold.attempt) ? phase.hold.attempt : 1;
      return { root: dirname(dirname(path)), slug: run.slug, n: phase.n, attempt };
    }
  }
  return null;
}

// What an answer did to the held phase, read off the phase once `hold` has
// ended: closed (Approve or a variant: the phase is done), sent back (it runs
// again, the note as its scene), or unanswered (still waiting: a stop, an Ask
// that expired, or a hold that could not reach the desk).
export function holdOutcome(phase) {
  if (phase?.status === 'done') return 'closed';
  if (phase?.status === 'active') return 'sent-back';
  return 'unanswered';
}

// The answer as `hold` wrote it on the run's log (`Answered on the desk:
// <choice>. Note: <note>`): the last decision event of phase `n`, or null.
export function lastDecision(events, n) {
  const found = (events ?? []).filter((event) => event?.phase === n && event.event === 'decision' && typeof event.note === 'string');
  return found.length === 0 ? null : found.at(-1).note;
}

// The resumed session's prompt: what the person answered, with its note, word
// for word, and what that did to the phase.
export function answerPrompt(outcome, n, decision) {
  const said = decision === null ? '' : ` ${decision}`;
  if (outcome === 'sent-back') {
    return `The desk sent phase ${n} back.${said}\n\nPhase ${n} is running again, with the note as its brief. Work on it again, then hold it as before.`;
  }
  return `The desk answered the hold on phase ${n}.${said}\n\nPhase ${n} is closed. Go on with the run.`;
}
