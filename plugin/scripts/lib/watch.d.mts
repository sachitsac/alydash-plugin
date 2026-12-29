import type { PluginBuilder } from './builders.mjs';
import type { SessionState } from './session.mjs';

export const WATCH_TICK_MS: number;
export const PULSE_MS: number;
export const STARTING_MS: number;
export const TICK_TIMEOUT_MS: number;
export function tickTimeout(env: Record<string, string | undefined> | undefined): number;

export type WatchJob = {
  dataDir: string;
  desk: string;
  repo: string;
  stateFile: string;
  // ALYDAS-1029, S8: the session's cwd, where the ledger's tick runs.
  cwd: string;
  pid: number;
  started: string;
  nonce: string;
  at: number;
  watcher: number | null;
};

export function isAlive(pid: number): boolean;
export const SETTLE_MS: number;
type Found = { name: string; ppid: number; ticks: string };
export function parseStat(text: string): Found | null;
export function startedOf(pid: number, platform?: string): string | null;
type How = { platform?: string; alive?: (pid: number) => boolean; seen?: boolean };
export function sinceStart(started: string | null | undefined): boolean;
export function identityOf(pid: number, started: string | null | undefined, how?: How): 'same' | 'other' | 'gone' | 'unsure';
export function isStillThere(pid: number, started: string | null | undefined, how?: How): boolean;
export function sessionProcess(
  from?: number,
  how?: { platform?: string; lookup?: (pid: number) => Pick<Found, 'name' | 'ppid'> | null },
): { pid: number; started: string } | null;
export function needsWatcher(current: Partial<WatchJob> | null, now: number, alive?: (pid: number) => boolean): boolean;
export function watchStep(input: {
  job: Partial<WatchJob> | null;
  nonce: string;
  state: Partial<SessionState> | null;
  now: number;
  lastPulseAt: number | null;
  alive?: (pid: number) => boolean;
  still?: (pid: number, started: string | null | undefined, how?: How) => boolean;
}): 'exit' | 'pulse' | 'wait';
export function tickDue(input: {
  runStart: string | null | undefined;
  cwd: string | null | undefined;
  running: boolean;
  ledger: boolean;
}): boolean;
export function pulseBody(state: Pick<SessionState, 'run'> & Partial<SessionState>, builders?: readonly PluginBuilder[] | null, the?: { told?: boolean }): {
  run: string;
  agent: string;
  statusLine: string;
  pulse: true;
  tool?: string;
  toolSince?: string | null;
  builders?: PluginBuilder[];
};
export function pulseEnds(reply: { status: number; json: unknown } | null | undefined): boolean;
