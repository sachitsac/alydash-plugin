// Types for session.mjs, so the TypeScript suites in tests/plugin can import it.

import type { GitFacts } from './outcome.mjs';
import type { Usage } from './usage.mjs';

export type HookEvent =
  | 'SessionStart'
  | 'UserPromptSubmit'
  | 'PreToolUse'
  | 'PostToolUse'
  | 'Stop'
  | 'SessionEnd'
  | 'SubagentStart'
  | 'SubagentStop'
  | 'PostToolUseFailure';

// What Claude Code hands a hook on stdin, plus the branch hook.mjs reads.
export type HookInput = {
  session_id: string;
  hook_event_name?: string;
  source?: string;
  cwd?: string;
  branch?: string | null;
  // PostToolUse: the tool, and what it answered.
  tool_name?: string;
  tool_response?: unknown;
  // UserPromptSubmit: what the person typed, whole. Read by `promptLine` and
  // by nothing else.
  prompt?: string;
  // ALYDAS-265. Added by hook.mjs: the session's count as just read, and
  // whether this laptop had been told what is sent before this hook.
  usage?: Usage | null;
  told?: boolean;
  // ALYDAS-451, F11. Added by hook.mjs: false for an entry whose desk has no
  // Work, which names no work item.
  work?: boolean;
  // ALYDAS-515, S1. Added by hook.mjs on Stop and SessionEnd: the text of the
  // last reply (only where it may be sent; cut by `replyLine`), and the git
  // facts.
  lastReply?: string | null;
  git?: GitFacts | null;
  // ALYDAS-524. Added by hook.mjs on SessionStart: `git rev-parse HEAD`.
  head?: string | null;
  // Gate 8 (G8W2). Added on SessionStart: origin's default tip as the laptop
  // knows it (`git rev-parse refs/remotes/origin/HEAD`).
  originHead?: string | null;
  // Gate 8 (code F3). Added by hook.mjs: the desk and repository it beats to.
  desk?: string;
  repo?: string;
};

export type HeartbeatBody = {
  run: string;
  agent: string;
  statusLine: string;
  branch: string | null;
  workItem?: string;
  ended?: true;
  // ALYDAS-262.
  answers?: true;
  heard?: string[];
  // ALYDAS-263. Whether the session waits at its prompt; on every beat but
  // the ended one.
  idle?: boolean;
  // ALYDAS-265. The first line of the last prompt and the last tool's name,
  // blank to clear either; and the session's tokens and estimated cost.
  prompt?: string;
  tool?: string;
  // ALYDAS-807. When the tool going on began, null for none; once the laptop
  // is told version 5.
  toolSince?: string | null;
  // ALYDAS-696, S1. Every kept prompt line with when it was typed, and why
  // none is sent; on every beat but the ended one. ALYDAS-695: the models
  // the session could not price, once the laptop is told version 4.
  prompts?: { at: string; line: string }[];
  promptsOff?: 'off' | 'notTold';
  unpriced?: string[];
  tokens?: number;
  costUsd?: number;
  costExact?: false;
  // ALYDAS-127, S5. The desk's start, from ALYDASH_RUN_START.
  start?: string;
  // ALYDAS-780, Gate 8 (fix 10). The start's budget, stated by a Sandboxed
  // machine's session and by no other (`statedBudgetOf`).
  budgetUsd?: number;
  // ALYDAS-515, S1. On the Stop and the ended beat only.
  reply?: string;
  commit?: string;
  ahead?: number | null;
  pushed?: boolean | null;
  // ALYDAS-524. On the Stop and the ended beat only, with the git facts.
  onDefault?: boolean | null;
  // F4 of the ALYDAS-752 fix pass: on the runner's closing beat only, the pull request it found.
  prUrl?: string;
};

export type SessionState = {
  sessionId: string;
  run: string;
  startedAt: number;
  lastBeatAt: number | null;
  // ALYDAS-674, Gate 8 (W1). When a turn back to working last beat at once.
  wokeAt?: number;
  idle: boolean;
  stopped: boolean;
  capped: boolean;
  itemRefused: boolean;
  // ALYDAS-808. A message with the id the desk gave it; a line with none is its text.
  pending: Array<string | { id: string; text: string }>;
  // The messages shown to the session and not yet answered, by id.
  asked?: string[];
  // ALYDAS-262. Answers not yet shown, worded; and the Asks this session
  // raised that no beat has named to the desk yet. Absent in a state file
  // written before.
  answers?: string[];
  heard?: string[];
  last: HeartbeatBody | null;
  // ALYDAS-266. What the last beat named and on whose word; the branch's
  // keys the desk refused; whether a beat that named an item ever landed; and
  // whether the session was told it is linked to nothing. Absent in a state
  // file written before.
  link?: { by: 'variable' | 'branch' | 'none'; key: string | null; spare: boolean };
  guessRefused?: string[];
  linked?: boolean;
  unlinkedSaid?: boolean;
  // Gate 8, COR-7: the 401 notice was already given this session.
  disconnectedSaid?: boolean;
  // ALYDAS-342. The desk said the 401 was the switch, and the session was
  // told so.
  switchedOffSaid?: boolean;
  // ALYDAS-265. The prompt line as it will be sent (null: none yet, or the
  // laptop not told; ALYDAS-526 c3: blank with prompts off), the
  // last tool's name, the session's count, and whether the desk's last answer
  // was the budget stop. Absent in a state file written before.
  prompt?: string | null;
  // ALYDAS-696, S1. The newest PROMPTS_SENT prompt lines typed, with when,
  // kept only while prompt lines may be sent. Absent in a state file
  // written before.
  prompts?: { at: string; line: string }[];
  tool?: string;
  // ALYDAS-807. When the tool going on began (ms), null when none is.
  toolSince?: number | null;
  usage?: Usage | null;
  held?: boolean;
  // ALYDAS-515, S1. The opening of the last reply as it will be sent (null:
  // none, or none may be), and what the last Stop said the session came to.
  reply?: string | null;
  outcomeSent?: string;
  // ALYDAS-449. The desk last refused a beat because runs is switched off
  // for the app, and the session was told so.
  runsOff?: boolean;
  // ALYDAS-524. The commit HEAD was at when the run's session started, or
  // null when it was not read. Absent in a state file written before.
  startHead?: string | null;
  // Gate 8 (G8W2). Origin's default tip as the laptop knew it then, or null.
  // Absent in a state file written before.
  startOrigin?: string | null;
  // Gate 8 (code F3). The desk and repository the hook beats this run to,
  // recorded at SessionStart. Absent in a state file written before.
  desk?: string;
  repo?: string;
  // ALYDAS-523. Whether the SessionEnd hook ran. Absent before.
  ended?: boolean;
};

