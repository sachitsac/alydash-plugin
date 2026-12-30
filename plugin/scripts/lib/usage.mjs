// ALYDAS-265. What a plain session has spent, counted on the laptop. No hook
// is handed a token count or a cost (checked against the hooks reference on
// 2026-10-05), but every hook is handed `transcript_path`, the session's own
// JSONL, in which each answer from the model carries its `usage`. This file
// adds those numbers up and prices them. Only the sums ever leave it: no line
// of the transcript, and nothing of a message but its id, its model's name
// and its four token counts, is kept or sent.
//
// It reads as the pipeline does (`read_session` and `price_message` in
// skills/feature-pipeline/scripts/pipeline.py): each message id counted once,
// a `<synthetic>` line that spent nothing skipped, and the session's
// subagents, whose transcripts sit beside it in `<session>/subagents/`.
// Neither the transcript's shape nor that folder is documented, so a
// transcript that does not read this way counts as nothing spent and the page
// shows a dash.
//
// The cost is an estimate: list prices, and only the calls the transcripts
// hold. It is sent as a floor (`costExact: false`), which the desk says as
// "at least".
//
// Read a piece at a time: the state keeps, for each file, how far it has been
// read and the last few message ids, so a hook reads only what was appended
// since the one before.
//
// ALYDAS-1153. And what was billed: each advisor call a message carries
// (`advisor_calls` in pipeline.py), at its own model, and the calls Claude
// Code billed but wrote only as a marker, read off its `cost-state` lines by
// pipeline.py's `unwritten_calls` rule (ALYDAS-1107). For that the state also
// keeps a small `bill` record (`billFrom` below): no line of a transcript,
// only counters, model names, timestamps and bill totals.

import { closeSync, fstatSync, openSync, readSync, readdirSync } from 'node:fs';
import { join } from 'node:path';

// Dollars per million tokens: input, cache write kept 5 minutes, cache write
// kept an hour, cache read, output. `PRICES` in pipeline.py, list prices of
// 2026-06-24; tests/plugin/usage.test.ts pins this table to that one, so a
// price changed there fails here.
export const PRICES = Object.freeze({
  'claude-opus-5-5': [4.0, 5.0, 8.0, 0.2, 20.0],
  'claude-sonnet-5': [2.0, 2.5, 4.0, 0.2, 10.0],
  'claude-fable-5-1': [10.0, 12.5, 20.0, 0.25, 50.0],
  'claude-haiku-4-5': [1.0, 1.25, 2.0, 0.1, 5.0],
  'claude-haiku-4-5-20251001': [1.0, 1.25, 2.0, 0.1, 5.0],
  // ALYDAS-1029, S4: Fable 5.2, Opus 5, Sonnet 5.5 and Haiku 5.5, as S1 added
  // them to pipeline.py from the Claude platform docs' pricing page (2026-12-21).
  'claude-fable-5-2': [8.0, 10.0, 16.0, 0.2, 40.0],
  'claude-opus-5': [5.0, 6.25, 10.0, 0.5, 25.0],
  'claude-sonnet-5-5': [2.0, 2.5, 4.0, 0.1, 10.0],
  'claude-haiku-5-5': [0.1, 0.125, 0.2, 0.01, 0.5],
  // Opus 5.6 and Sonnet 5.6, from the same page (2026-12-23).
  'claude-opus-5-6': [4.0, 5.0, 8.0, 0.2, 20.0],
  'claude-sonnet-5-6': [2.0, 2.5, 4.0, 0.1, 10.0],
});
// ALYDAS-1029, S4 (S1's `LONG_PRICES`, Ask 6f1d0631: tiered). A model whose
// price rises with a long prompt: [over, figures]. A message whose prompt
// (input, cache read and cache write together) is over `over` tokens is
// priced with these. A price set on the desk replaces both tiers.
export const LONG_PRICES = Object.freeze({
  'claude-haiku-5-5': [100_000, [0.5, 0.625, 1.0, 0.05, 2.5]],
});

