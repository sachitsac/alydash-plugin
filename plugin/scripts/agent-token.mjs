// ALYDAS-786, S4 (ALYDAS-731). The GitHub token from the desk's App, for a
// run's job on GitHub Actions. The rules are lib/agent-token.mjs's; this is
// the I/O, run by run.yml's steps, by git and as `gh`:
//
//   fetch                  run.yml's token step. Makes sure the file holds a
//                          token with ten minutes or more left (asking the
//                          desk when it does not), prints the mask line, and
//                          writes `token=<token>` to the step's output
//                          (GITHUB_OUTPUT) for the action's `github_token`.
//                          On a refusal, exits 1 with the desk's sentence on
//                          stderr and writes nothing.
//   credential <op>        git's credential helper (`credential.<host>.helper`).
//                          `get` answers `username=x-access-token` and the
//                          token; `store` and `erase` do nothing. A refusal is
//                          exit 1 and the sentence on stderr: git then has no
//                          credential from here.
//   gh <args...>           the `gh` run.yml puts first on PATH: runs the real
//                          `gh` (the next one on PATH that is not this
//                          wrapper) with every argument as given and GH_TOKEN
//                          set to the token, and exits as it did. On a refusal
//                          the sentence goes to stderr and gh runs with the
//                          environment it was given.
//   origin <worktree>      run.yml's step after the action: masks the token
//                          the file holds, then takes the action's token out
//                          of origin's address (lib/agent-token.mjs
//                          plainOrigin), as the SessionStart hook does in the
//                          session.
//
// The run's desk token is read from the store ALYDASH_CREDENTIALS names, never
// from an argument. A token is printed only into git's protocol (to git, on
// its pipe), the mask line and the step's output file.
//
// The mask line is printed by `fetch` and `origin`, whose stdout is the job's
// log, and by carry and wrap-up (lib/agent-token.mjs withAgentToken), for the
// token the file holds whether it was fetched just now or not. `credential`
// and `gh` print none: git reads the helper's stdout as its protocol, and
// inside the session what either writes to stderr is the session's own tool
// output, which no log line of the job's is; a mask line there would put the
// token in the session's transcript, and nothing there prints the token
// itself. So a token either fetches is masked by the next step that reads the
// file, `origin` first; lib/agent-token.mjs says the window that leaves.
//
// When the kept token stands in for a desk that could not be asked (`note`),
// each mode says so in one line on stderr.

import { spawn } from 'node:child_process';
import { appendFileSync, closeSync, openSync, readSync, statSync } from 'node:fs';
import { delimiter, join } from 'node:path';
import { agentToken, credentialAnswer, keptToken, maskLine, plainOrigin } from './lib/agent-token.mjs';

// The first line after the shebang of the wrapper run.yml writes, so that this
// script never runs itself as the real gh.
export const WRAPPER_MARK = '# alydash gh wrapper';

function isWrapper(file) {
  let fd;
  try {
    fd = openSync(file, 'r');
    const head = Buffer.alloc(128);
    const read = readSync(fd, head, 0, head.length, 0);
    return head.subarray(0, read).toString('utf8').split('\n').slice(0, 3).includes(WRAPPER_MARK);
  } catch {
    return false;
  } finally {
    if (fd !== undefined) closeSync(fd);
  }
}

function realGh(env) {
  for (const dir of String(env.PATH ?? '').split(delimiter)) {
    if (dir === '') continue;
    const file = join(dir, 'gh');
    try {
      const stat = statSync(file);
      if (!stat.isFile() || (stat.mode & 0o111) === 0) continue;
    } catch {
      continue;
    }
    if (!isWrapper(file)) return file;
  }
  return null;
}

const readStdin = () =>
  new Promise((resolve) => {
    let text = '';
    process.stdin.setEncoding('utf8');
    process.stdin.on('data', (chunk) => (text += chunk));
    process.stdin.on('end', () => resolve(text));
    process.stdin.on('error', () => resolve(text));
  });

const write = (stream, text) => new Promise((resolve) => stream.write(text, () => resolve()));

async function main(argv) {
  const [mode, ...rest] = argv;
  if (mode === 'fetch') {
    const got = await agentToken(process.env);
    if (!got.ok) {
      await write(process.stderr, `${got.why}\n`);
      return 1;
    }
    // Masked before anything else could print it.
    await write(process.stdout, maskLine(got.token));
    if (got.note) await write(process.stderr, `${got.note}\n`);
    const output = String(process.env.GITHUB_OUTPUT ?? '').trim();
    if (output !== '') appendFileSync(output, `token=${got.token}\n`);
    return 0;
  }
  if (mode === 'credential') {
    // git hands the request on stdin, and waits for it to be read.
    await readStdin();
    if (rest[0] !== 'get') return 0;
    const got = await agentToken(process.env);
    if (!got.ok) {
      await write(process.stderr, `alydash: ${got.why}\n`);
      return 1;
    }
    if (got.note) await write(process.stderr, `alydash: ${got.note}\n`);
    await write(process.stdout, credentialAnswer(got.token));
    return 0;
  }
  if (mode === 'gh') {
    const gh = realGh(process.env);
    if (gh === null) {
      await write(process.stderr, 'alydash: there is no gh on PATH but this wrapper.\n');
      return 127;
    }
    const got = await agentToken(process.env);
    if (!got.ok) await write(process.stderr, `alydash: ${got.why} gh runs with the token its environment holds.\n`);
    else if (got.note) await write(process.stderr, `alydash: ${got.note}\n`);
    const env = got.ok ? { ...process.env, GH_TOKEN: got.token } : process.env;
    return new Promise((resolve) => {
      const child = spawn(gh, rest, { env, stdio: 'inherit' });
      child.once('error', () => resolve(127));
      child.once('exit', (code, signal) => resolve(code ?? (signal ? 128 : 1)));
    });
  }
  if (mode === 'origin' && rest[0]) {
    // The first step after the session: a token the session's helper or gh
    // fetched is masked here, before anything else in the job can print it.
    // The desk is not asked: this step hands no token on.
    const kept = keptToken(process.env);
    if (kept !== null) await write(process.stdout, maskLine(kept));
    // Never fails the step: the job carries on, and the push that follows
    // says what came of it.
    if ((await plainOrigin(rest[0])) === null) await write(process.stdout, "::warning::Origin's address could not be read or set, so it may still hold the action's token.\n");
    return 0;
  }
  await write(process.stderr, 'usage: agent-token.mjs fetch | credential <get|store|erase> | gh <args...> | origin <worktree>\n');
  return 2;
}

process.exit(await main(process.argv.slice(2)));
