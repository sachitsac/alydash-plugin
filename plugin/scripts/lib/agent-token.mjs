// ALYDAS-786, S4 (ALYDAS-731). The GitHub token a run's job on GitHub Actions
// works with, from the desk's own App, when the desk hands one over:
// `POST <desk>/api/github/agent-token` with the run's desk token as the
// bearer (S3's route; it names nothing, the desk reads the app and the
// repository from the token) answers `{ token, expiresAt }`, an installation
// token narrowed to the one repository, good for an hour. agent-token.mjs is
// the I/O; these are its rules, and what runner.mjs's carry and wrap-up use.
//
//   The token is kept in one file under the runner's temp folder
//   (RUNNER_TEMP/TOKEN_FILE, mode 600, written whole or not at all), and is
//   answered from there while it has FRESH_FOR_MS or more left; otherwise the
//   desk is asked again and the file holds the new one. So a push after a hold
//   of more than an hour asks afresh.
//
//   The desk token and the desk's address are read from the run's store, the
//   file run.yml's pickup step writes and names in ALYDASH_CREDENTIALS; never
//   from an argument.
//
//   Any answer but a 200 with a token is a refusal, said in one line with the
//   desk's own sentence: the job then carries on with the workflow's token.
//
//   Gate 8 fix (F3). When the desk is asked and cannot be reached, does not
//   answer in time, or fails (a 5xx), a kept token with KEPT_FOR_MS or more
//   left is answered all the same, with a line that says so (`note`). A
//   refusal the desk says (401, 403, 409: the run ended, or a person pressed
//   Stop) is never covered over this way: the run gets no more tokens.
//
// The job holds a desk token once run.yml's token step was answered: that
// step writes FROM_DESK=1 into the job's environment, and only then is
// anything here used. Nothing here prints a token but the mask line.
//
// Masking (Gate 8 fix, F1). `::add-mask::<token>` is a workflow command: the
// runner reads it from the stdout of a step's own process, and from then on
// hides the token in the job's log. So it is printed by every step's process
// that hands a token on or uses one, before it does, whether the token was
// fetched just now or read from the file: the token step (`fetch`), the step
// after the action (`origin`, which hands nothing on but is the first step
// after the session), and carry and wrap-up (withAgentToken), which mask what
// the file holds even when the desk then refuses. A token masked twice is
// hidden the same.
//
// Two places cannot print one. git's credential helper writes to git, which
// reads its stdout as the credential protocol: a mask line there would break
// it. Its stderr goes to git's stderr and so, inside the session, into Claude
// Code's tool output, not to the runner as a line of its own: a mask line
// there would put the token in the transcript in clear, and is not read as a
// command unless claude-code-action prints the tool output raw at a line's
// start, which nothing here has seen it do. The gh wrapper's stdout and
// stderr are gh's caller's. So a token first fetched by the helper or the
// wrapper inside the action's session is in the file and in no mask until the
// next step's process reads it: the step after the action, as soon as the
// session ends. The same holds inside the session carry resumes, until
// carry's next ask or wrap-up.
//
// The limit that remains: a token the helper or the wrapper fetches inside a
// session (the action's, or one carry resumed), and that the same session
// prints before its step ends, is in the job's log in clear. Nothing that
// runs inside the session can mask it.

import { execFile } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { isAbsolute, join } from 'node:path';
import { isLive, sendsHeartbeat, writePrivateJson } from './credentials.mjs';
import { deskUrl, postJson } from './desk.mjs';

export const FROM_DESK = 'ALYDASH_AGENT_TOKEN_FROM_DESK';
export const TOKEN_FILE = 'alydash-agent-token.json';
export const AGENT_TOKEN_PATH = '/api/github/agent-token';
export const FRESH_FOR_MS = 10 * 60_000;
// A kept token is answered when the desk cannot be asked while this much of it
// is left: a push started on it has time to finish.
export const KEPT_FOR_MS = 60_000;
// The desk mints at GitHub before it answers, so it is given longer than a beat.
export const AGENT_TOKEN_TIMEOUT_MS = 30_000;
// A token is printed into git's protocol, a mask line and a step's output, so
// it is one word of printable characters or it is not taken.
const TOKEN_SHAPE = /^[\x21-\x7e]{1,512}$/;

