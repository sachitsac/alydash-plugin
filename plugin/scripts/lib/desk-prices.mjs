// ALYDAS-861, S9 (ruling deabb6c6). The desk's model prices, as a beat's
// reply carries them (`prices`, for a beat that asked `prices: true`), kept on
// this machine one file a desk, so the next hook's count prices by them
// (`withDeskPrices` in usage.mjs). The pipeline (`pipeline.py`, S13) reads and
// writes the same file, so what follows is a contract both keep:
//
// - The folder: that of ALYDASH_CREDENTIALS when it is set and absolute (the
//   worker sets it to its own data folder's), else CLAUDE_PLUGIN_DATA when it
//   is absolute, else none, and nothing is kept or read.
// - The file: `prices-<desk hash>.json` in that folder. `<desk hash>` is the
//   SHA-256, lower-case hex, of the UTF-8 string `deskKey` answers: the desk
//   URL as `pipeline.py`'s `same_desk` compares it, written as
//   `<scheme>://<host>[:<port>]<path>`, the URL trimmed, scheme and host
//   lower-cased, `:<port>` only when the URL gives one (as a decimal number),
//   the path with every trailing slash taken off; no user, query or fragment.
// - The body: `{ "desk": <the desk URL as the beat was sent to>, "at": <the
//   instant it was written, ISO 8601 in UTC>, "prices": [{ "model": <name>,
//   "figures": [input, cache write 5 min, cache write 1 hour, cache read,
//   output] }] }`, dollars per million tokens, the reply's rows as it sent
//   them, at most DESK_PRICES_MAX. Mode 0600, written whole through a
//   temporary file and a rename.
// - Reading: a file that is missing, unreadable, not JSON, of another desk, or
//   not that shape is no desk price at all (price by `PRICES` alone). A row
//   whose name is not one a beat may send (`UNPRICED_NAME`) or whose figures
//   are not five numbers from 0 to MODEL_PRICE_MAX is left out, and the rest
//   are read.
// - A reply with `prices` (an empty list too) replaces the file; one without
//   it (an older desk) leaves the file as it was.

import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { dirname, isAbsolute, join } from 'node:path';
import { writePrivateJson } from './credentials.mjs';
import { UNPRICED_NAME } from './usage.mjs';

// How many rows a file keeps and a read takes. The desk answers only the
// prices set on Spend by hand, a handful; this is the wall.
export const DESK_PRICES_MAX = 200;
// `MODEL_PRICE_MAX` in packages/modules/runs/src/price-figures.ts: the most a
// figure may be on the desk.
export const MODEL_PRICE_MAX = 1000;

// The desk URL as `same_desk` compares it, as one string, or null for a URL
// that names no desk (no scheme, or a port that is not a number). Read the
// way Python's `urllib.parse.urlsplit` reads it, not by `URL`, which drops a
// port that is the scheme's own and would name `:443` another desk's file.
export function deskKey(url) {
  const text = String(url ?? '').trim();
  const parts = /^([A-Za-z][A-Za-z0-9+.-]*):(?:\/\/([^/?#]*))?([^?#]*)/.exec(text);
  if (parts === null) return null;
  const [, scheme, netloc = '', path] = parts;
  const hostPort = netloc.slice(netloc.lastIndexOf('@') + 1);
  let host;
  let port;
  const bracketed = /^\[([^\]]*)\](?::(.*))?$/.exec(hostPort);
  if (bracketed !== null) {
    host = bracketed[1];
    port = bracketed[2];
  } else {
    const at = hostPort.lastIndexOf(':');
    host = at === -1 ? hostPort : hostPort.slice(0, at);
    port = at === -1 ? undefined : hostPort.slice(at + 1);
  }
  let shownPort = '';
  if (port !== undefined && port !== '') {
    if (!/^\d+$/.test(port) || Number(port) > 65535) return null;
    shownPort = `:${Number(port)}`;
  }
  return `${scheme.toLowerCase()}://${host.toLowerCase()}${shownPort}${path.replace(/\/+$/, '')}`;
}

export function deskHash(url) {
  const key = deskKey(url);
  return key === null ? null : createHash('sha256').update(key, 'utf8').digest('hex');
}

// The folder the file lives in, or null.
export function pricesFolderOf(env) {
  const named = String(env?.ALYDASH_CREDENTIALS ?? '').trim();
  if (named !== '' && isAbsolute(named)) return dirname(named);
  const data = String(env?.CLAUDE_PLUGIN_DATA ?? '').trim();
  return data !== '' && isAbsolute(data) ? data : null;
}

export function pricesFileOf(folder, desk) {
  const hash = deskHash(desk);
  return typeof folder !== 'string' || folder === '' || hash === null ? null : join(folder, `prices-${hash}.json`);
}

const figuresKept = (figures) =>
  Array.isArray(figures) && figures.length === 5 && figures.every((one) => typeof one === 'number' && Number.isFinite(one) && one >= 0 && one <= MODEL_PRICE_MAX);

// The rows of a reply or a file that are prices, at most DESK_PRICES_MAX.
function rowsOf(list) {
  if (!Array.isArray(list)) return null;
  return list
    .filter((row) => row !== null && typeof row === 'object' && typeof row.model === 'string' && UNPRICED_NAME.test(row.model) && figuresKept(row.figures))
    .slice(0, DESK_PRICES_MAX)
    .map((row) => ({ model: row.model, figures: [...row.figures] }));
}

// Keeps a reply's rows for `desk`. True when written; false when there is no
// folder, the desk names no file, or `rows` is not a list. A write that fails
// throws, for the caller to say in its one line.
export function keepDeskPrices(folder, desk, rows, now = new Date()) {
  const file = pricesFileOf(folder, desk);
  const kept = rowsOf(rows);
  if (file === null || kept === null) return false;
  writePrivateJson(file, { desk: String(desk), at: now.toISOString(), prices: kept });
  return true;
}

// The desk's prices kept for `desk`, `{ model: figures }` with no prototype,
// or an empty table. Never throws.
export function readDeskPrices(folder, desk) {
  const table = Object.create(null);
  const file = pricesFileOf(folder, desk);
  if (file === null) return table;
  let kept;
  try {
    kept = JSON.parse(readFileSync(file, 'utf8'));
  } catch {
    return table;
  }
  if (kept === null || typeof kept !== 'object' || Array.isArray(kept) || deskKey(kept.desk) !== deskKey(desk)) return table;
  const rows = rowsOf(kept.prices);
  if (rows === null) return table;
  for (const row of rows) table[row.model] = row.figures;
  return table;
}
