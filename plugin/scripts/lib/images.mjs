// ALYDAS-1065, S4 and S5. A start's images, for both runners: the laptop's
// worker and a sandbox machine. The desk hands over what they are and a key
// with the start; each is fetched here before the session, checked against
// the size and hash handed over, and written as a file outside the checkout,
// and the prompt then names the files.
//
// Outside the checkout, in the plugin's own data folder, so a `git add .` of
// the agent's never takes them in, and no ignore rule of the repository's has
// to know of them. An agent in auto permission mode opens a file there.
//
// Nothing here prints. A sentence that says why an image could not be had
// names the image and never the key or the token.

import { createHash } from 'node:crypto';
import { mkdirSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { postForBytes } from './desk.mjs';

export const IMAGE_PATH = '/api/sessions/start-image';
// How long one image may take, and the waits between the three tries of one.
export const IMAGE_TIMEOUT_MS = 30_000;
export const IMAGE_WAITS_MS = Object.freeze([2_000, 5_000]);
const EXTENSIONS = Object.freeze({ 'image/png': 'png', 'image/jpeg': 'jpg', 'image/webp': 'webp' });
// The desk's START_ID (runs' run-start-state.ts), copied: only such an id is
// made into a folder.
const START_ID = /^[A-Za-z0-9_-]{1,100}$/;

const isImage = (one) =>
  one !== null && typeof one === 'object' &&
  typeof one.id === 'string' && one.id !== '' && typeof one.name === 'string' &&
  Object.hasOwn(EXTENSIONS, one.type) && Number.isInteger(one.bytes) && typeof one.sha256 === 'string';

// A start's images as handed over: null for a start with none. One whose
// images cannot be read is never taken for one with none: it is an empty
// hand-over, which `fetchImages` fails.
export function imagesOf(raw) {
  if (raw === undefined) return null;
  const whole = raw !== null && typeof raw === 'object' && typeof raw.key === 'string' && raw.key !== '' && Array.isArray(raw.files) && raw.files.length > 0 && raw.files.every(isImage);
  return whole ? { key: raw.key, files: raw.files.map(({ id, name, type, bytes, sha256 }) => ({ id, name, type, bytes, sha256 })) } : { key: '', files: [] };
}

// What of a name reaches a path and the prompt: a person chose it, or a page
// they saved a picture from did, so it is letters, digits and `._-` alone.
function fileName(name, at, type) {
  const last = name.split(/[\\/]/).at(-1).replace(/\.[A-Za-z0-9]{1,5}$/, '');
  const safe = last.normalize('NFKD').replace(/[^A-Za-z0-9._-]+/g, '-').replace(/^[-.]+/, '').slice(0, 60).replace(/[-.]+$/, '');
  return `${at + 1}-${safe === '' ? 'image' : safe}.${EXTENSIONS[type]}`;
}

const folderOf = (dataDir, start) => join(dataDir, 'start-images', start);
const said = (name) => {
  const line = name.replace(/[\p{Cc}\p{Cf}]+/gu, ' ').trim();
  return [...line].length > 60 ? `${[...line].slice(0, 59).join('')}…` : line;
};
const failure = (what) => ({ ok: false, why: `${what}, so the agent was not started. Start again: its images are still picked.` });

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function bytesOf({ desk, token, start, key, image, waits, timeoutMs }) {
  let why = '';
  for (let tries = 0; ; tries += 1) {
    const answer = await postForBytes(`${desk}${IMAGE_PATH}`, { start, image: image.id, key }, { token, timeoutMs }).catch(() => null);
    if (answer === null) why = 'the desk could not be reached';
    else if (answer.status === 200) {
      if (answer.bytes.length === image.bytes && createHash('sha256').update(answer.bytes).digest('hex') === image.sha256) return { bytes: answer.bytes };
      why = 'it did not arrive whole';
    } else if (answer.status < 500 && answer.status !== 429) return { why: `the desk refused it (${answer.status})` };
    else why = `the desk answered ${answer.status}`;
    if (tries >= waits.length) return { why };
    await sleep(waits[tries]);
  }
}

// Every image of the start as a file, in the order picked, or why not: all of
// them or none, so an agent never starts with some.
export async function fetchImages({ desk, token, start, images, dataDir, waits = IMAGE_WAITS_MS, timeoutMs = IMAGE_TIMEOUT_MS }) {
  if (images.files.length === 0 || !START_ID.test(start)) return failure('What the desk said of its images could not be read');
  const dir = folderOf(dataDir, start);
  const paths = [];
  let name = '';
  try {
    rmSync(dir, { recursive: true, force: true });
    for (const [at, image] of images.files.entries()) {
      name = said(image.name);
      const got = await bytesOf({ desk, token, start, key: images.key, image, waits, timeoutMs });
      if (got.bytes === undefined) {
        rmSync(dir, { recursive: true, force: true });
        return failure(`The image "${name}" could not be fetched: ${got.why}`);
      }
      const path = join(dir, fileName(image.name, at, image.type));
      mkdirSync(dir, { recursive: true, mode: 0o700 });
      writeFileSync(path, got.bytes, { mode: 0o600, flag: 'wx' });
      paths.push(path);
    }
  } catch (error) {
    try {
      rmSync(dir, { recursive: true, force: true });
    } catch {}
    return failure(`The image "${name === '' ? said(images.files[0].name) : name}" could not be saved here (${typeof error?.code === 'string' ? error.code : 'the disk refused it'})`);
  }
  return { ok: true, paths };
}

// The prompt a session is given, with the files named at its end.
export function withImages(prompt, paths) {
  if (paths.length === 0) return prompt;
  const one = paths.length === 1;
  return [
    `${prompt}\n`,
    `The person who started this run attached ${one ? '1 image. Read it' : `${paths.length} images. Read each one`} before you start:`,
    ...paths.map((path) => `- ${path}`),
    one ? 'It is outside the checkout. Do not commit it unless you are asked to.' : 'They are outside the checkout. Do not commit them unless you are asked to.',
  ].join('\n');
}

// What was fetched for a start that is not launched after all.
export function clearImages(dataDir, id) {
  if (!START_ID.test(id)) return;
  try {
    rmSync(folderOf(dataDir, id), { recursive: true, force: true });
  } catch {}
}

// A laptop keeps what a start was given for a week, as long as a person may
// come back to its session. Cleared by the worker, and only for a start it
// filed as done: `seen` is what it filed of the starts it began.
export const IMAGES_KEPT_MS = 7 * 24 * 60 * 60 * 1000;
export function clearOldImages(dataDir, seen, now = Date.now()) {
  for (const [id, began] of Object.entries(seen ?? {})) {
    if (began?.done !== true || !START_ID.test(id)) continue;
    const dir = folderOf(dataDir, id);
    try {
      if (now - statSync(dir).mtimeMs > IMAGES_KEPT_MS) rmSync(dir, { recursive: true, force: true });
    } catch {}
  }
}
