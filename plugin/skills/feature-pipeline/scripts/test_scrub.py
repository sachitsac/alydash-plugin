#!/usr/bin/env python3
"""The scrub a reply gets before it leaves, held to the plugin's own.

`pipeline.py reply` sends an agent's words to the desk. What is taken out of
them first is the list the plugin's lib/scrub.mjs holds, shape for shape and
in its order (the desk's list, packages/modules/runs/src/scrub-tokens.ts in
the Alydash repository). The rows below are that repository's shared table
(packages/modules/runs/src/testing/scrub-shapes.ts), copied as literals: what
is sent, and what is kept of it. A shape added there is added here and in
pipeline.py, or a reply by this command lets through what a reply by the
plugin's does not.

Shapes only: none of these is a credential of anything. `F` is a filler no
shape matches by itself, so a row passes only when its own shape does.

  python3 -m unittest test_scrub -v

Python 3.9+, stdlib only.
"""
import os
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import pipeline  # noqa: E402

F = "NOTREAL" + "x1Y2" * 8

# The plugin's shapes, by name, in its order.
SHAPE_NAMES = ["address", "private key", "jwt", "prefix", "aws key id", "bearer", "authorization", "key header", "bypass header", "flag", "named value", "assignment"]

# name, sent, kept.
SHAPE_ROWS = [
    ("GitHub personal token", "pushed with ghp_" + F + ".", "pushed with ***."),
    ("GitHub OAuth token", "gho_" + F, "***"),
    ("GitHub user token", "ghu_" + F, "***"),
    ("GitHub app token", "ghs_" + F, "***"),
    ("GitHub refresh token", "ghr_" + F, "***"),
    ("GitHub fine-grained token", "github_pat_" + F, "***"),
    ("a GitHub token after an underscore", "MY_ghp_" + F + " set", "MY_*** set"),
    ("Claude sign-in", "sk-ant-oat01-" + F, "***"),
    ("desk token", "aly_" + F, "***"),
    ("Supabase access token", "sbp_" + F, "***"),
    ("Supabase secret key", "sb_secret_" + F, "***"),
    ("Supabase service key, a JWT", "key eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9" + ".eyJyb2xlIjoic2VydmljZV9yb2xlIn0." + F + " end", "key *** end"),
    ("Stripe live key", "sk_live_" + F, "***"),
    ("Stripe test key", "sk_test_" + F, "***"),
    ("Stripe restricted key", "rk_live_" + F, "***"),
    ("Stripe webhook secret", "whsec_" + F, "***"),
    ("Vercel token", "vercel_" + F, "***"),
    ("Vercel prefixed token", "vcp_" + F, "***"),
    ("OpenAI project key", "sk-proj-" + F, "***"),
    ("Slack bot token", "xo" + "xb-1234567890-1234567890-" + F, "***"),
    ("Slack user token", "xo" + "xp-1234567890-" + F, "***"),
    ("Slack app token", "xapp-1-A0123456789-" + F, "***"),
    ("npm token", "npm_" + "a1B2c3D4e5" * 4, "***"),
    ("AWS access key id", "key AKIA" + "ABCD2345ABCD2345 used", "key *** used"),
    ("AWS temporary key id", "ASIA" + "ABCD2345ABCD2345", "***"),
    ("AWS secret beside a key id", "AKIA" + "ABCD2345ABCD2345 " + "aB3/dE6+hI" * 4, "*** ***"),
    ("Bearer header", "Authorization: Bearer abc.def-123", "Authorization: Bearer ***"),
    ("Basic header, any case", "authorization: basic dXNlcjpwYXNz", "authorization: basic ***"),
    ("Authorization: token", "Authorization: token " + F, "Authorization: token ***"),
    ("Authorization with no scheme", "Authorization: " + F, "Authorization: ***"),
    ("x-api-key header", "x-api-key: " + F, "x-api-key: ***"),
    ("api-key header", "Api-Key: " + F, "Api-Key: ***"),
    ("x-auth-token header", "X-Auth-Token: " + F, "X-Auth-Token: ***"),
    ("password= in a query", "https://db.example.test/?password=" + F + "&x=1", "https://db.example.test/?password=***&x=1"),
    ("token= in a query", "?token=" + F, "?token=***"),
    ("secret= in a query", "?client_secret=" + F, "?client_secret=***"),
    ("an environment line", "AWS_SECRET_ACCESS_KEY=" + F, "AWS_SECRET_ACCESS_KEY=***"),
    ("a quoted value", "API_KEY=\"" + F + "\"", "API_KEY=\"***\""),
    ("address, name and password", "git clone https://x-access-token:" + F + "@github.com/a/b.git", "git clone https://github.com/a/b.git"),
    ("address, a token and no colon", "https://" + F + "@github.com/a/b.git", "https://github.com/a/b.git"),
    ("address, a slash in the password", "postgres://postgres:pa/ss" + F + "@db.example.test:5432/postgres", "postgres://db.example.test:5432/postgres"),
    ("address, an @ in the password", "postgres://postgres:p@ss" + F + "@db.example.test:5432/postgres", "postgres://db.example.test:5432/postgres"),
    ("address, URL-encoded password", "postgres://postgres:p%40ss%2F" + F + "@db.example.test/postgres", "postgres://db.example.test/postgres"),
    ("a value given to a name ending in KEY", "SUPABASE_SERVICE_ROLE_KEY=not-a-real-key-0123456789 was refused", "SUPABASE_SERVICE_ROLE_KEY=*** was refused"),
    ("a token split by a line break", "ghp_" + F + "\n" + F + "9 and then", "*** and then"),
    ("a token after a colour code", "\u001b[31mghp_" + F + "\u001b[0m", "***"),
    ("a Stripe key after a bold colour code", "\u001b[1;31msk_live_" + F + "\u001b[0m ok", "*** ok"),
    ("a JWT after a colour code", "\u001b[32meyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9" + ".eyJyb2xlIjoic2VydmljZV9yb2xlIn0." + F + "\u001b[0m", "***"),
    ("an AWS key id after a colour code", "\u001b[33mAKIA" + "ABCD2345ABCD2345\u001b[39m used", "*** used"),
    ("a token after a terminal link", "\u001b]8;;https://example.test/a\u0007ghp_" + F + "\u001b]8;;\u001b\\ end", "*** end"),
    ("a token after a one-character colour code", "\u009b31mghp_" + F, "***"),
    ("a token after a character set code", "\u001b(Bghp_" + F, "***"),
    ("a token a colour code splits", "ghp_NOTREAL\u001b[0mx1Y2x1Y2x1Y2x1Y2x1Y2x1Y2x1Y2x1Y2 end", "*** end"),
    ("a private key block", "it printed\n-----BEGIN RSA PRIVATE KEY-----\n" + F + "\n" + F + "\n-----END RSA PRIVATE KEY-----\nand stopped", "it printed\n***\nand stopped"),
    ("a private key block of no kind, on one line", "-----BEGIN PRIVATE KEY-----" + F + "-----END PRIVATE KEY----- end", "*** end"),
    ("a private key block cut short", "-----BEGIN OPENSSH PRIVATE KEY-----\n" + F + "\n" + F, "***"),
    ("a JSON password", "{\"user\":\"sam\",\"password\": \"" + F + "\"}", "{\"user\":\"sam\",\"password\": \"***\"}"),
    ("a JSON client secret, no space", "{\"client_secret\":\"" + F + "\",\"n\":1}", "{\"client_secret\":\"***\",\"n\":1}"),
    ("a JSON refresh token", "\"refresh_token\":\"" + F + "\"", "\"refresh_token\":\"***\""),
    ("a JSON value with a space and an escaped quote in it", "\"password\": \"two words \\\"" + F + "\\\" more\", \"next\": 1", "\"password\": \"***\", \"next\": 1"),
    ("a YAML password", "password: " + F, "password: ***"),
    ("a YAML secret in single quotes", "client_secret: 'two words " + F + "'", "client_secret: '***'"),
    ("a YAML value with a mark in it", "db_password: Tr0ub4&dor3" + F, "db_password: ***"),
    ("--password and a space", "mysql --user root --password " + F + " -h db", "mysql --user root --password *** -h db"),
    ("--token and a short value", "gh auth login --token x1 --verbose", "gh auth login --token *** --verbose"),
    ("--secret and =", "--secret=aB3", "--secret=***"),
    ("--api-key and a quoted value", "--api-key \"two words " + F + "\" next", "--api-key *** next"),
    ("--client-secret", "--client-secret " + F, "--client-secret ***"),
    ("a value with an ampersand in it", "DB_PASSWORD=Tr0ub4&dor3" + F, "DB_PASSWORD=***"),
    ("a value with other marks in it", "PGPASSWORD=a;b)c<d>" + F + " psql", "PGPASSWORD=*** psql"),
    ("a quoted value with a space", "export DB_PASSWORD=\"two words " + F + "\"", "export DB_PASSWORD=\"***\""),
    ("a single-quoted value with a space", "SECRET_KEY='a b " + F + "' next", "SECRET_KEY='***' next"),
    ("two secrets in one query", "?token=" + F + "&client_secret=" + F + "&page=2", "?token=***&client_secret=***&page=2"),
    ("Vercel protection bypass header", "x-vercel-protection-bypass: " + F, "x-vercel-protection-bypass: ***"),
    ("Vercel protection bypass in a query", "https://app.example.test/?x-vercel-protection-bypass=" + F + "&x=1", "https://app.example.test/?x-vercel-protection-bypass=***&x=1"),
    ("Supabase access token with an underscore", "sbp_v0_" + F, "***"),
]