// The desk's answer as desk.mjs reads it. `droppedItem` is set by hook.mjs on
// the answer to a retry without the work item: the item it dropped.
export type Reply = { status: number; json: unknown; droppedItem?: string };

export type HookOutput = {
  continue?: false;
  stopReason?: string;
  decision?: 'block';
  reason?: string;
  systemMessage?: string;
  hookSpecificOutput?: { hookEventName: string; additionalContext: string };
};

export const AGENT: string;
export const THROTTLE_MS: number;
export const STATUS_LINE_MAX: number;
export const BRANCH_MAX: number;
export const STOP_REASON: string;
export const CAP_NOTICE: string;
export const MESSAGE_PREFIX: string;
export function replyHow(command: string): string;
export const ANSWER_PREFIX: string;
export const HEARD_MAX: number;
export const HEARD_ID: RegExp;
export const SESSION_KEY: RegExp;
export const DISCONNECTED_NOTICE: string;
export const SWITCHED_OFF_REASON: string;
export const REFUSED_PREFIX: string;
export const REFUSED_SENTENCE_MAX: number;
export const RUNS_OFF_REASON: string;
export function runsOffNotice(app: string): string;
export function runsOnNotice(app: string): string;
// Gate 8 (W4): agent access switched off for the app, heard by the probe.
export function accessOffNotice(app: string): string;
export function isRunsOffRefusal(reply: Reply | null | undefined): boolean;
export const BRANCH_KEYS_MAX: number;
export const UNLINKED_NOTICE: string;
export const PROMPT_LINE_MAX: number;
export const TOOL_MAX: number;
export const REPLY_LINE_MAX: number;
export const WHAT_IS_SENT: string;
export const SENDS_NOTICE: string;
export const SENDS_VERSION: number;
export function toldNow(told: unknown): boolean;
export const PROMPTS_SENT: number;
export const HOOK_EVENTS: readonly HookEvent[];

export function cleanMessage(text: string): string | null;
export function switchedOffSentence(reply: Reply | null | undefined): string | null;
export function sendsPrompt(env: Readonly<Record<string, string | undefined>> | undefined): boolean;
export function promptLine(prompt: unknown): string;
export function isSystemWake(prompt: unknown): boolean;
export function replyLine(text: unknown): string | null;
export function toolName(input: { tool_name?: unknown } | null | undefined): string | null;
export function toolSinceOf(state: { toolSince?: number | null } | null | undefined): string | null;
export function budgetStopReason(directive: unknown): string;
export function heardAsk(input: HookInput): string | null;
export function answerLine(answer: unknown): string | null;
export function branchItems(branch: string | null | undefined): string[];
export function itemRefusedNotice(item: string): string;
export function runName(sessionId: string, startMs: number): string;
export function statusLine(branch: string | null, idle: boolean): string;
export const STATES_BUDGET: 'ALYDASH_RUN_STATES_BUDGET';
export function statedBudgetOf(env: Readonly<Record<string, string | undefined>> | null | undefined): number | null;
export function runStartOf(env: Readonly<Record<string, string | undefined>> | null | undefined): string | null;
export function decide(
  event: HookEvent,
  input: HookInput,
  state: SessionState | null,
  now: number,
  env?: Readonly<Record<string, string | undefined>>,
): { beat: HeartbeatBody | null; state: SessionState | null };
export function endedBeat(state: SessionState): HeartbeatBody;
export function diedBeat(state: SessionState | null | undefined, git: GitFacts | null, start?: string | null): HeartbeatBody | null;
export function itemRetry(beat: HeartbeatBody | null, reply: Reply | null): HeartbeatBody | null;
export function isRunCapRefusal(reply: Reply | null): boolean;
export function applyReply(
  event: HookEvent,
  reply: Reply | null,
  state: SessionState | null,
  context?: { appName?: string; replyCommand?: ((id: string) => string) | null },
): { output: HookOutput | null; state: SessionState | null; followUp: 'ended-beat' | null };
