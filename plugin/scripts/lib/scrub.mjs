// ALYDAS-808, Gate 6 (2026-12-03). The shapes of a secret, taken out of text
// before the plugin sends it: an agent's reply to a message (lib/reply.mjs).
// The desk's own list, pattern for pattern
// (packages/modules/runs/src/scrub-tokens.ts, which says where each shape
// comes from: gitleaks' default rules at v8.21.2 where it has one, written
// looser, and by hand where it has none); tests/plugin/reply.test.ts holds
// the two to each other, source for source. A copy and not an import: the
// plugin ships alone, with no dependencies. Change one and change the other.
//
// A net, not a proof. A secret with no shape of its own passes unless
// something beside it says what it is. What the machine holds is taken out
// by its value first (lib/wrap-up.mjs `withoutSecrets`); this is for what
// it does not know it holds. The desk scrubs again.
//
// No dependencies, Node 20+.

// A token's own characters, and its tail on the next line when a terminal
// wrapped it: a run of eight or more with a digit in it, which a word that
// merely starts the next line is not.
const BODY = String.raw`[A-Za-z0-9_-]+(?:\n(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]{8,})*`;
// Not in the middle of a word. An underscore before it is no word (`MY_ghp_…`
// is a token), which `\b` would have let through.
const START = String.raw`(?<![A-Za-z0-9])`;

// Gate 8 (2026-12-03, security S3). A value in quotes, to its closing quote
// and not into the next line: whatever it holds, a space or the other kind
// of quote, and a quote of its own kind when a backslash stands before it.
// The opening quote is kept by its group and the closing one is not read,
// so both are left around the stars. Read once: the quote that would end
// one is the quote the next would have to begin with.
const QUOTED = String.raw`(")(?:[^"\\\n]|\\.)+(?=")|(')(?:[^'\\\n]|\\.)+(?=')`;
// A value in no quotes, to the next space or quote. A mark a value used to
// end at (`&`, `;`, `)`, `<`, `>`) is part of it when more of the value
// follows, and ends it where it ends a clause (`TOKEN=x; next`, `(key=x)`)
// or begins a query's next name (`&page=2`): `Tr0ub4&dor3` left its second
// half behind.
const VALUE = String.raw`(?:[^\s"'&;)<>]|[&;)<>](?![A-Za-z0-9_.%-]{1,64}=)(?=[^\s"']))`;

// A token known by how it begins.
const PREFIXES = [
  // GitHub (gitleaks github-pat, -oauth, -app-token, -refresh-token, -fine-grained-pat).
  String.raw`gh[pousr]_`,
  String.raw`github_pat_`,
  // A Claude sign-in or key, and this desk's own token.
  String.raw`sk-ant-`,
  String.raw`aly_`,
  // Supabase: a personal access token, a secret API key.
  String.raw`sbp_(?=[A-Za-z0-9_]{16})`,
  String.raw`sb_secret_`,
  // Stripe (gitleaks stripe-access-token), and a webhook's signing secret.
  String.raw`(?:sk|rk)_(?:live|test|prod)_`,
  String.raw`whsec_`,
  // OpenAI's project, service account and admin keys.
  String.raw`sk-(?:proj|svcacct|admin)-`,
  // Slack (gitleaks slack-*-token).
  String.raw`xox[abeoprs]-(?=[A-Za-z0-9-]{10})`,
  String.raw`xapp-(?=[A-Za-z0-9-]{10})`,
  // npm (gitleaks npm-access-token). Thirty with no underscore, so the
  // `npm_config_…` and `npm_package_…` names every script prints are kept.
  String.raw`npm_(?=[A-Za-z0-9]{30})`,
  // Vercel's prefixed tokens.
  String.raw`vercel_(?=[A-Za-z0-9_-]{16})`,
  String.raw`vc[a-z]_(?=[A-Za-z0-9_-]{20})`,
];

