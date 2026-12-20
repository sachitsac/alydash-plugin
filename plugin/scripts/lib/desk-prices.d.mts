// Types for desk-prices.mjs, so the TypeScript suites in tests/plugin can import it.

export type DeskPriceRow = { model: string; figures: number[] };

export const DESK_PRICES_MAX: number;
export const MODEL_PRICE_MAX: number;
export function deskKey(url: unknown): string | null;
export function deskHash(url: unknown): string | null;
export function pricesFolderOf(env: Record<string, string | undefined> | null | undefined): string | null;
export function pricesFileOf(folder: string | null | undefined, desk: unknown): string | null;
export function keepDeskPrices(folder: string | null | undefined, desk: unknown, rows: unknown, now?: Date): boolean;
export function readDeskPrices(folder: string | null | undefined, desk: unknown): Record<string, number[]>;
