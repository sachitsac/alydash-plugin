// ALYDAS-752 and ALYDAS-753, S3. The last step of a run's job on GitHub
// Actions (`runner.mjs wrap-up`, which run.yml runs with `if: always()`).
// A session that committed and never pushed lost its commits with the
// machine, and a session that delivered nothing ended the job green. These
// are the step's rules; runner.mjs is the I/O.
//
//   push    whenever HEAD, or a local branch the session committed on and
//           left, has a commit no branch of origin holds, whatever state the
//           session ended in: a pushed branch loses nothing. Never forced,
//           and never to the branch the job checked out.
//   close   a run still open on the desk is closed after the push, so its
//           closing beat says what origin now has. A run at a pipeline hold
//           is left: a held run does not end.
//   exit    0 when a pull request exists for the branch, when the run waits
//           at a hold, or when a person stopped it; 1 otherwise, and always 1
//           when the push failed. One line says which.

// A branch that is never pushed to, whatever the repository calls its default.
const NEVER = ['main', 'master'];
const ITEM_MAX = 60;
const START_MAX = 8;

// Lower-case letters and digits in runs joined by one hyphen, so the name is
// a git ref whatever it was made from: no dot, slash, space or sign git
// refuses, and no hyphen at either end.
function slug(value, max) {
  return String(value ?? '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+/, '')
    .slice(0, max)
    .replace(/-+$/, '');
}

// The branch the run's commits are pushed to. The session's own, when HEAD is
// on a branch that is not `main`, `master` or one of `defaults` (origin's
// default branch and the branch the job checked out, as the caller knows
// them). Otherwise, for a detached HEAD or a session that committed straight
// onto the default branch, a name made here:
//
//   alydash/<item>-<start>
//
// the item's key and the first eight characters of the start's id, each cut
// down to lower-case letters, digits and single hyphens, as
// `alydash/aly-7-0c9d7e42`. An item that leaves nothing reads `run`, and a
// start that leaves nothing is left off.
export function branchFor({ current, defaults = [], item, start } = {}) {
  const on = typeof current === 'string' ? current.trim() : '';
  if (on !== '' && on !== 'HEAD' && !NEVER.includes(on) && !defaults.includes(on)) return on;
  const id = slug(start, START_MAX);
  return `alydash/${slug(item, ITEM_MAX) || 'run'}${id === '' ? '' : `-${id}`}`;
}

// What the job is told of a pull request it could not ask GitHub about. The
// job is not failed on a guess: the branch is on origin, so nothing is lost,
// and the desk says what the run delivered.
const NOT_KNOWN = 'GitHub could not be asked whether this run has a pull request';

// `facts.branch`, `facts.ahead` and `facts.onOrigin` are HEAD's: the branch
// its commits go to, how many origin lacks, and whether that branch is on
// origin. F1 of the fix pass after Gate 8: `facts.also` is each other branch
// of the run (`{ branch, from, ahead, onOrigin }`, `from` the local ref its
// commits are pushed from), so a session that committed on a branch and then
// left it (checked out main, or detached) still has it pushed, under its own
// name, and said. `facts.pushFailed` is said on a second asking, once a push
// the first answer asked for was refused: true for HEAD's branch, or the
// names of the branches whose push was refused.
export function wrapUpPlan(facts) {
  const branch = facts.branch;
  const counts = (ahead) => Number.isInteger(ahead) && ahead > 0;
  const refused = facts.pushFailed === true ? [branch] : Array.isArray(facts.pushFailed) ? facts.pushFailed : [];
  const head = { branch, from: 'HEAD', ahead: facts.ahead, onOrigin: facts.onOrigin };
  const also = (Array.isArray(facts.also) ? facts.also : []).filter((one) => one !== null && typeof one === 'object' && typeof one.branch === 'string' && one.branch !== branch);
  const all = [head, ...also];
  const pushes = all.filter((one) => counts(one.ahead)).map((one) => ({ from: typeof one.from === 'string' && one.from !== '' ? one.from : 'HEAD', branch: one.branch }));
  const push = pushes.length > 0;
  const lost = (one) => counts(one.ahead) && refused.includes(one.branch);
  const failed = all.some(lost);
  const said = all.map((one) =>
    lost(one)
      ? `The branch ${one.branch} could not be pushed, so its commits are only on this machine.`
      : counts(one.ahead)
        ? `The branch ${one.branch} was pushed with its commits.`
        : one.onOrigin === true
          ? `The branch ${one.branch} is on origin already.`
          : null,
  );
  // Nothing to push is said only when nothing was. Third pass (G3): commits
  // HEAD holds that origin lacks but that are dated before the run started
  // (not the run's, so not pushed) are said, never hidden behind it.
  const old = Number.isInteger(facts.headOld) && facts.headOld > 0 ? facts.headOld : 0;
  const notPushed =
    old === 1
      ? 'HEAD holds 1 commit origin does not have, dated before this run started, and it was not pushed.'
      : `HEAD holds ${old} commits origin does not have, dated before this run started, and they were not pushed.`;
  const what = [said[0] ?? (old > 0 ? notPushed : push ? null : 'There was nothing to push.'), ...said.slice(1)].filter((one) => one !== null).join(' ');
  // Whether anything of this run is on origin under a branch's name: only
  // then can a pull request nobody could ask about exist.
  const reached = all.some((one) => (counts(one.ahead) && !lost(one)) || one.onOrigin === true);
  const [code, how] =
    facts.pullRequest === true
      ? [0, 'This run has a pull request.']
      : facts.held === true
        ? [0, 'This run is waiting at a hold on the desk.']
        : facts.stopped === true
          ? [0, 'This run was stopped on the desk.']
          : facts.pullRequest === null && reached
            ? [0, failed ? `${NOT_KNOWN}.` : `${NOT_KNOWN}, so the job is not failed for it.`]
            : [1, 'This run ended with no pull request.'];
  const close = facts.held !== true;
  // The run's last reply on the closing beat: the line carry gave up with;
  // else (ALYDAS-786, S4) the session's last reply as its transcript ends,
  // read once the session is over, so a Stop beat that was lost is made good;
  // and otherwise none, so the run keeps what its session last said. The
  // give-up line wins: it is what became of the run, which the session's last
  // words, said before carry gave up on it, are not.
  const given = (value) => (typeof value === 'string' && value !== '' ? value : null);
  const reply = close ? (given(facts.gaveUpReply) ?? given(facts.lastReply)) : null;
  return { branch, push, pushes, close, reply, code: failed ? 1 : code, line: `${how} ${what}` };
}

// run.yml's checkout stores no credential (`persist-credentials: false`), so
// git is handed GH_TOKEN for the one command that fetches or pushes: as
// configuration in that command's environment (GIT_CONFIG_COUNT and its
// keys, git 2.31 and later), which is written to no file, is in no remote's
// address, and is no argument another process can list. The header is the
// one actions/checkout sends (basic, `x-access-token:<token>`), under the
// key it uses, for origin's host alone, so the token goes nowhere else. An
// empty value first drops any header a file's configuration holds under that
// key, so two are never sent. Nothing for an origin that is not http, or
// with no token: git is then left with whatever it has. `env` is the
// environment the command will run in, whose own configuration is kept.
export function gitAuthEnv(originUrl, token, env = {}) {
  const secret = typeof token === 'string' ? token.trim() : '';
  if (secret === '') return {};
  let origin;
  try {
    origin = new URL(String(originUrl ?? ''));
  } catch {
    return {};
  }
  if (origin.protocol !== 'https:' && origin.protocol !== 'http:') return {};
  const key = `http.${origin.protocol}//${origin.host}/.extraheader`;
  const held = Number(env?.GIT_CONFIG_COUNT);
  const from = Number.isInteger(held) && held > 0 ? held : 0;
  return {
    GIT_CONFIG_COUNT: String(from + 2),
    [`GIT_CONFIG_KEY_${from}`]: key,
    [`GIT_CONFIG_VALUE_${from}`]: '',
    [`GIT_CONFIG_KEY_${from + 1}`]: key,
    [`GIT_CONFIG_VALUE_${from + 1}`]: `AUTHORIZATION: basic ${Buffer.from(`x-access-token:${secret}`).toString('base64')}`,
  };
}

// A line of git's or gh's own words, safe to print: no address with a name
// and password in it, and neither the token nor the header made from it.
export function withoutSecrets(text, token) {
  let out = String(text ?? '').replace(/:\/\/[^/\s@]*@/g, '://');
  const secret = typeof token === 'string' ? token.trim() : '';
  if (secret !== '') {
    for (const one of [secret, Buffer.from(`x-access-token:${secret}`).toString('base64')]) out = out.split(one).join('***');
  }
  return out;
}