const SYNTHETIC_MODEL = '<synthetic>';
// The most of one file read by one hook; the rest is read by the next. A hook
// has ten seconds, and a resumed session's transcript can be very large.
export const READ_MAX_BYTES = 32 * 1024 * 1024;
// How many message ids a file remembers, so one answer written once per
// content block (the same id on lines a few apart) is counted once.
const IDS_KEPT = 16;
// How many subagent transcripts one session's count follows.
export const SUBAGENTS_MAX = 200;
// TOKENS_MAX in packages/modules/runs/src/heartbeat-body.ts and LEDGER_BOUNDS.costUsd in
// packages/modules/runs/src/ledger-bounds.ts.
// ALYDAS-543: the largest whole number a JS number holds exactly, as the
// desk's `bigint` columns allow, so a long session's real total is sent.
export const TOKENS_MAX = Number.MAX_SAFE_INTEGER;
export const COST_MAX = 99_999_999;

const count = (value) => (typeof value === 'number' && Number.isFinite(value) && value > 0 ? value : 0);

// ALYDAS-861, S9 (ruling deabb6c6). The table a count prices by: the desk's
// prices (`readDeskPrices` in desk-prices.mjs, `{ model: figures }`) over
// `PRICES`, a model the desk names taking the desk's figures and every other
// model the plugin's own. Pure; `PRICES` itself does not change.
export function withDeskPrices(desk) {
  const table = Object.create(null);
  for (const [model, figures] of Object.entries(PRICES)) table[model] = figures;
  if (desk !== null && typeof desk === 'object') {
    for (const model of Object.keys(desk)) table[model] = desk[model];
  }
  return Object.freeze(table);
}

// The id a price is listed under: `claude-opus-5-5[1m]` is `claude-opus-5-5`,
// and a dated id is its base when the table lists the base and not the date.
// S9: in the table the count prices by, the desk's and `PRICES` both.
export function baseModel(model, prices = PRICES) {
  const plain = String(model ?? '').replace(/\[[^\]]*\]$/, '');
  if (Object.hasOwn(prices, plain)) return plain;
  const undated = plain.replace(/-\d{8}$/, '');
  return Object.hasOwn(prices, undated) ? undated : plain;
}

// Dollars for one message at the table's prices (list prices, or the desk's
// over them), or null for a model the table does not list. A cache write
// with no split, or the part its split does not account for, is priced as
// kept 5 minutes.
export function priceMessage(model, usage, prices = PRICES) {
  const base = baseModel(model, prices);
  if (!Object.hasOwn(prices, base)) return null;
  return priceAt(longTier(base, usage, prices) ?? prices[base], usage);
}

// ALYDAS-1153. Dollars for calls billed and never written, added up: the
// table's row for the model and never its long-prompt tier, since the sum is
// many calls and not one long prompt (pipeline.py, Gate 8 F2 of ALYDAS-1107).
function priceShare(model, usage, prices) {
  const base = baseModel(model, prices);
  return Object.hasOwn(prices, base) ? priceAt(prices[base], usage) : null;
}

function priceAt(price, usage) {
  const split = usage?.cache_creation !== null && typeof usage?.cache_creation === 'object' ? usage.cache_creation : {};
  const hour = count(split.ephemeral_1h_input_tokens);
  const minutes = count(split.ephemeral_5m_input_tokens);
  const rest = Math.max(0, count(usage?.cache_creation_input_tokens) - minutes - hour);
  return (
    (price[0] * count(usage?.input_tokens) +
      price[1] * (minutes + rest) +
      price[2] * hour +
      price[3] * count(usage?.cache_read_input_tokens) +
      price[4] * count(usage?.output_tokens)) /
    1_000_000
  );
}

// ALYDAS-1029, S4. The long-prompt figures for a message on `base`, or null
// when the model has one tier, the prompt is not over its threshold, or the
// table's figures for it are the desk's (`withDeskPrices` keeps the plugin's
// own row, the same array, for every model the desk does not name).
function longTier(base, usage, prices) {
  if (!Object.hasOwn(LONG_PRICES, base) || prices[base] !== PRICES[base]) return null;
  const [over, figures] = LONG_PRICES[base];
  const prompt = count(usage?.input_tokens) + count(usage?.cache_read_input_tokens) + count(usage?.cache_creation_input_tokens);
  return prompt > over ? figures : null;
}

