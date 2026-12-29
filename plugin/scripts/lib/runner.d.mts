// Types for runner.mjs, so the TypeScript suites in tests/plugin can import it.

import type { HandedImages } from './images.mjs';

export const RUNNER_SCOPE: string;
export const CLAIM_HOLD_S: number;
export const CLAIM_TIMEOUT_MS: number;
export const CLAIM_MIN_MS: number;
export const CLAIM_BACKOFF_MS: number;
export const RUNNER_TICK_MS: number;
export const ACK_WINDOW_MS: number;
export const ACK_RETRY_MS: number;
export const NOT_A_REPO: string;
export const NOT_CONNECTED: string;
export const RECONNECT: string;
export const RUNNER_STOPPED: string;
export const RUNNER_NOT_RUNNING: string;
export function runnerStarted(appName: string, desk: string): string;
export function runnerAlready(appName: string, desk: string): string;

export type TakenStart = { id: string; kind: 'start' | 'resume'; prompt: string; item: string; budgetUsd: number | null; model: string | null; images?: HandedImages };
// ALYDAS-1029, S2: the model a Sandboxed session runs on when none is named.
export const DEFAULT_MODEL: 'claude-opus-5-6';
export function modelOr(value: unknown): string | null;

export function holdsRunnerScope(entry: { scopes?: unknown } | null | undefined): boolean;
export function repoKey(repo: string): string;
export function startOf(json: unknown): TakenStart | null;
export function worktreePath(root: string, startId: string): string;
export function claudeArgs(prompt: string, sessionId: string, model?: string | null): string[];
// ALYDAS-711: the session's environment is a named list.
export const SESSION_ENV: readonly string[];
export const REFUSED_ENV: readonly string[];
export function refusedEnv(base: Readonly<Record<string, string | undefined>> | null | undefined): string[];
// ALYDAS-752: Claude Code's two Bash time limits, which every session is given.
export const BASH_TIME_LIMIT_MS: number;
export const SESSION_LIMITS: Readonly<{ BASH_MAX_TIMEOUT_MS: string; BASH_DEFAULT_TIMEOUT_MS: string }>;
export const WORKER_KNOBS: readonly string[];
export function workerEnv(base: Readonly<Record<string, string | undefined>>): Record<string, string>;
export function claudeEnv(
  base: Readonly<Record<string, string | undefined>>,
  given: { credentials: string; start: Pick<TakenStart, 'id' | 'item' | 'budgetUsd'>; desk: string },
): Record<string, string>;
// ALYDAS-511: the worker acknowledges, then launches.
export type AckOutcome = 'launch' | 'refused' | 'retry' | 'drop';
export function ackOutcome(status: number | null, json?: unknown): AckOutcome;
export function firstDelivery(seen: Readonly<Record<string, unknown>> | null | undefined, id: string): boolean;
export function runEnded(state: unknown): boolean;
export function claimEnds(reply: { status: number } | null | undefined): boolean;

// ALYDAS-127, S7 (Ask 79e3e335, runner-waits): waiting at a hold, then resuming.
export const PIPELINE_SCRIPT: string;
export function resumeArgs(prompt: string, sessionId: string, model?: string | null): string[];
export type HeldPhase = { root: string; slug: string; n: number; attempt: number };
export function hasLiveRun(ledgers: ReadonlyArray<{ path: string; run: unknown }>, branch: string): boolean;
export function heldPhase(ledgers: ReadonlyArray<{ path: string; run: unknown }> | null | undefined): HeldPhase | null;
export type HoldOutcome = 'closed' | 'sent-back' | 'unanswered';
export function holdOutcome(phase: unknown): HoldOutcome;
export function lastDecision(events: ReadonlyArray<unknown> | null | undefined, n: number): string | null;
export function answerPrompt(outcome: HoldOutcome, n: number, decision: string | null): string;
