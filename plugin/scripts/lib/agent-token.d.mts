// Types for agent-token.mjs, so the TypeScript suites in tests/plugin can import it.

export const FROM_DESK: 'ALYDASH_AGENT_TOKEN_FROM_DESK';
export const TOKEN_FILE: string;
export const AGENT_TOKEN_PATH: string;
export const FRESH_FOR_MS: number;
export const AGENT_TOKEN_TIMEOUT_MS: number;
export const KEPT_FOR_MS: number;
export type Env = Readonly<Record<string, string | undefined>>;
export function holdsDeskToken(env?: Env): boolean;
export type AgentToken = { ok: true; token: string; expiresAt: string; fetched: boolean; note?: string } | { ok: false; why: string };
export function keptToken(env?: Env): string | null;
export function agentToken(env?: Env, given?: { now?: Date }): Promise<AgentToken>;
export function credentialAnswer(token: string): string;
export function maskLine(token: string): string;
export function withAgentToken<E extends Env>(env?: E, given?: { say?: (line: string) => void; warn?: (line: string) => void; now?: Date }): Promise<{ env: E & { GH_TOKEN?: string }; token: string | null }>;
export function plainOrigin(worktree: string): Promise<'plain' | 'unchanged' | null>;
