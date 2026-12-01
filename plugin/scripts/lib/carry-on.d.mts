// Types for carry-on.mjs, so the TypeScript suites in tests/plugin can import it.

import type { GitFacts } from './outcome.mjs';
import type { HeartbeatBody, SessionState } from './session.mjs';

export const CARRY_ON_TRIES: number;
export const GAVE_UP: string;
export type CarryOnReason =
  | 'no-record'
  | 'stopped'
  | 'capped'
  | 'budget'
  | 'not-a-runner-start'
  | 'held'
  | 'no-new-stop'
  | 'could-not-finish'
  | 'nothing-running'
  | 'gave-up';
export const CARRY_ON_REASONS: readonly CarryOnReason[];

export type RunningTask = { id: string; type: string };
// What the hook writes beside the session's state at every Stop.
export type EndRecord = {
  session: string;
  at: number;
  start: string | null;
  running: RunningTask[];
  couldNotFinish: boolean;
  stopped: boolean;
  capped: boolean;
  held: boolean;
  tries: number;
  used: boolean;
};

export function runningOf(tasks: unknown): RunningTask[];
export function saidCouldNotFinish(text: unknown): boolean;
export function endRecord(
  input: Readonly<Record<string, unknown>> | null | undefined,
  state: Partial<SessionState> | null | undefined,
  given?: { start?: string | null; before?: unknown; now?: number },
): EndRecord;
export function carryOnReason(record: Partial<EndRecord> | null | undefined, facts: { held: boolean }): 'resume' | CarryOnReason;
export function gaveUp(record: Partial<EndRecord> | null | undefined, facts: { held: boolean }): string | null;
export function leavesOpen(record: Partial<EndRecord> | null | undefined, facts: { held: boolean }): boolean;
export const WRAP_UP_FOLLOWS: 'ALYDASH_RUN_WRAP_UP';
export function leftForWrapUp(env: Readonly<Record<string, string | undefined>> | null | undefined, facts: { held: boolean }): boolean;
export function carriedOn(record: EndRecord): EndRecord;
export function carryOnPrompt(record?: Partial<EndRecord> | null): string;
export function closingBeat(
  state: SessionState | null | undefined,
  git: GitFacts | null,
  start?: string | null,
  reply?: string | null,
  // F3: a run a person stopped has one too.
  // F4: the pull request's address, sent when the desk would take it.
  options?: { afterStop?: boolean; prUrl?: string | null },
): HeartbeatBody | null;
export const PR_URL_MAX: 2000;
export function prUrlOf(value: unknown): string | null;
