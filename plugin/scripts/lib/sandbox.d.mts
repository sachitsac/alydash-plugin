export const SELF_STOP_MS: number;
export const SELF_STOP_KNOB: string;
export const SHUTDOWN_KNOB: string;
export const DONE_TRIES: number;
export const GIT_TOKEN_TRIES: number;
export const GIT_TOKEN_RETRY_MS: number;
export const GIT_TOKEN_RETRY_KNOB: string;
export function gitTokenRetryMs(env: Env): number;
export const HELPER_SAYS: string;
export function cloneFailed(err: unknown): string;
export function sessionDied(code: number | null, tail: string | null | undefined): string;
export const SETUP_LIMIT_MS: number;
export const SETTING_UP: string;
export const SETUP_LIMIT_KNOB: string;
export const CRASH_LIMIT: number;
export function gaveUpReason(): string;
export const GIT_IDENTITY: Readonly<{ name: string; email: string }>;
export function setupLimitMs(env: Env): number;
export function setupTimedOut(ms: number): string;
export const DONE_RETRY_MS: number;
export const DONE_TIMEOUT_MS: number;
export const PICKED_UP: string;
export const PICKUP_FAILED: string;
export const REPOSITORY: string;
export const GIT_TOKEN_PATH: string;
export const PAUSING_PATH: string;
export const STEP_PATH: string;
export function stepBody(report: { start: string; step: string; at: Date; failed?: boolean; line?: string | null }): { start: string; step: string; at: string; failed?: true; line?: string };
export const STEP_TIMEOUT_MS: number;
export const STEP_TIMEOUT_KNOB: string;
export function stepTimeoutMs(env: Env): number;
export const STEP_LINE_MAX: number;
export const BEGAN_FILE: string;
export function beganOf(text: unknown): Date | null;
export function stepLine(text: unknown, secrets?: readonly (string | undefined)[]): string | null;
export const DONE_PATH: string;
export const RUN_TOKEN_SCOPES: readonly string[];
export const NOT_TOLD: string;
export const NO_ANSWER: string;
export const NOT_AN_ANSWER: string;
export const ANOTHER_START: string;
export const STEPS: readonly string[];
export const STATE_UNREADABLE: string;
export const STATE_OF_ANOTHER: string;
export const SANDBOX_SESSION_ENV: readonly string[];

type Env = Readonly<Record<string, string | undefined>>;

export type Pickup =
  | {
      ok: true;
      desk: string;
      repository: string;
      token: string;
      expiresAt: string;
      app: { id: string; name: string };
      start: { id: string; kind: 'start' | 'resume'; prompt: string; item: string; budgetUsd: number | null };
      skill: string;
    }
  | { ok: false; why: string };
export function pickupOf(env: Env): Pickup;

export type SandboxState = {
  v: 1;
  start: string;
  repository: string;
  clone: string;
  worktree: string;
  session: string;
  step: string;
  // ALYDAS-1029, S2: the model its session runs on, kept for the resume.
  model?: string;
  [key: string]: unknown;
};
// ALYDAS-1029, S2: the model, and the machine's pause and resume on the ledger.
export function machineModel(given: { start: { model?: string | null } | null | undefined; state: Readonly<Record<string, unknown>> | null | undefined }): string;
export const RUN_MODEL: 'ALYDASH_RUN_MODEL';
export function withRunModel<E extends Record<string, string | undefined>>(env: E, model: string): E & { ALYDASH_RUN_MODEL: string };
export function machineLogArgs(held: { root: string; slug: string }, kind: 'paused' | 'resumed'): string[];
export function machineLogFailed(kind: 'paused' | 'resumed', err: unknown): string;
export type LogRun = (args: string[]) => Promise<{ ok: boolean; err?: string }>;
export function pauseInOrder<P>(given: { held: { root: string; slug: string } | null; log: LogRun; push: () => Promise<P>; say?: (line: string) => void }): Promise<{ line: string | null; pushed: P }>;
export function resumeInOrder<C>(given: { state: { paused?: unknown } | null | undefined; held: { root: string; slug: string } | null; log: LogRun; carry: () => Promise<C>; say?: (line: string) => void }): Promise<{ line: string | null; carried: C }>;
// Gate 8 (desk D-1): a hold that could not be pushed at the boot after a pause for it.
export const HOLD_NOT_PUSHED_EXIT: 7;
export const HOLD_NOT_PUSHED: string;
export function notPushedAgain(given: { paused: { why?: unknown; phase?: unknown } | null | undefined; why: string | null; phase: number | null | undefined }): boolean;
export function heldRunEnd(held: { slug: string; n: number }, start: string, reply: string): { run: string; agent: string; statusLine: string; start: string; ended: true; reply: string };
export const REPLY_MAX: number;
export function holdNotPushedReply(n: number, events: ReadonlyArray<{ phase?: unknown; event?: unknown; note?: unknown } | null> | null | undefined, lost?: string | null): string;
export type StateRead = { kind: 'none' } | { kind: 'corrupt' } | { kind: 'ok'; state: SandboxState };
export function stateOf(fileText: string | null | undefined): StateRead;

