export declare const BUILDERS_PER_BEAT: number;
export declare const BUILDER_TYPE_MAX: number;
export declare const BUILDER_DESCRIPTION_MAX: number;
export declare const BUILDER_ID: RegExp;
export type PluginBuilder = {
  id: string;
  type: string;
  startedAt: string;
  description?: string;
  endedAt?: string | null;
  outcome?: 'done' | 'error' | 'stopped' | 'ended';
  activeAt?: string;
};
export type BuilderFact = { dir: string; name: string; value: Record<string, unknown>; needs?: boolean };
export declare const TOOL_USE_ID: RegExp;
export declare const BY_TOOL_USE: string;
export declare function descriptionLine(value: unknown): string | null;
export declare function subagentsOf(transcriptPath: unknown): string | null;
export declare function factsOf(event: string, input: unknown, options: { at: number; describe: boolean }): BuilderFact[];
export declare function writeFacts(dir: string, facts: readonly BuilderFact[]): void;
export declare function settleFailures(dir: string, subagents?: string | null): void;
export declare function sweepOpen(dir: string, at: number): void;
export declare function oneLine(value: unknown, max: number): string | null;
export declare function buildersDir(sessions: string, sessionId: string): string;
export declare function foldBuilder(
  facts: { start?: unknown; told?: unknown; end?: unknown; meta?: unknown } | null | undefined,
  options?: { describe?: boolean },
): PluginBuilder | null;
export declare function readBuilders(dir: string, options?: { subagents?: string | null; describe?: boolean }): PluginBuilder[];
export declare function buildersField<B extends { id: string; startedAt: string; endedAt?: string | null }>(list: readonly B[]): B[];
export declare function transcriptActivity(subagents: string | null | undefined, id: string): string | null;
export declare function withActivity<B extends { id: string; endedAt?: string | null }>(list: readonly B[], activityOf: (id: string) => string | null): (B & { activeAt?: string })[];