// Whether this job was handed a desk token by run.yml's token step.
export const holdsDeskToken = (env = process.env) => String(env?.[FROM_DESK] ?? '').trim() === '1';

// One line, safe for `::warning::` and a log: no line break or control
// character, cut to a length a person reads.
const oneLine = (text) =>
  String(text ?? '')
    .replace(/[\u0000-\u001f\u007f-\u009f\u2028\u2029]+/g, ' ')
    .trim()
    .slice(0, 500);

const tokenFileOf = (env) => {
  const temp = String(env?.RUNNER_TEMP ?? '').trim();
  return temp !== '' && isAbsolute(temp) ? join(temp, TOKEN_FILE) : null;
};

function readKept(file) {
  try {
    const kept = JSON.parse(readFileSync(file, 'utf8'));
    return typeof kept?.token === 'string' && TOKEN_SHAPE.test(kept.token) && Number.isFinite(Date.parse(kept.expiresAt)) ? kept : null;
  } catch {
    return null;
  }
}

// The run's desk entry from the store ALYDASH_CREDENTIALS names: on the desk
// ALYDASH_URL names when it does, live, and one that beats (a run token
// does). Null when there is none.
function runEntry(env, now) {
  const named = String(env?.ALYDASH_CREDENTIALS ?? '').trim();
  if (named === '' || !isAbsolute(named)) return null;
  let entries;
  try {
    entries = JSON.parse(readFileSync(named, 'utf8'))?.entries;
  } catch {
    return null;
  }
  const pinned = deskUrl(env);
  const bare = (desk) => String(desk).replace(/\/+$/, '');
  return (
    (Array.isArray(entries) ? entries : []).find(
      (entry) => typeof entry?.desk === 'string' && typeof entry?.token === 'string' && (pinned === null || bare(entry.desk) === bare(pinned)) && isLive(entry, now) && sendsHeartbeat(entry),
    ) ?? null
  );
}

// The token the file holds, live or run out, or null: what a step masks.
export function keptToken(env = process.env) {
  const file = tokenFileOf(env);
  return file === null ? null : (readKept(file)?.token ?? null);
}

// The token, or why there is none:
//   { ok: true, token, expiresAt, fetched, note }   fetched: the desk was asked just now;
//                                                   note: one line when the kept token stands in for an answer
//   { ok: false, why }                              one line, the desk's sentence when it said one
export async function agentToken(env = process.env, { now = new Date() } = {}) {
  const file = tokenFileOf(env);
  if (file === null) return { ok: false, why: 'The runner has no temp folder (RUNNER_TEMP), so there is nowhere to keep a GitHub token.' };
  const kept = readKept(file);
  const left = kept === null ? 0 : Date.parse(kept.expiresAt) - now.getTime();
  if (kept !== null && left >= FRESH_FOR_MS) return { ok: true, token: kept.token, expiresAt: kept.expiresAt, fetched: false };
  const entry = runEntry(env, now);
  if (entry === null) return { ok: false, why: "This job holds no live desk token of the run's (ALYDASH_CREDENTIALS), so the desk was not asked for a GitHub token." };
  // No answer from the desk, or a failure of its own: the kept token while it lasts.
  const orKept = (why) =>
    kept !== null && left >= KEPT_FOR_MS
      ? { ok: true, token: kept.token, expiresAt: kept.expiresAt, fetched: false, note: oneLine(`${why} The token kept from before is used until a minute before it runs out, at ${kept.expiresAt}.`) }
      : { ok: false, why };
  let answer;
  try {
    answer = await postJson(`${String(entry.desk).replace(/\/+$/, '')}${AGENT_TOKEN_PATH}`, {}, { token: entry.token, timeoutMs: AGENT_TOKEN_TIMEOUT_MS });
  } catch (error) {
    const why = oneLine(`The desk could not be asked for a GitHub token: ${error instanceof Error ? error.message : 'the request failed'}.`);
    return error?.unanswered === true ? orKept(why) : { ok: false, why };
  }
  const said = typeof answer.json?.error === 'string' && answer.json.error.trim() !== '' ? oneLine(answer.json.error) : null;
  if (answer.status !== 200) {
    const why = oneLine(`The desk handed this run no GitHub token (it answered ${answer.status})${said === null ? '.' : `: ${said}`}`);
    return answer.status >= 500 && answer.status <= 599 ? orKept(why) : { ok: false, why };
  }
  const token = answer.json?.token;
  const expiresAt = answer.json?.expiresAt;
  if (typeof token !== 'string' || !TOKEN_SHAPE.test(token) || typeof expiresAt !== 'string' || !Number.isFinite(Date.parse(expiresAt))) {
    return { ok: false, why: 'The desk answered 200 with no token this job can use, so it carries on without one.' };
  }
  try {
    writePrivateJson(file, { token, expiresAt });
  } catch (error) {
    return { ok: false, why: oneLine(`The GitHub token could not be kept in the runner's temp folder: ${error instanceof Error ? error.message : 'the write failed'}.`) };
  }
  return { ok: true, token, expiresAt, fetched: true };
}