// Every token of one message: input, both halves of the cache, and output,
// which is what the pipeline's `tokens` is.
export function tokensOf(usage) {
  return (
    count(usage?.input_tokens) +
    count(usage?.cache_creation_input_tokens) +
    count(usage?.cache_read_input_tokens) +
    count(usage?.output_tokens)
  );
}

// ALYDAS-697, S5. The models the table has no price for, named so the desk
// can say which (`unpriced` on the beat): the newest UNPRICED_KEPT distinct,
// each as `baseModel` lists it, and only a name the desk takes. Both are
// copies of the desk's bounds (`SESSION_FACT_BOUNDS.unpriced` and
// `UNPRICED_MODEL` in packages/modules/runs/src/heartbeat-body.ts), pinned
// by tests/plugin/usage.test.ts; the plugin imports nothing of the desk. A
// name outside it (`<synthetic>`, a blank model) is counted in tokens and not
// named.
export const UNPRICED_KEPT = 5;
export const UNPRICED_NAME = /^[A-Za-z0-9._:\[\]-]{1,100}$/;

const EMPTY = Object.freeze({ tokens: 0, costUsd: 0, priced: 0, files: {} });

// The count with its sums at nothing and its place in every file kept: a new
// run in the same session counts from here on. Its unpriced models go with
// the sums (no list is none, as in a state written before ALYDAS-697).
// ALYDAS-1153: and its bill record, or the next bill line would find the
// whole segment unwritten and add it again.
export function restartUsage(usage) {
  return { ...EMPTY, files: { ...(usage?.files ?? {}) }, ...(usage?.bill === undefined ? {} : { bill: usage.bill }) };
}

// A kept list of names, as the state file holds it, read back: names only,
// each the desk takes, distinct, the newest UNPRICED_KEPT.
function unpricedOf(list) {
  if (!Array.isArray(list)) return [];
  const kept = [];
  for (const name of list) {
    if (typeof name !== 'string' || !UNPRICED_NAME.test(name)) continue;
    const at = kept.indexOf(name);
    if (at !== -1) kept.splice(at, 1);
    kept.push(name);
  }
  return kept.slice(-UNPRICED_KEPT);
}

// One model the table could not price, named newest: moved to the end when
// it is named already, and the oldest let go past UNPRICED_KEPT.
function nameUnpriced(sums, model, prices) {
  const name = baseModel(model, prices);
  if (!UNPRICED_NAME.test(name)) return;
  const at = sums.unpriced.indexOf(name);
  if (at !== -1) sums.unpriced.splice(at, 1);
  sums.unpriced.push(name);
  if (sums.unpriced.length > UNPRICED_KEPT) sums.unpriced.shift();
}

// ---------- ALYDAS-1153: what was billed ----------
//
// The rule is `unwritten_calls` in pipeline.py, which reads a session whole;
// here it runs a piece at a time with `bill` carried between hooks:
//   seg      [[startTime, last total, { model: counters }], ...]: per segment
//            (a resume writes a new startTime) its last bill total and its
//            running count, everything written in it plus what was added
//   written  { model: counters }: written since the last bill line
//   marker   whether a compaction or an away recap was seen since
//   ts       the main file's last timestamp, in ms, or null
//   pending  [[ms, model, ...counters], ...]: helper calls read and not yet
//            passed by a bill line, each with its own time
//   start    a state from before the record: its first bill line starts it
// Counters are input, cache write, cache read and output, in that order.
const COUNTERS = ['input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens', 'output_tokens'];
const BILL_COUNTERS = ['inputTokens', 'cacheCreationInputTokens', 'cacheReadInputTokens', 'outputTokens'];
const MARKERS = ['compact_boundary', 'away_summary'];
// The most helper calls kept waiting for a bill line, and of segments kept.
// Past PENDING_MAX the oldest are counted as written now, before the next
// bill line, as they most likely would be; the state stays small.
export const PENDING_MAX = 2000;
const SEGMENTS_KEPT = 20;