// In order: an address first, so its password is gone before a later shape
// reads half of it; a header's value and `name=value` last, so they see what
// the token shapes left.
export const TOKEN_SHAPES = Object.freeze([
  // An address with credentials in it keeps neither: a name and password, a
  // token alone, a password with a slash or an @ in it, or URL-encoded. Up
  // to the last @ before the host.
  // Gate 8 (2026-12-03, security S2): each run is read to a bound (a name
  // of 256, credentials of 1,024). Read to the end of the text, every `://`
  // in a text with no @ cost the whole of what follows it.
  ['address', /:\/\/(?:[^\s@/:]{0,256}:[^\s]{0,1024}|[^\s@/]{0,1024})@(?=[^\s@/])/g, '://'],
  // Gate 8 (security S3). A private key's block, whatever kind it says it
  // is, to its END or, cut short, to the end of the text.
  ['private key', /-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?-----[\s\S]*?(?:-----END [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?-----|$)/g, '***'],
  // A JWT: three base64url parts, the first two starting `ey` (gitleaks jwt).
  // A Supabase service role key is one.
  // Gate 8 (security S2): one that begins a run of its characters has a
  // first part of any length, and that run is read once; one that begins
  // after an underscore or a hyphen, inside such a run, has a first part of
  // 256 at most, or each of them read the run to its end.
  ['jwt', /(?:(?<![A-Za-z0-9_-])ey[A-Za-z0-9_-]{8,}|(?<=[_-])ey[A-Za-z0-9_-]{8,256})\.ey[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}/g, '***'],
  ['prefix', new RegExp(String.raw`${START}(?:${PREFIXES.join('|')})${BODY}`, 'g'), '***'],
  // An AWS access key id (gitleaks aws-access-token).
  ['aws key id', /(?<![A-Za-z0-9])(?:A3T[A-Z0-9]|AKIA|ASIA|ABIA|ACCA)[A-Z0-9]{16}(?![A-Za-z0-9])/g, '***'],
  // What follows `Bearer` or `Basic` is not kept.
  ['bearer', /\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+/gi, '$1 ***'],
  // Nor what an Authorization header says in any other scheme (GitHub's
  // `token …`), nor the value of a header named for a key or a token
  // (gitleaks curl-auth-header).
  ['authorization', /(\bAuthorization\s*[:=]\s*(?:token\s+)?)(?!Bearer\b|Basic\b)[\w=~@.+/-]{8,}/gi, '$1***'],
  ['key header', /(\b(?:x-)?(?:[a-z]+-)?(?:api-?)?(?:key|token)\s*:\s*)[\w=~@.+/-]{8,}/gi, '$1***'],
  // Gate 8 (security S3). Nor what Vercel's deployment protection is passed
  // by, a header or a query's name.
  ['bypass header', /(\bx-vercel-protection-bypass["']?\s*[:=]\s*["']?)[^\s"'&]{6,}/gi, '$1***'],
  // Nor what a command is handed under a flag that says what it is, after
  // `=` or a space, in quotes or not: `--password x`, `--api-key=x`. A flag
  // that carries on (`--token-file`, `--password-stdin`) names no secret,
  // and another flag after it is no value.
  [
    'flag',
    /(--(?:[A-Za-z0-9]+[-_]){0,6}(?:pass(?:word|wd|phrase)?|pwd|token|secret|credentials?|(?:api|access|private)?key)(?:=|[ \t]+))(?:"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|(?!-)[^\s"']+)/gi,
    '$1***',
  ],
  // Nor the value of a name that ends in such a word, as JSON and YAML
  // write one: `"password": "..."`, `client_secret: ...`. On the name's own
  // line. A name that carries on past the word (`tokens: 1200`) is no secret.
  [
    'named value',
    new RegExp(String.raw`((?:pass(?:word|wd|phrase)|pwd|secret|token|credentials?|api[_-]?key|access[_-]?key|[_-]key)["']?[ \t]*:[ \t]*)(?:${QUOTED}|(["']?)[^\s"']{6,})`, 'gi'),
    '$1$2$3$4***',
  ],
  // Nor a value given to a name that says it is one, in a query or an
  // environment line (gitleaks generic-api-key, `=` alone).
  // Gate 8 (security S2): the rest of the name is 64 at most. A word that
  // says what it is can begin anywhere in a name, and each beginning read
  // the name to its end.
  // Gate 8 (security S3): a quoted value goes to its closing quote, and one
  // in no quotes keeps going through a mark (`QUOTED`, `VALUE`).
  [
    'assignment',
    new RegExp(String.raw`((?:pass(?:word|wd)?|pwd|token|secret|credential|api[_-]?key|access[_-]?key|[_-]key)[A-Za-z0-9_-]{0,64}\s*=\s*)(?:${QUOTED}|(["']?)${VALUE}{6,})`, 'gi'),
    '$1$2$3$4***',
  ],
]);

// An AWS secret access key has no shape but its length: forty of base64's
// characters. Taken out only beside a key id, where it is what it looks like.
export const AWS_KEY_ID = /(?<![A-Za-z0-9])(?:A3T[A-Z0-9]|AKIA|ASIA|ABIA|ACCA)[A-Z0-9]{16}(?![A-Za-z0-9])/;
export const AWS_SECRET = /(?<![A-Za-z0-9/+=])[A-Za-z0-9/+]{40}(?![A-Za-z0-9/+=])/g;

// Gate 8 (2026-12-03, security S1). A terminal's escape sequences, taken out
// whole before a shape is read. A colour code ends in a letter (`ESC[31m`),
// so a token straight after one was the middle of a word to every shape and
// passed; taking the ESC alone left `[31m` in front of it, which is the same.
// In ECMA-48's own grammar: a control sequence (`ESC[` or the one character
// U+009B, parameters, intermediates, a final), a string a terminal reads and
// does not draw (an OSC, `ESC]` or U+009D, which is a link or a title; a DCS,
// SOS, PM or APC) up to its end (BEL, `ESC\` or U+009C) or the end of its
// line, and a two or three character escape (`ESC(B`, `ESC c`). Each run in
// it is ended by the character the next sequence must begin with, so the
// pattern is linear.
export const ESCAPE_SEQUENCE =
  /(?:\u001b\[|\u009b)[0-?]*[ -/]*[@-~]|(?:\u001b[\]PX^_]|[\u0090\u0098\u009d-\u009f])[^\u0007\u001b\u009c\n]*(?:\u0007|\u001b\\|\u009c)?|\u001b[ -/]*[0-~]/g;

export function withoutEscapes(text) {
  return typeof text !== 'string' ? '' : text.replace(ESCAPE_SEQUENCE, '');
}

export function withoutTokenShapes(text) {
  if (typeof text !== 'string') return '';
  const plain = withoutEscapes(text);
  let out = AWS_KEY_ID.test(plain) ? plain.replace(AWS_SECRET, '***') : plain;
  for (const [, pattern, put] of TOKEN_SHAPES) out = out.replace(pattern, put);
  return out;
}
