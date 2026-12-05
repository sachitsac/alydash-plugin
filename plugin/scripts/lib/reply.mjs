// ALYDAS-808. A reply to a message from the desk, as the plugin sends it.
//
// The desk hands a session each message with its id (`directive.id`), and
// takes one answer to it at POST /api/sessions/reply, from the token of the
// run the message was sent to. Two things send one:
//
//   the command   `reply.mjs <message-id> "<answer>"`, which the session is
//                 shown under the message (lib/session.mjs `replyHow`);
//   the turn      the hook, at the Stop that ends a turn in which a message
//                 was shown and not answered by the command: the turn's last
//                 words, marked `from: 'turn'`. The desk keeps those only
//                 for a session of its own, never for one driving a
//                 pipeline run, whose own reply is its `pipeline.py reply`.
//
// What is sent is the run's name, the message's id and the text: nothing
// else (`REPLY_FIELDS`, which infra/sandbox/README.md lists and
// tests/what-leaves-the-machine.test.ts holds every body to). The text has
// the run's own token and the secrets its machine holds taken out by value
// (`heldSecrets`, lib/wrap-up.mjs `withoutSecrets`), then anything shaped
// like a token (lib/scrub.mjs, the desk's own list, read in its first 8,000
// characters: `withoutShapes`), and only then is cut
// to the desk's 2,000 characters, so a cut never leaves half a token. The
// desk scrubs and cuts it again. A net, not a proof: a secret with no shape
// that the machine does not know it holds is sent as the agent wrote it.
//
// Sent only from a laptop that has been told replies are sent (told.json at
// SENDS_VERSION) and with ALYDASH_SEND_PROMPT on: the switch that holds back
// prompt and reply text holds this back too.
//
// No dependencies, Node 20+.

import { join } from 'node:path';
import { SANDBOX_SESSION_ENV } from './sandbox.mjs';
import { withoutEscapes, withoutTokenShapes } from './scrub.mjs';
import { withoutSecrets } from './wrap-up.mjs';

export const REPLY_MAX = 2000;
// Gate 8 (2026-12-03, security S2). How much of a reply is read for shapes,
// the desk's own bound (run-reply.ts): four times what is sent.
export const REPLY_READ_MAX = 8000;
export const REPLY_PATH = '/api/sessions/reply';
// Every field a reply's body may carry, in the order it is written.
export const REPLY_FIELDS = ['run', 'message', 'text', 'from'];
// A message's id as the desk writes one, and takes one back.
export const MESSAGE_ID = /^[A-Za-z0-9_-]{1,100}$/;
// How many shown messages a session remembers as not yet answered.
export const ASKED_MAX = 5;

export const isMessageId = (id) => typeof id === 'string' && MESSAGE_ID.test(id);

// Where reply.mjs notes the messages the desk has an answer to, for the
// hook's next Stop to read and remove. A file of its own, so the command
// never writes the session's state while a hook does.
export const repliedFile = (sessions, sessionId) => join(sessions, `${sessionId}.replied.json`);

// Gate 6 (2026-12-03). The secrets a session's machine holds, by value, for
// a reply to have taken out whatever their shape: the ones a failed step's
// line has taken out (lib/sandbox.mjs `stepLine`: the names a session signs
// in with, SANDBOX_SESSION_ENV), and whatever else its runner hands it
// (the names ALYDASH_RUNNER_ENV lists) under a name that says it is a
// secret. Read from the session's own environment, which is where the
// command and the hook run. A value under eight characters is no secret
// worth a row of stars in every sentence that holds the word.
const SECRET_NAME = /TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|KEY|AUTH/i;
const HELD_MIN = 8;
export function heldSecrets(env) {
  const listed = String(env?.ALYDASH_RUNNER_ENV ?? '').split(',').map((name) => name.trim()).filter((name) => name !== '' && SECRET_NAME.test(name));
  const values = [...new Set([...SANDBOX_SESSION_ENV, ...listed])].map((name) => String(env?.[name] ?? '').trim());
  return [...new Set(values.filter((value) => value.length >= HELD_MIN))];
}

// The text as sent: its line breaks made one kind (so a token a terminal
// wrapped is one token), scrubbed by value and then by shape, trimmed, then
// cut by characters. Null when nothing is left to say.
export function replyText(text, token, secrets = []) {
  if (typeof text !== 'string') return null;
  // Gate 8 (2026-12-03, security S1). A terminal's escape sequences go whole
  // and first, so a token after a colour code is a token to every shape and
  // a held secret a code splits is still its value.
  let out = withoutEscapes(text.replace(/\r\n?/g, '\n'));
  for (const secret of [token, ...secrets]) out = withoutSecrets(out, secret);
  const clean = withoutShapes(out.trim()).trim();
  return clean === '' ? null : [...clean].slice(0, REPLY_MAX).join('');
}

// Gate 8 (security S2). The shapes are read in the first `REPLY_READ_MAX`
// characters, after what the machine holds has been taken out of the whole
// by its value. The 8,000th character can fall inside a token, and a token
// cut short may be no token to its shape; that half is past the 2,000 sent
// unless the scrub took most of what stood before it, so when the first
// 8,000 came to under twice what is sent, the whole text is read instead.
function withoutShapes(text) {
  const points = [...text];
  if (points.length <= REPLY_READ_MAX) return withoutTokenShapes(text);
  const read = withoutTokenShapes(points.slice(0, REPLY_READ_MAX).join(''));
  return [...read].length >= 2 * REPLY_MAX ? read : withoutTokenShapes(text);
}

// The body of one reply, or null when there is nothing the desk would take.
export function replyBody({ run, message, text, token, turn = false, secrets = [] }) {
  if (typeof run !== 'string' || run === '' || !isMessageId(message)) return null;
  const said = replyText(text, token, secrets);
  if (said === null) return null;
  return { run, message, text: said, ...(turn ? { from: 'turn' } : {}) };
}

// The replies a Stop files: the turn's last words for each message the
// session was shown (`state.asked`) and did not answer by the command
// (`replied`).
export function turnReplies(state, lastWords, { token, replied = [], secrets = [] }) {
  const asked = Array.isArray(state?.asked) ? state.asked.filter(isMessageId) : [];
  const done = new Set(replied);
  const bodies = [];
  for (const message of asked) {
    if (done.has(message)) continue;
    const body = replyBody({ run: state.run, message, text: lastWords, token, turn: true, secrets });
    if (body !== null) bodies.push(body);
  }
  return bodies;
}
