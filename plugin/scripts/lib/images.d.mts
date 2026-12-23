export type HandedImage = { id: string; name: string; type: string; bytes: number; sha256: string };
export type HandedImages = { key: string; files: HandedImage[] };

export const IMAGE_PATH: string;
export const IMAGE_TIMEOUT_MS: number;
export const IMAGE_WAITS_MS: readonly number[];
export const IMAGES_KEPT_MS: number;

export function imagesOf(raw: unknown): HandedImages | null;
export function fetchImages(given: {
  desk: string;
  token: string;
  start: string;
  images: HandedImages;
  dataDir: string;
  waits?: readonly number[];
  timeoutMs?: number;
}): Promise<{ ok: true; paths: string[] } | { ok: false; why: string }>;
export function withImages(prompt: string, paths: readonly string[]): string;
export function clearOldImages(dataDir: string, seen: Record<string, unknown> | null, now?: number): void;