const counters = (list) => (Array.isArray(list) && list.length === 4 ? list.map(count) : [0, 0, 0, 0]);
const modelsOf = (table) => {
  const out = {};
  if (table !== null && typeof table === 'object' && !Array.isArray(table)) {
    for (const [model, list] of Object.entries(table)) out[model] = counters(list);
  }
  return out;
};

// The bill record as the state file holds it, read back, a copy: `previous`
// is never changed. No record with files already read is a state from
// before ALYDAS-1153, whose written counters are unknown.
function billFrom(raw, read) {
  if (raw === null || typeof raw !== 'object') {
    return { seg: [], written: {}, marker: false, ts: null, pending: [], ...(read ? { start: true } : {}) };
  }
  const seg = (Array.isArray(raw.seg) ? raw.seg : [])
    .filter((one) => Array.isArray(one) && typeof one[0] === 'string')
    .map(([key, total, counted]) => [key, typeof total === 'number' ? total : null, modelsOf(counted)]);
  const pending = (Array.isArray(raw.pending) ? raw.pending : [])
    .filter((one) => Array.isArray(one) && typeof one[0] === 'number' && typeof one[1] === 'string')
    .map(([ms, model, ...rest]) => [ms, model, ...counters(rest)]);
  return {
    seg,
    written: modelsOf(raw.written),
    marker: raw.marker === true,
    ts: typeof raw.ts === 'number' && Number.isFinite(raw.ts) ? raw.ts : null,
    pending,
    ...(raw.start === true ? { start: true } : {}),
  };
}

const stampOf = (value) => {
  if (typeof value !== 'string' || value === '') return null;
  const ms = Date.parse(value);
  return Number.isFinite(ms) ? ms : null;
};

function addTo(table, model, list) {
  const acc = (table[model] ??= [0, 0, 0, 0]);
  for (let i = 0; i < 4; i += 1) acc[i] += list[i];
}

// Every call one message paid for, as [model, usage]: the message, then each
// advisor call it carries at the advisor's model (`priced_calls`). Claude Code
// writes an advisor call only as an `iterations` entry, whose tokens the
// message's own usage leaves out.
function callsOf(model, usage) {
  const calls = [[model, usage]];
  if (Array.isArray(usage.iterations)) {
    for (const it of usage.iterations) {
      if (it !== null && typeof it === 'object' && it.type === 'advisor_message') calls.push([typeof it.model === 'string' ? it.model : '', it]);
    }
  }
  return calls;
}

// One call's tokens and cost added to `sums`.
function addCall(sums, model, usage, cost) {
  sums.tokens += tokensOf(usage);
  if (cost !== null) {
    sums.costUsd += cost;
    sums.priced += 1;
  } else {
    nameUnpriced(sums, model, sums.prices);
  }
}

// One answer from the model on a transcript line, added to `sums` unless its
// message was counted already: the calls it paid for, or null. `ids` is the
// file's remembered ids, newest last.
function addAnswer(line, sums, ids) {
  if (line?.type !== 'assistant') return null;
  const message = line.message;
  const usage = message?.usage;
  if (usage === null || typeof usage !== 'object') return null;
  if (message.model === SYNTHETIC_MODEL && tokensOf(usage) === 0) return null;
  const id = message.id ?? line.requestId ?? line.uuid;
  if (typeof id === 'string') {
    if (ids.includes(id)) return null;
    ids.push(id);
    if (ids.length > IDS_KEPT) ids.shift();
  }
  const calls = callsOf(message.model, usage);
  for (const [model, u] of calls) addCall(sums, model, u, priceMessage(model, u, sums.prices));
  return calls;
}

const parse = (text) => {
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
};

// A line of a helper's transcript: its spend, and its calls kept waiting for
// a bill line with the line's own time. A call with no time is never in the
// rule's written counters (`read_session` keeps only stamped messages).
function helperLine(text, sums, ids, bill) {
  // Most lines are not an answer from the model, and are never parsed.
  if (!text.includes('"usage"')) return;
  const line = parse(text);
  const calls = addAnswer(line, sums, ids);
  const ms = stampOf(line?.timestamp);
  if (calls === null || ms === null) return;
  for (const [model, u] of calls) bill.pending.push([ms, baseModel(model, sums.prices), ...COUNTERS.map((c) => count(u[c]))]);
}

