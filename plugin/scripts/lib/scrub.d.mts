// Types for lib/scrub.mjs.

export const TOKEN_SHAPES: readonly (readonly [name: string, pattern: RegExp, put: string])[];
export const AWS_KEY_ID: RegExp;
export const AWS_SECRET: RegExp;
export const ESCAPE_SEQUENCE: RegExp;
export function withoutEscapes(text: unknown): string;
export function withoutTokenShapes(text: unknown): string;
