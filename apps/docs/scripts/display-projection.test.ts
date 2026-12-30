import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";

import { validateCatalog, type Rule } from "../src/lib/catalog-validation.ts";
import type { CliReference } from "../src/lib/cli.ts";
import { assertCliCurrent, assertRulesCurrent, cliSha256, renderProjection, ruleSha256 } from "../src/lib/display-projection.ts";
import { parseReference } from "../src/lib/parse-reference.ts";

const raw: unknown = JSON.parse(await readFile(new URL("../../../packages/standards/src/sarj_standards/schemas/rule-catalog.v1.json", import.meta.url), "utf8"));
const catalog = validateCatalog(raw);
const [first, second, ...rest] = catalog.rules;
assert.ok(first);
assert.ok(second);
const projected = project(catalog.rules);

function project(rules: readonly Rule[]) {
  return Object.fromEntries(rules.map((rule) => [rule.key, { sourceSha256: ruleSha256(rule) }]));
}

await test("accepts the projection of the same catalog", () => {
  assert.doesNotThrow(() => { assertRulesCurrent(catalog.rules, projected); });
});

const firstWithUnreadField = { ...first, unread: true };
const edits: readonly (readonly [string, Rule])[] = [
  ["metadata", { ...first, summary: `${first.summary} Edited.` }],
  ["options", { ...first, optionsSchema: { type: "null" } }],
  ["an example", { ...first, examples: first.examples.map((example) => ({ ...example, title: "Edited" })) }],
  ["a field this app does not read", firstWithUnreadField],
];
for (const [change, edited] of edits) {
  await test(`rejects a projection after ${change} of one rule changed`, () => {
    assert.throws(() => { assertRulesCurrent([edited, second, ...rest], projected); }, new RegExp(`stale for ${first.key}\\.`, "u"));
  });
}

await test("rejects a projection after a rule was added, removed or moved", () => {
  assert.throws(() => { assertRulesCurrent([...catalog.rules, { ...first, key: "iac:added" }], projected); }, /stale for iac:added\./u);
  assert.throws(() => { assertRulesCurrent([first, ...rest], projected); }, /does not list the catalog's rules/u);
  assert.throws(() => { assertRulesCurrent([second, first, ...rest], projected); }, /does not list the catalog's rules/u);
});

await test("rejects a catalog with another schema version or an unknown section", () => {
  assert.throws(() => validateCatalog({ ...catalog, schemaVersion: 2 }), TypeError);
  assert.throws(() => validateCatalog({ ...catalog, extra: true }), TypeError);
});

await test("lets two pull requests that edit different rules merge", async () => {
  const last = rest.at(-1);
  assert.ok(last);
  const editedFirst = { ...first, summary: "Edited here." };
  const editedLast = { ...last, summary: "Edited there." };
  const versions = {
    ours: [editedFirst, second, ...rest],
    base: catalog.rules,
    theirs: [first, second, ...rest.slice(0, -1), editedLast],
  };
  const directory = await mkdtemp(join(tmpdir(), "projection-"));
  try {
    for (const [name, rules] of Object.entries(versions))
      await writeFile(join(directory, name), renderProjection(project(rules)));
    const merged = execFileSync("git", ["merge-file", "-p", "ours", "base", "theirs"], { cwd: directory, encoding: "utf8" });
    assert.equal(merged, renderProjection(project([editedFirst, second, ...rest.slice(0, -1), editedLast])));
  } finally {
    await rm(directory, { recursive: true });
  }
});

const rawCli: unknown = JSON.parse(
  await readFile(new URL("../../../packages/standards/src/sarj_standards/configs/cli-reference.v1.json", import.meta.url), "utf8"),
);
const cliReference = parseReference(rawCli);
const projectedCliSha = cliSha256(cliReference);

await test("accepts a release-stamped CLI reference whose version and summary changed", () => {
  const stamped: CliReference = {
    ...cliReference,
    version: "99.0.0",
    summary: "Adopt, check, fix, diagnose, and update sarj-ai standards (v99.0.0).",
  };
  assert.equal(cliSha256(stamped), projectedCliSha);
  assert.doesNotThrow(() => {
    assertCliCurrent(stamped, projectedCliSha);
  });
});

const firstCommand = cliReference.commands[0];
assert.ok(firstCommand);
const cliEdits: readonly (readonly [string, CliReference])[] = [
  ["program", { ...cliReference, program: "other-cli" }],
  ["epilog", { ...cliReference, epilog: "Edited epilog." }],
  ["launcher.install", { ...cliReference, launcher: { ...cliReference.launcher, install: "uv tool install other" } }],
  ["launcher.runLatest", { ...cliReference, launcher: { ...cliReference.launcher, runLatest: "uvx other" } }],
  [
    "command usage",
    {
      ...cliReference,
      commands: [{ ...firstCommand, usage: `${firstCommand.usage} --extra` }, ...cliReference.commands.slice(1)],
    },
  ],
  ["globalOptions", { ...cliReference, globalOptions: cliReference.globalOptions.slice(1) }],
];
for (const [change, edited] of cliEdits) {
  await test(`rejects a CLI projection after ${change} changed`, () => {
    assert.throws(() => {
      assertCliCurrent(edited, projectedCliSha);
    }, /stale for the CLI reference\./u);
  });
}

await test("rejects a CLI reference with another schema version or an unknown key", () => {
  assert.throws(() => parseReference({ ...cliReference, schemaVersion: 2 }), TypeError);
  assert.throws(() => parseReference({ ...cliReference, extra: true }), TypeError);
  assert.throws(() => parseReference({ ...cliReference, launcher: { ...cliReference.launcher, extra: true } }), TypeError);
});
