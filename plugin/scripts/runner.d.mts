// The two steps a suite calls in its own process.
type Env = Record<string, string | undefined>;
export function carry(options: { worktree: string; session: string; env?: Env; watchBusy?: { forMs: number; everyMs: number } }): Promise<{ code: number; lines: string[]; ended: string }>;
export function wrapUp(options: { worktree: string; session?: string; env?: Env }): Promise<{ code: number; lines: string[] }>;