// git's credential-helper answer to `get`.
export const credentialAnswer = (token) => `username=x-access-token\npassword=${token}\n`;

// The line that has GitHub hide a token in the job's log from here on.
export const maskLine = (token) => `::add-mask::${token}\n`;

// The tokens each `say` has masked, so a step that asks again says no second
// mask line for the same token.
const maskedBy = new WeakMap();
const sayOut = (line) => process.stdout.write(line);
const sayErr = (line) => process.stderr.write(line);

// The environment a command of carry's or wrap-up's runs in: with GH_TOKEN the
// desk's token when the job holds one and the desk answers, else as it was
// (the workflow's own token). `say` prints a line on the job's log: the mask,
// before the token is used, or the desk's sentence as a warning. Whatever the
// file holds is masked first, before the desk is asked: the helper or the gh
// wrapper may have fetched it inside the session, where no mask could be
// printed. `warn` (stderr) says that the kept token stands in for the desk's
// answer.
export async function withAgentToken(env = process.env, { say = sayOut, warn = sayErr, now = new Date() } = {}) {
  if (!holdsDeskToken(env)) return { env, token: null };
  if (!maskedBy.has(say)) maskedBy.set(say, new Set());
  const masked = maskedBy.get(say);
  const mask = (token) => {
    if (token === null || masked.has(token)) return;
    say(maskLine(token));
    masked.add(token);
  };
  mask(keptToken(env));
  const got = await agentToken(env, { now });
  if (!got.ok) {
    say(`::warning::${got.why} This step uses the workflow's own token.\n`);
    return { env, token: null };
  }
  mask(got.token);
  if (got.note) warn(`alydash: ${got.note}\n`);
  return { env: { ...env, GH_TOKEN: got.token }, token: got.token };
}

function git(cwd, args) {
  return new Promise((resolve) => {
    execFile('git', ['-C', cwd, ...args], { timeout: 5000 }, (error, stdout) => resolve(error ? null : String(stdout ?? '').trim()));
  });
}

// claude-code-action at its pinned commit writes its token into origin's
// address (src/github/operations/git-config.ts, `git remote set-url origin
// https://x-access-token:<token>@<host>/<owner>/<repo>.git`), and git asks no
// helper while an address carries a password. Origin is set to the same
// address without its user and password. Answers 'plain' when it changed it,
// 'unchanged' when there was nothing to take out (or it is not http), and
// null when origin could not be read or set. The address is never printed.
export async function plainOrigin(worktree) {
  const url = await git(worktree, ['remote', 'get-url', 'origin']);
  if (url === null) return null;
  let parsed;
  try {
    parsed = new URL(url);
  } catch {
    return 'unchanged';
  }
  if ((parsed.protocol !== 'https:' && parsed.protocol !== 'http:') || (parsed.username === '' && parsed.password === '')) return 'unchanged';
  parsed.username = '';
  parsed.password = '';
  return (await git(worktree, ['remote', 'set-url', 'origin', parsed.href])) === null ? null : 'plain';
}
