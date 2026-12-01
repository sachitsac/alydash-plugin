// ALYDAS-752, S1. The start prompt (the desk's runs module, start-prompt.ts
// COULD_NOT_FINISH) asks a run that cannot finish to end its last reply with
// one line that starts with this, then why. The runner reads it to tell a
// session that said it could not finish from one that only ended early. The
// plugin ships by itself and cannot import the desk's module, so this is a
// copy: tests/plugin/runner.test.ts fails if the two ever differ.
export const COULD_NOT_FINISH = 'Could not finish: ';
