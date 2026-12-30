// Types for usage.mjs, so the TypeScript suites in tests/plugin can import it.

// A session's count as its state file keeps it: every token, the dollars of
// the messages that could be priced, how many those were, the models that
// could not be (ALYDAS-697, newest last; absent in a state written before),
// and how far each transcript has been read ('' is the session's own, the
// rest its subagents').
export type Usage = {
  tokens: number;
  costUsd: number;
  priced: number;
  unpriced?: string[];
  files: Record<string, { at: number; ids: string[] }>;
};

export const PRICES: Readonly<Record<string, readonly number[]>>;
// ALYDAS-1029, S4. A model's long-prompt tier: [over, figures].
export const LONG_PRICES: Readonly<Record<string, readonly [number, readonly number[]]>>;
export const READ_MAX_BYTES: number;
export const SUBAGENTS_MAX: number;
// ALYDAS-1153. The most helper calls kept waiting for a bill line.
export const PENDING_MAX: number;
export const TOKENS_MAX: number;
export const COST_MAX: number;
export const UNPRICED_KEPT: number;
export const UNPRICED_NAME: RegExp;

// ALYDAS-861, S9. A price table: model to its five figures.
export type PriceTable = Readonly<Record<string, readonly number[]>>;
export function withDeskPrices(desk: Readonly<Record<string, readonly number[]>> | null | undefined): PriceTable;
export function baseModel(model: string | null | undefined, prices?: PriceTable): string;
export function priceMessage(model: string | null | undefined, usage: unknown, prices?: PriceTable): number | null;
export function tokensOf(usage: unknown): number;
export function restartUsage(usage: Usage | null | undefined): Usage;
export function readUsage(transcriptPath: unknown, previous?: Usage | null, prices?: PriceTable): Usage;
export function usageFigures(usage: Usage | null | undefined): { tokens: number; costUsd: number | null; unpriced?: string[] } | null;
