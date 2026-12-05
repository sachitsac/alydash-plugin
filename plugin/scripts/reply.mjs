#!/usr/bin/env node
// ALYDAS-808. Answer a message from the desk, so the run's page shows the
// answer under it.
//
//   node reply.mjs <message-id> "<your answer>"
//   node reply.mjs <message-id>            (the answer on standard input)
//
// The hook shows this command under each message it hands the session
// (lib/session.mjs `replyHow`), with the message's id filled in. It sends one
// request, POST /api/sessions/reply, with the session's own token:
// `{ run, message, text }` and nothing else (lib/reply.mjs). The text is
// scrubbed of the token, of the secrets the machine holds and of anything
// shaped like a secret, then cut to 2,000 characters. One answer a message:
// the desk keeps the first.
//
// Like stage.mjs it reads the session the hook keeps (the credentials file
// ALYDASH_CREDENTIALS names, the session CLAUDE_CODE_SESSION_ID names, and
// the desk and repository that session beat to), and it sends nothing from a
// laptop that has not been told replies are sent, or with
// ALYDASH_SEND_PROMPT off. It always exits 0: a reply that cannot be sent
// costs the session nothing.
//
// No dependencies, Node 20+.

import { existsSync, readFileSync } from 'node:fs';
import { basename, dirname, isAbsolute, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { CREDENTIALS_FILE, isLive, pickCredential, sendsHeartbeat, writePrivateJson } from './lib/credentials.mjs';
import { postJson } from './lib/desk.mjs';
import { REPLY_PATH, heldSecrets, isMessageId, repliedFile, replyBody } from './lib/reply.mjs';
import { SENDS_VERSION, SESSION_KEY, sendsPrompt } from './lib/session.mjs';

export const USAGE = 'usage: reply <message-id> "<your answer>"';
export const FILED = 'The desk has your answer.';
const TOLD_FILE = 'told.json';
// What standard input may hold: well over the 2,000 characters kept.
const INPUT_MAX = 64 * 1024;

const say = (line) => process.stderr.write(`alydash: ${String(line).split('\n')[0].slice(0, 300)}\n`);
const errorText = (error) => (error instanceof Error ? error.message : 'unknown error');

function readJson(path) {
  try {
    return JSON.parse(readFileSync(path, 'utf8'));
  } catch {
    return null;
  }
}

function storeDir(env) {
  const named = String(env.ALYDASH_CREDENTIALS ?? '').trim();
  if (named === '' || !isAbsolute(named) || basename(named) !== CREDENTIALS_FILE || !existsSync(named)) return null;
  return dirname(named);
}

async function readInput(stream) {
  if (stream.isTTY) return '';
  let text = '';
  for await (const chunk of stream) {
    text += chunk;
    if (text.length > INPUT_MAX) break;
  }
  return text.slice(0, INPUT_MAX);
}

export async function reply(argv, env = process.env, now = new Date(), stdin = process.stdin) {
  const [message, ...words] = argv;
  if (!isMessageId(message)) {
    say(USAGE);
    return;
  }
  const text = words.length > 0 ? words.join(' ') : await readInput(stdin);
  if (text.trim() === '') {
    say(USAGE);
    return;
  }
  const dataDir = storeDir(env);
  const sessionId = String(env.CLAUDE_CODE_SESSION_ID ?? '');
  if (dataDir === null || !SESSION_KEY.test(sessionId)) return;
  const sessions = join(dataDir, 'sessions');
  const state = readJson(join(sessions, `${sessionId}.json`));
  if (!state || state.sessionId !== sessionId || typeof state.run !== 'string' || state.stopped === true) return;
  const repo = typeof state.repo === 'string' && state.repo !== '' ? state.repo : null;
  const desk = typeof state.desk === 'string' && state.desk !== '' ? state.desk : null;
  if (repo === null || desk === null) return;
  let entry = null;
  try {
    entry = pickCredential(dataDir, repo, { desk, now });
  } catch {
    return;
  }
  if (!entry || entry.desk !== desk || !isLive(entry, now) || !sendsHeartbeat(entry)) return;
  // As the hook judges it (hook.mjs `told`), and the same switch.
  if (!(Number(readJson(join(dataDir, TOLD_FILE))?.sends) >= SENDS_VERSION)) {
    say('this laptop has not been told that replies are sent, so none was. Start a new session to be told.');
    return;
  }
  if (!sendsPrompt(env)) {
    say('ALYDASH_SEND_PROMPT is off, so no reply text is sent.');
    return;
  }
  const body = replyBody({ run: state.run, message, text, token: entry.token, secrets: heldSecrets(env) });
  if (body === null) {
    say(USAGE);
    return;
  }

  let answer;
  try {
    answer = await postJson(`${entry.desk}${REPLY_PATH}`, body, { token: entry.token });
  } catch (error) {
    say(`could not send the answer to the desk: ${errorText(error)}`);
    return;
  }
  const filed = answer.status >= 200 && answer.status < 300;
  // Filed, or the desk already holds an answer to it: either way the turn's
  // last words are not sent for this message (the hook reads this at Stop).
  if (filed || answer.status === 409) {
    try {
      const file = repliedFile(sessions, sessionId);
      const kept = readJson(file);
      const ids = kept?.run === state.run && Array.isArray(kept.ids) ? kept.ids.filter(isMessageId) : [];
      writePrivateJson(file, { sessionId, run: state.run, ids: [...new Set([...ids, message])].slice(-20) });
    } catch (error) {
      say(`could not note that the message was answered: ${errorText(error)}`);
    }
  }
  if (filed) process.stdout.write(`${FILED}\n`);
  else say(`the desk did not take the answer: ${typeof answer.json?.error === 'string' ? answer.json.error : `it answered ${answer.status}`}`);
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  try {
    await reply(process.argv.slice(2));
  } catch (error) {
    say(errorText(error));
  }
  await new Promise((resolve) => process.stdout.write('', () => process.stderr.write('', resolve)));
  // fetch's keep-alive would otherwise hold the process open.
  process.exit(0);
}
