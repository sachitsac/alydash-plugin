// Types for wrap-up.mjs, so the TypeScript suites in tests/plugin can import it.

// What the job's last step read before it acts.
export type WrapUpFacts = {
  // The branch to push to (`branchFor`).
  branch: string;
  // How many commits HEAD has that no branch of origin holds.
  ahead: number;
  // Whether that branch is on origin already.
  onOrigin: boolean;
  // Whether a pull request exists for the branch: null when GitHub could not be asked.
  pullRequest: boolean | null;
  // Whether a phase of the run's ledger waits on a hold.
  held: boolean;
  // Whether a person stopped the run on the desk.
  stopped: boolean;
  // The line carry gave up with, or null.
  gaveUpReply: string | null;
  // ALYDAS-786, S4. The session's last reply off its transcript, cut, or null.
  lastReply?: string | null;
  // Each other branch of the run (F1): commits origin lacks pushed from `from` under `branch`.
  also?: ReadonlyArray<WrapUpBranch>;
  // Said on the second asking, once a push was tried and refused: true for HEAD's branch, or the refused branches.
  pushFailed?: boolean | ReadonlyArray<string>;
  // Third pass (G3): how many commits HEAD holds that origin lacks and that are dated before the run started (not pushed).
  headOld?: number;
};
export type WrapUpBranch = { branch: string; from: string; ahead: number; onOrigin: boolean };
export type WrapUpPlan = {
  branch: string;
  push: boolean;
  // Each push to make, HEAD's branch first: from a local ref to a branch of origin.
  pushes: Array<{ from: string; branch: string }>;
  // Whether a run still open on the desk is closed here.
  close: boolean;
  reply: string | null;
  code: 0 | 1;
  line: string;
};
export function wrapUpPlan(facts: WrapUpFacts): WrapUpPlan;
export function branchFor(given: { current?: string | null; defaults?: ReadonlyArray<string | null | undefined>; item?: string | null; start?: string | null }): string;
export function gitAuthEnv(originUrl: string | null | undefined, token: string | null | undefined, env?: Readonly<Record<string, string | undefined>>): Record<string, string>;
export function withoutSecrets(text: unknown, token: string | null | undefined): string;