export type HoldOnDesk = 'answered' | 'waiting' | 'stopped' | 'none';
export type BootAct = 'refuse' | 'first-boot' | 'fail' | 'set-up' | 'resume' | 'wait' | 'finish' | 'carry' | 'gave-up';
export function bootDecision(given: { pickup: Pickup; state: StateRead; hold: HoldOnDesk | null; gaveUp?: boolean }): { act: BootAct; says: string };

export function selfStopMs(env: Env): number;
export function afterCarry(ended: string): 'pause' | 'finish';
export function turnOverAtHold(given: {
  held: object | null | undefined;
  record: { session?: unknown; [key: string]: unknown } | null | undefined;
  state: { sessionId?: unknown; idle?: unknown; [key: string]: unknown } | null | undefined;
  session: string;
}): boolean;
export const HOLD_LOOK_MS: number;
export const HOLD_SETTLE_MS: number;
export const HOLD_END_GRACE_MS: number;
export function turnEnded(given: {
  record: { session?: unknown; [key: string]: unknown } | null | undefined;
  state: { sessionId?: unknown; idle?: unknown; [key: string]: unknown } | null | undefined;
  session: string;
}): boolean;
export const HOLD_OPEN_MS: number;
export const HOLD_OPEN_KNOB: string;
export function holdOpenMs(env: Env): number;
export type HeldAt = { slug: string; n: number; attempt: number; [key: string]: unknown };
export type HoldEnd = 'turn-over' | 'question-open';
export type HoldSeen = { turnOverSince: number | null; open: { key: string; since: number } | null; end: HoldEnd | null };
export function holdLook(
  before: Pick<HoldSeen, 'turnOverSince' | 'open'> | null | undefined,
  look: { held: HeldAt | null | undefined; ask: string | null | undefined; turnOver: boolean; now: number },
  times?: { settleMs?: number; openMs?: number },
): HoldSeen;
export function endsAtHoldSays(end: HoldEnd, given: { n: number; openMs?: number }): string;
export const WATCH_SAYS_MS: number;
export const WATCH_SAYS_KNOB: string;
export function watchSaysMs(env: Env): number;
export function watchSays(given: { held: HeldAt | null | undefined; asked: boolean; turnEnded: boolean; hookAgoS: number | null }): string;
export function sandboxEnv(
  base: Env,
  given: { credentials: string; start: { id: string; item: string; budgetUsd: number | null }; desk: string; shims: string },
): Record<string, string>;
export function foldersOf(path: string | undefined, parting?: string): string[];
export function pathWith(first: string, path: string | undefined, parting?: string): string;
export function ghShim(given: { node: string; script: string; path: string; real: string }): string;
export function cloneUrlOf(repository: string): string;
export function credentialScope(url: string): string | null;
export function credentialWanted(operation: string, input: string, scope: string): boolean;
export function credentialLines(token: unknown): string | null;
export function shutdownCommand(env: Env, platform: string): string[] | null;
export const NO_SIGN_IN: string;
export function signedIn(env: Record<string, string | undefined> | null | undefined): boolean;
export function withoutTokens(text: unknown, token?: string | null): string;
export function setupFailed(code: number | null, tail: string): string;