# What is not a secret, and is kept as it was sent.
KEPT_ROWS = [
    "nothing secret here: ghost, skill, alyssa, really_good",
    "npm_config_registry and npm_package_version are names",
    "see https://example.test/docs and http://127.0.0.1:5433/postgres",
    "mail someone@example.test about it",
    "the token expired and the password was wrong",
    "a hash 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b stays with no key id beside it",
    "ghp_ alone is a word, and so is eyebrow.eyelid.eyeshot",
    "Done.\nThe count stays.\nNext: the browser suite.",
    "Tests passed: 455 of 460, tokens: 120000 in and 8000 out, max_tokens: 4096",
    "pnpm test --passWithNoTests, --token-file ./t.txt and --password-stdin are flags, and --secret --verbose has no value",
    "a----b, ----- five hyphens ----- and -----BEGIN CERTIFICATE----- is public",
    "the secret is out: see the docs, and monkey: banana is no key",
    "exit [31m] and a[0] = b",
]

# Text written to cost a scrub the square of its length, as long as the
# longest body a reply may be. No shape may read it in more than the ceiling.
HOSTILE_LENGTH = 32768
HOSTILE_CEILING_S = 0.5


def filled(seed):
    return (seed * (HOSTILE_LENGTH // len(seed) + 1))[:HOSTILE_LENGTH]


HOSTILE_ROWS = [
    ("an address that never reaches its @", filled("://:")),
    ("an address with nothing after it", filled("://")),
    ("a JWT that never reaches its dot", filled("ey_")),
    ("a JWT that never reaches its second dot", ("ey_" * 85 + ".ey").ljust(HOSTILE_LENGTH, "A")),
    ("a name that never reaches its =", filled("pwd0")),
    ("a name inside a name", filled("token")),
    ("a private key block begun and never ended", filled("-----BEGIN PRIVATE KEY----")),
    ("a flag that never reaches its word", ("--" + filled("a"))[:HOSTILE_LENGTH]),
    ("flags of nothing but parts", filled("--a-a_a-")),
    ("a quoted value that never closes", filled('token="\\" ')),
    ("a quoted value named over and over", filled("\"password\": '")),
    ("a value of nothing but marks", ("token=" + filled("&a;"))[:HOSTILE_LENGTH]),
    ("a value of marks and names", ("token=" + filled("&" + "a" * 63))[:HOSTILE_LENGTH]),
    ("an escape sequence begun over and over", filled("\u001b]")),
]



class TheShapes(unittest.TestCase):
    def test_the_list_is_the_plugins_by_name_and_in_its_order(self):
        self.assertEqual([name for name, _pattern, _put in pipeline.TOKEN_SHAPES], SHAPE_NAMES)

    def test_every_row_of_the_shared_table_is_taken_out(self):
        self.assertGreaterEqual(len(SHAPE_ROWS), 76)
        for name, sent, kept in SHAPE_ROWS:
            with self.subTest(name):
                self.assertEqual(pipeline.without_token_shapes(sent), kept)
                # And what was kept has nothing more to take out: the desk scrubs it again.
                self.assertEqual(pipeline.without_token_shapes(kept), kept)

    def test_what_is_no_secret_is_kept_as_it_was_sent(self):
        for text in KEPT_ROWS:
            with self.subTest(text):
                self.assertEqual(pipeline.without_token_shapes(text), text)

    def test_every_shape_on_the_list_has_a_row(self):
        for name, pattern, put in pipeline.TOKEN_SHAPES:
            with self.subTest(name):
                self.assertTrue(any(pattern.sub(put, sent) != sent for _n, sent, _k in SHAPE_ROWS))

    def test_no_shape_costs_the_square_of_its_text(self):
        patterns = list(pipeline.TOKEN_SHAPES) + [("escape sequence", pipeline.ESCAPE_SEQUENCE, ""),
                                                  ("aws secret", pipeline.AWS_SECRET, "***")]
        for row, text in HOSTILE_ROWS:
            self.assertEqual(len(text), HOSTILE_LENGTH, row)
            for name, pattern, put in patterns:
                with self.subTest(shape=name, row=row):
                    began = time.perf_counter()
                    pattern.sub(put, text)
                    self.assertLess(time.perf_counter() - began, HOSTILE_CEILING_S)


class TheReplyText(unittest.TestCase):
    """`reply_text`: what `reply` sends of the words it was given."""

    def test_every_row_is_taken_out_of_a_reply_and_what_is_no_secret_is_kept(self):
        for name, sent, kept in SHAPE_ROWS:
            with self.subTest(name):
                # A reply is one line on its way out: a line break is a space.
                self.assertEqual(pipeline.reply_text(sent, "a-token-not-in-the-text"), " ".join(kept.split("\n")))
                # Across the 2,000th character: nothing of it is left.
                across = pipeline.reply_text("a" * (pipeline.REPLY_MAX - 20) + " " + sent, "a-token-not-in-the-text")
                self.assertNotIn(F[:12], across)
                self.assertLessEqual(len(across), pipeline.REPLY_MAX)
        for text in KEPT_ROWS:
            with self.subTest(text):
                self.assertEqual(pipeline.reply_text(text, "a-token-not-in-the-text"), " ".join(text.split("\n")))

    def test_the_runs_own_token_and_what_the_machine_holds_go_by_value(self):
        token, sign_in, other = "plainRunToken0123456789", "plain-sign-in-value-with-no-shape-0123", "another plain held value 4567"
        env = {"CLAUDE_CODE_OAUTH_TOKEN": sign_in, "ALYDASH_RUNNER_ENV": "MY_SERVICE_PASSWORD, NODE_ENV,SHORT_KEY",
               "MY_SERVICE_PASSWORD": other, "NODE_ENV": "production", "SHORT_KEY": "abc",
               "UNLISTED_SECRET": "not handed to the session"}
        self.assertEqual(pipeline.held_secrets(env), [sign_in, other])
        self.assertEqual(pipeline.held_secrets({}), [])
        said = pipeline.reply_text(f"Run {token}, signed in with {sign_in} and {other}, in production.", token,
                                   pipeline.held_secrets(env))
        self.assertEqual(said, "Run ***, signed in with *** and ***, in production.")
        # A held value a colour code splits is still its value, and so is the token's header for git.
        import base64
        header = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        self.assertEqual(pipeline.reply_text(f"it is {sign_in[:5]}\u001b[0m{sign_in[5:]} and {header}.", token, [sign_in]),
                         "it is *** and ***.")

    def test_a_reply_is_read_for_shapes_in_its_first_8000_characters(self):
        self.assertEqual(pipeline.REPLY_READ_MAX, 8000)
        read = []
        real = pipeline.without_token_shapes
        pipeline.without_token_shapes = lambda text: (read.append(len(text)), real(text))[1]
        try:
            once = 0
            for name, text in HOSTILE_ROWS:
                with self.subTest(name):
                    # What is read is what is left once a terminal's sequences are out of it.
                    plain = pipeline.without_escapes(text)
                    if len(plain) <= pipeline.REPLY_READ_MAX:
                        continue
                    short = len(real(plain[:pipeline.REPLY_READ_MAX])) < 2 * pipeline.REPLY_MAX
                    del read[:]
                    pipeline.reply_text(text, "a-token-not-in-the-text")
                    self.assertEqual(read, [pipeline.REPLY_READ_MAX, len(plain)] if short else [pipeline.REPLY_READ_MAX])
                    once += 0 if short else 1
            self.assertGreaterEqual(once, 6)
            # A token across the 8,000th character, known by its length: when the
            # first 8,000 came to so little that their edge would be sent, the
            # whole is read, so no half of it is left.
            npm = "npm_" + "a1B2c3D4e5" * 4
            tokens = ("ghp_" + F + " ") * ((pipeline.REPLY_READ_MAX - 10) // (len(F) + 5))
            across = tokens + "." * (pipeline.REPLY_READ_MAX - 10 - len(tokens)) + npm + " and the end"
            del read[:]
            kept = pipeline.reply_text(across, "a-token-not-in-the-text")
            self.assertNotIn("npm_", kept)
            self.assertTrue(kept.endswith("*** and the end"), kept[-40:])
            self.assertEqual(read, [pipeline.REPLY_READ_MAX, len(across)])
        finally:
            pipeline.without_token_shapes = real

    def test_a_terminals_marks_are_made_safe_and_the_cut_is_2000(self):
        token = "a-token-not-in-the-text"
        self.assertEqual(pipeline.reply_text("  one\r\ntwo\tthree\u0007\u0085\u202e  ", token), "one two three")
        self.assertEqual(len(pipeline.reply_text("\u00e9" * 5000, token)), pipeline.REPLY_MAX)
        self.assertEqual(pipeline.reply_text("   ", token), "")


if __name__ == "__main__":
    unittest.main()