// A line of the session's own transcript: its spend, and the bill's
// bookkeeping, in the order `unwritten_calls` reads it.
function mainLine(text, sums, ids, bill) {
  if (!text.includes('"timestamp"') && !text.includes('"usage"') && !text.includes('"cost-state"')) return;
  const line = parse(text);
  if (line === null || typeof line !== 'object') return;
  const ms = stampOf(line.timestamp);
  if (ms !== null) bill.ts = ms;
  if (line.type === 'assistant') {
    const calls = addAnswer(line, sums, ids);
    for (const [model, u] of calls ?? []) addTo(bill.written, baseModel(model, sums.prices), COUNTERS.map((c) => count(u[c])));
  } else if (line.type === 'system' && MARKERS.includes(line.subtype) && ms !== null) {
    bill.marker = true;
  } else if (line.type === 'cost-state' && bill.ts !== null) {
    billed(line, sums, bill);
  }
}

// A `cost-state` line: what it billed beyond what its segment has counted,
// added when a marker was seen since the last one.
function billed(line, sums, bill) {
  const key = String(line.startTime ?? null);
  const total = typeof line.totalCostUSD === 'number' ? line.totalCostUSD : null;
  let seg = bill.seg.find((one) => one[0] === key);
  // A line that repeats its segment's total is the same bill written again.
  if (seg !== undefined && seg[1] === total) return;
  // Helper calls made by the time of this line are written in its window.
  const later = [];
  for (const call of bill.pending) {
    if (call[0] <= bill.ts) addTo(bill.written, call[1], call.slice(2));
    else later.push(call);
  }
  bill.pending = later;
  if (seg === undefined) {
    seg = [key, total, {}];
    bill.seg.push(seg);
    if (bill.seg.length > SEGMENTS_KEPT) bill.seg.shift();
  }
  seg[1] = total;
  const bills = {};
  const usage = line.modelUsage;
  if (usage !== null && typeof usage === 'object') {
    for (const [model, mu] of Object.entries(usage)) addTo(bills, baseModel(model, sums.prices), BILL_COUNTERS.map((k) => count(mu?.[k])));
  }
  const counted = seg[2];
  if (bill.start) {
    // A state from before the record: what its segment counted is unknown,
    // so the record starts here and this window adds nothing.
    for (const [model, list] of Object.entries(bills)) counted[model] = [...list];
    delete bill.start;
  } else {
    for (const [model, list] of Object.entries(bill.written)) addTo(counted, model, list);
    for (const [model, list] of Object.entries(bills)) {
      const have = (counted[model] ??= [0, 0, 0, 0]);
      const gap = list.map((v, i) => Math.max(0, v - have[i]));
      for (let i = 0; i < 4; i += 1) have[i] = Math.max(have[i], list[i]);
      if (!bill.marker || !gap.some((v) => v > 0)) continue;
      const share = Object.fromEntries(COUNTERS.map((c, i) => [c, gap[i]]));
      addCall(sums, model, share, priceShare(model, share, sums.prices));
    }
  }
  bill.written = {};
  bill.marker = false;
}

// Reads what `path` gained since `place` (`{ at, ids }`) into `sums`, whole
// lines only, and answers the new place. A file that is not there, or shrank,
// is left where it was.
function readFrom(path, place, sums, bill, eachLine) {
  const from = Number.isInteger(place?.at) && place.at >= 0 ? place.at : 0;
  const ids = Array.isArray(place?.ids) ? place.ids.filter((id) => typeof id === 'string').slice(-IDS_KEPT) : [];
  let file;
  try {
    file = openSync(path, 'r');
  } catch {
    return { at: from, ids };
  }
  try {
    const size = fstatSync(file).size;
    if (size <= from) return { at: from, ids };
    const buffer = Buffer.alloc(Math.min(size - from, READ_MAX_BYTES));
    const read = readSync(file, buffer, 0, buffer.length, from);
    const end = buffer.lastIndexOf(0x0a, read - 1);
    // No whole line yet. A single line longer than the window is stepped
    // over, so the count is never stuck behind it.
    if (end === -1) return { at: read === READ_MAX_BYTES ? from + read : from, ids };
    for (const text of buffer.toString('utf8', 0, end).split('\n')) eachLine(text, sums, ids, bill);
    return { at: from + end + 1, ids };
  } finally {
    closeSync(file);
  }
}

