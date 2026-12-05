// Types for lib/reply.mjs.

export const REPLY_MAX: number;
export const REPLY_READ_MAX: number;
export const REPLY_PATH: string;
export const REPLY_FIELDS: readonly string[];
export const MESSAGE_ID: RegExp;
export const ASKED_MAX: number;
export type ReplyBody = { run: string; message: string; text: string; from?: 'turn' };
export function isMessageId(id: unknown): id is string;
export function repliedFile(sessions: string, sessionId: string): string;
export function heldSecrets(env: Record<string, string | undefined> | null | undefined): string[];
export function replyText(text: unknown, token?: string | null, secrets?: readonly string[]): string | null;
export function replyBody(reply: { run: unknown; message: unknown; text: unknown; token?: string | null; turn?: boolean; secrets?: readonly string[] }): ReplyBody | null;
export function turnReplies(state: { run?: string; asked?: readonly string[] } | null | undefined, lastWords: string | null | undefined, the: { token?: string | null; replied?: readonly string[]; secrets?: readonly string[] }): ReplyBody[];
