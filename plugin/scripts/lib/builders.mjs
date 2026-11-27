// ALYDAS-674, S1. The subagents a session starts ("builders"), as the plugin
// keeps them: one fact file per builder per event, under the session's own
// folder (`sessions/<session>.builders/<agent id>/<event>.json`), each made
// with `wx` so parallel hooks never lose one another's write and need no
// lock. Folded here into what a beat names. Plain Node, no dependencies.
//
// ALYDAS-674, S5. And when each open one was last heard from: its
// transcript's last change (`subagents/agent-<id>.jsonl`'s mtime), named as
// `activeAt`, which the desk reads Quiet by, per builder.
//
// ALYDAS-674, S2. And what each came to: a fact per event (the table in
// docs/plans/2026-11-26-alydas-674-builders.md, S2), the failure that waits
// by its tool use id until a builder is found for it, the sweep that closes
// what is still open when the session ends, and the one-line description,
// from PostToolUse for a background builder and from Claude Code's own
// `agent-<id>.meta.json` for a foreground one. Of a failure, only that it
// failed and when is kept (G5): its `error` is never read.

import { existsSync, mkdirSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

// The desk's bounds (`packages/modules/runs/src/run-builders.ts`
// BUILDER_BOUNDS), pinned to them by tests/plugin/session.test.ts.
export const BUILDERS_PER_BEAT = 40;
export const BUILDER_TYPE_MAX = 100;
export const BUILDER_DESCRIPTION_MAX = 120;
// The desk's BUILDER_ID.
export const BUILDER_ID = /^[A-Za-z0-9_-]{1,80}$/;

// What the desk refuses in a one-line text (`@alydash/core/text`: control
// characters, a tab or a line break, the other line breaks, bidi controls),
// taken out, so a type Claude Code sends with one costs the beat nothing.
const NOT_ON_ONE_LINE = /[\u0000-\u001f\u007f\u0085\u2028\u2029\u202a-\u202e\u2066-\u2069]/g;

// Gate 8 (C1). A lone surrogate made well-formed (U+FFFD), which Postgres's
// jsonb would refuse: `toWellFormed` where the laptop's Node has it (20 and
// up), else the same by hand.
const LONE_SURROGATE = /[\uD800-\uDFFF]/gu;
const wellFormed = (value) => (typeof value.toWellFormed === 'function' ? value.toWellFormed() : value.replace(LONE_SURROGATE, '\uFFFD'));

// One line of at most `max` code points, trimmed; null when nothing is left.
export function oneLine(value, max) {
  if (typeof value !== 'string') return null;
  const kept = [...wellFormed(value).replace(NOT_ON_ONE_LINE, ' ').trim()].slice(0, max).join('').trim();
  return kept === '' ? null : kept;
}

// The folder a session's builders are kept in.
export const buildersDir = (sessions, sessionId) => join(sessions, `${sessionId}.builders`);

function readJson(path) {
  try {
    return JSON.parse(readFileSync(path, 'utf8'));
  } catch {
    return null;
  }
}

// A tool use id as Claude Code writes one (`toolu_...`); it names a file.
export const TOOL_USE_ID = /^[A-Za-z0-9_-]{1,128}$/;
// Where a failure waits for its builder, inside the session's folder. Not a
// builder's folder: `readBuilders` passes it by.
export const BY_TOOL_USE = 'byToolUse';
// How a builder can end, as the desk's BUILDER_OUTCOMES.
const OUTCOMES = new Set(['done', 'error', 'stopped', 'ended']);
const LINE_BREAK = /[\r\n\u0085\u2028\u2029]/;

// The first line of a description, cut to the desk's bound; null when it
// says nothing.
export function descriptionLine(value) {
  return typeof value === 'string' ? oneLine(value.split(LINE_BREAK)[0], BUILDER_DESCRIPTION_MAX) : null;
}

// The folder Claude Code keeps a session's subagents in, beside its
// transcript (as lib/usage.mjs finds it), or null for no transcript.
export function subagentsOf(transcriptPath) {
  return typeof transcriptPath === 'string' && transcriptPath.endsWith('.jsonl') ? join(transcriptPath.slice(0, -'.jsonl'.length), 'subagents') : null;
}

const instant = (value) => typeof value === 'string' && Number.isFinite(Date.parse(value));

// The fact files an event writes, each `{ dir, name, value }` under the
// session's builders folder, or none. Pure: the hook writes them. A
// description is kept only when `describe` (told version 3, and
// ALYDASH_SEND_PROMPT on); a failure's error text is never read.
export function factsOf(event, input, { at, describe }) {
  const when = new Date(at).toISOString();
  if (event === 'SubagentStop') {
    const id = typeof input?.agent_id === 'string' ? input.agent_id : '';
    if (!BUILDER_ID.test(id)) return [];
    const facts = [{ dir: id, name: 'end.json', value: { at: when, outcome: 'done' }, needs: true }];
    // A background builder's stop names it among the session's background
    // tasks, with its description: used only when nothing said it before.
    const task = Array.isArray(input?.background_tasks) ? input.background_tasks.find((one) => one?.id === id) : undefined;
    const description = describe ? descriptionLine(task?.description) : null;
    if (description !== null) facts.push({ dir: id, name: 'told.json', value: { description, background: true, toolUseId: null }, needs: true });
    return facts;
  }
  if (event === 'PostToolUseFailure') {
    const toolUseId = typeof input?.tool_use_id === 'string' ? input.tool_use_id : '';
    if (input?.tool_name !== 'Agent' || !TOOL_USE_ID.test(toolUseId)) return [];
    return [{ dir: BY_TOOL_USE, name: `${toolUseId}.json`, value: { at: when, outcome: 'error' } }];
  }
  if (event !== 'PostToolUse') return [];
  if (input?.tool_name === 'Agent') {
    const id = typeof input?.tool_response?.agentId === 'string' ? input.tool_response.agentId : '';
    if (!BUILDER_ID.test(id)) return [];
    const toolUseId = typeof input?.tool_use_id === 'string' && TOOL_USE_ID.test(input.tool_use_id) ? input.tool_use_id : null;
    const description = describe ? descriptionLine(input?.tool_input?.description) : null;
    const background = input?.tool_response?.status === 'async_launched';
    return [{ dir: id, name: 'told.json', value: { ...(description === null ? {} : { description }), background, toolUseId } }];
  }
  if (input?.tool_name === 'TaskStop') {
    const id = typeof input?.tool_input?.task_id === 'string' ? input.tool_input.task_id : '';
    if (!BUILDER_ID.test(id)) return [];
    return [{ dir: id, name: 'end.json', value: { at: when, outcome: 'stopped' }, needs: true }];
  }
  return [];
}

// One fact file, made with `wx`: the first write wins, and a repeat (a
// foreground agent's second SubagentStop) is a no-op. A fact that `needs`
// its builder is written only where the builder's folder is (a stop for an
// agent this session never saw start, or a TaskStop of a task that is no
// subagent, writes nothing).
function writeFact(dir, fact) {
  const folder = join(dir, fact.dir);
  if (fact.needs && !existsSync(folder)) return;
  mkdirSync(folder, { recursive: true, mode: 0o700 });
  try {
    writeFileSync(join(folder, fact.name), JSON.stringify(fact.value), { flag: 'wx', mode: 0o600 });
  } catch (error) {
    if (error?.code !== 'EEXIST') throw error;
  }
}

export function writeFacts(dir, facts) {
  for (const fact of facts) writeFact(dir, fact);
}

const builderNames = (dir) => {
  try {
    return readdirSync(dir).filter((name) => name !== BY_TOOL_USE && BUILDER_ID.test(name));
  } catch {
    return [];
  }
};
const metaOf = (subagents, id) => (subagents === null ? null : readJson(join(subagents, `agent-${id}.meta.json`)));

// Each failure that waits by its tool use id, matched to the builder whose
// PostToolUse or meta file names that tool use, becomes the builder's own
// `end.json` and stops waiting. Only its outcome and when go across.
export function settleFailures(dir, subagents = null) {
  let waiting = [];
  try {
    waiting = readdirSync(join(dir, BY_TOOL_USE)).filter((name) => name.endsWith('.json') && TOOL_USE_ID.test(name.slice(0, -'.json'.length)));
  } catch {
    return;
  }
  if (waiting.length === 0) return;
  const owners = new Map();
  for (const id of builderNames(dir)) {
    const told = readJson(join(dir, id, 'told.json'));
    const toolUseId = typeof told?.toolUseId === 'string' ? told.toolUseId : metaOf(subagents, id)?.toolUseId;
    if (typeof toolUseId === 'string') owners.set(toolUseId, id);
  }
  for (const name of waiting) {
    const id = owners.get(name.slice(0, -'.json'.length));
    if (id === undefined) continue;
    const fact = readJson(join(dir, BY_TOOL_USE, name));
    if (instant(fact?.at)) writeFact(dir, { dir: id, name: 'end.json', value: { at: fact.at, outcome: 'error' }, needs: true });
    rmSync(join(dir, BY_TOOL_USE, name), { force: true });
  }
}

// SessionEnd: every builder that started and has not ended ends now, as
// `ended` (still open when its session ended), before the ended beat.
export function sweepOpen(dir, at) {
  const when = new Date(at).toISOString();
  for (const id of builderNames(dir)) {
    if (existsSync(join(dir, id, 'start.json'))) writeFact(dir, { dir: id, name: 'end.json', value: { at: when, outcome: 'ended' }, needs: true });
  }
}

// One builder from its fact files, or null when its start is not there or
// does not read: its start, and once they are there its end, and (only when
// `describe`) its description, from its PostToolUse (`told`), else from its
// meta file.
export function foldBuilder(facts, { describe = false } = {}) {
  const start = facts?.start;
  if (start === null || typeof start !== 'object') return null;
  if (typeof start.id !== 'string' || !BUILDER_ID.test(start.id)) return null;
  const type = oneLine(start.type, BUILDER_TYPE_MAX);
  if (type === null || !instant(start.at)) return null;
  const builder = { id: start.id, type, startedAt: start.at };
  const description = describe ? (descriptionLine(facts?.told?.description) ?? descriptionLine(facts?.meta?.description)) : null;
  if (description !== null) builder.description = description;
  const end = facts?.end;
  if (end !== null && typeof end === 'object' && instant(end.at) && OUTCOMES.has(end.outcome)) {
    builder.endedAt = end.at;
    builder.outcome = end.outcome;
  }
  return builder;
}

// Every builder kept in a session's folder; none when there is no folder.
// The meta file is read only for a builder whose PostToolUse has not said
// its description, and only when one may be sent.
export function readBuilders(dir, { subagents = null, describe = false } = {}) {
  return builderNames(dir)
    .map((name) => {
      const told = readJson(join(dir, name, 'told.json'));
      const meta = describe && descriptionLine(told?.description) === null ? metaOf(subagents, name) : null;
      return foldBuilder({ start: readJson(join(dir, name, 'start.json')), told, end: readJson(join(dir, name, 'end.json')), meta }, { describe });
    })
    .filter((one) => one !== null);
}

const time = (iso) => (typeof iso === 'string' ? Date.parse(iso) : Number.NaN);

// What a beat names (P6): the open builders first, newest started first, then
// the finished by their end, newest first; at most BUILDERS_PER_BEAT. The
// desk lets go of the oldest finished first, so a beat never names one it
// let go.
export function buildersField(list) {
  const open = list.filter((one) => !one.endedAt).sort((a, b) => time(b.startedAt) - time(a.startedAt) || (a.id < b.id ? -1 : 1));
  const ended = list.filter((one) => one.endedAt).sort((a, b) => time(b.endedAt) - time(a.endedAt) || (a.id < b.id ? -1 : 1));
  return [...open, ...ended].slice(0, BUILDERS_PER_BEAT);
}

// ALYDAS-674, S5. When a builder's own transcript last changed, as an
// instant, or null when there is no subagents folder, the file is not there
// yet, or its id names no file. Only the file's time is read, never a byte
// of it.
export function transcriptActivity(subagents, id) {
  if (typeof subagents !== 'string' || !BUILDER_ID.test(String(id))) return null;
  try {
    const at = statSync(join(subagents, `agent-${id}.jsonl`)).mtimeMs;
    return Number.isFinite(at) ? new Date(at).toISOString() : null;
  } catch {
    return null;
  }
}

// The activity fold (S5): each open builder with `activeAt`, when
// `activityOf` says one; a finished builder, or one with no activity heard,
// as it was. Pure, given `activityOf(id)`.
export function withActivity(list, activityOf) {
  return list.map((one) => {
    if (one.endedAt) return one;
    const activeAt = activityOf(one.id);
    return instant(activeAt) ? { ...one, activeAt } : one;
  });
}