// The session's spend so far: `previous` (a session's `usage` as its state
// file keeps it, or nothing) with whatever its transcripts gained since.
// `{ tokens, costUsd, priced, unpriced, files }`: every token, the dollars of
// the messages that could be priced, how many those were, the models that
// could not be (ALYDAS-697), and each file's place.
// ALYDAS-861, S9: `prices` is the table the new lines are priced by
// (`withDeskPrices`), `PRICES` when none is given. Only lines read now use
// it: the sums already made stay as they were.
// ALYDAS-1153: and `bill`, the record the billed calls are read by.
export function readUsage(transcriptPath, previous, prices = PRICES) {
  const before = previous !== null && typeof previous === 'object' ? previous : EMPTY;
  const sums = {
    tokens: count(before.tokens),
    costUsd: count(before.costUsd),
    priced: count(before.priced),
    unpriced: unpricedOf(before.unpriced),
    prices,
  };
  const places = before.files !== null && typeof before.files === 'object' ? before.files : {};
  const files = {};
  const done = (bill) => {
    delete sums.prices;
    return bill === undefined ? { ...sums, files } : { ...sums, files, bill };
  };
  if (typeof transcriptPath !== 'string' || !transcriptPath.endsWith('.jsonl')) {
    Object.assign(files, places);
    return done(before.bill);
  }
  const bill = billFrom(before.bill, Object.keys(places).length > 0);
  const folder = join(transcriptPath.slice(0, -'.jsonl'.length), 'subagents');
  let names = [];
  try {
    names = readdirSync(folder).filter((name) => /^agent-[A-Za-z0-9_-]{1,80}\.jsonl$/.test(name)).sort();
  } catch {
    // No subagents.
  }
  // The ones already followed first, so a file past the limit is never one
  // whose earlier lines were counted.
  const followed = names.filter((name) => Object.hasOwn(places, name));
  const fresh = names.filter((name) => !Object.hasOwn(places, name));
  // ALYDAS-1153: the helpers before the session's own file, so a helper call
  // made before a bill line is waiting when the line is read, whole or in
  // pieces, as `unwritten_calls` files it by its own time.
  for (const name of [...followed, ...fresh].slice(0, SUBAGENTS_MAX)) {
    files[name] = readFrom(join(folder, name), places[name], sums, bill, helperLine);
  }
  files[''] = readFrom(transcriptPath, places[''], sums, bill, mainLine);
  // Bounded only now: a whole read holds every helper call before any bill
  // line. The oldest by their own time go first.
  if (bill.pending.length > PENDING_MAX) bill.pending.sort((a, b) => a[0] - b[0]);
  while (bill.pending.length > PENDING_MAX) {
    const [, model, ...list] = bill.pending.shift();
    addTo(bill.written, model, list);
  }
  return done(bill);
}

// What a beat says of a count: `{ tokens, costUsd }`, each within the desk's
// wall, the cost to four places and null when no message could be priced
// (the desk would draw a 0 as "$0.00"). Null when there is no count.
// ALYDAS-697, S5: and `unpriced`, the models named that could not be priced,
// newest last, only when there is one; the beat sends it once told
// SENDS_VERSION 4 (`withDoing` in session.mjs).
export function usageFigures(usage) {
  if (usage === null || typeof usage !== 'object') return null;
  // Nothing read (no transcript, or one in a shape this does not know) is
  // nothing known, not a session that spent nothing.
  if (count(usage.tokens) === 0) return null;
  const priced = count(usage.priced) > 0;
  const unpriced = unpricedOf(usage.unpriced);
  return {
    tokens: Math.min(Math.round(count(usage.tokens)), TOKENS_MAX),
    costUsd: priced ? Math.min(Math.round(count(usage.costUsd) * 10_000) / 10_000, COST_MAX) : null,
    ...(unpriced.length === 0 ? {} : { unpriced }),
  };
}
