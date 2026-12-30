// vitest: shared-module-graph
import { describe, expect, it } from "vitest";

import { RULES } from "../src/catalog.js";
import { RULE_DOCUMENTATION } from "../src/docs/index.js";
import {
  publicDocumentation,
  ruleSpec,
  type RuleDocumentation,
  type RuleExample,
} from "../src/documentation.js";
import PLUGIN from "../src/index.js";

const SUMMARY = "Report the representative construct.";

function documentedRule(documentation: RuleDocumentation) {
  const meta = { docs: { description: SUMMARY }, schema: [], messages: { message: "Representative diagnostic." } };
  return { meta, documentation: ruleSpec("representative-rule", meta, documentation) };
}

function documentation(examples: RuleDocumentation["examples"]): RuleDocumentation {
  return {
    summary: SUMMARY,
    rationale: "The construct creates a deterministic maintenance problem.",
    remediation: "Use the smaller supported construct.",
    category: "maintainability",
    examples,
  };
}

describe("source-owned TypeScript rule metadata", () => {
  it("builds a deeply frozen native spec", () => {
    const rule = documentedRule(documentation([]));

    expect(rule.documentation).toMatchObject({
      engine: "oxlint",
      key: "oxlint:representative-rule",
      ruleId: "representative-rule",
      messageIds: ["message"],
      optionsSchema: null,
    });
    expect(Object.isFrozen(rule.documentation)).toBe(true);
    expect(Object.isFrozen(rule.documentation?.examples)).toBe(true);
  });

  it("keeps documentation out of the plugin's own rule objects", () => {
    expect(Object.values(PLUGIN.rules).filter((rule) => "documentation" in rule)).toEqual([]);
  });

  it("rejects documentation whose summary differs from the rule description", () => {
    expect(() => ruleSpec("representative-rule", { docs: { description: "Another claim." } }, documentation([])))
      .toThrow("meta.docs.description must equal the authored documentation summary");
  });

  it("keeps examples private unless publication is explicit", () => {
    const rule = documentedRule(documentation([
      {
        id: "private-case",
        title: "A test-only edge case",
        outcome: "match",
        files: [{ path: "src/input.ts", source: "const value = 1;" }],
        focusPath: "src/input.ts",
        expectedCount: 1,
      },
    ]));

    expect(rule.documentation?.examples).toHaveLength(1);
    expect(rule.documentation?.publicExamples).toEqual([]);
  });

  it("publishes only allowlisted fields from explicitly public examples", () => {
    const rule = documentedRule(documentation([
      {
        id: "private-case",
        title: "A test-only edge case",
        outcome: "match",
        files: [{ path: "src/private.ts", source: "const secret = 1;" }],
        focusPath: "src/private.ts",
        expectedCount: 1,
      },
      {
        id: "rejected-case",
        title: "A reviewed rejection",
        outcome: "match",
        files: [{ path: "src/input.ts", source: "const value = 1;" }],
        focusPath: "src/input.ts",
        expectedCount: 1,
        expectedDiagnostics: [{
          messageId: "message",
          message: "Representative diagnostic.",
          location: { line: 1, column: 1, end: { line: 1, column: 2 } },
          automaticFix: false,
          suggestions: [],
        }],
        public: true,
      },
      {
        id: "accepted-case",
        title: "A reviewed acceptance",
        outcome: "no-match",
        files: [{ path: "src/input.ts", source: "const value = 2;" }],
        focusPath: "src/input.ts",
        expectedCount: 0,
        public: true,
      },
    ]));

    const [published] = publicDocumentation({ "representative-rule": rule });
    const serialized = JSON.stringify(published);

    expect(published?.examples.map((example) => example.id)).toEqual([
      "rejected-case",
      "accepted-case",
    ]);
    expect(serialized).not.toContain("private-case");
    expect(serialized).not.toContain("secret");
    expect(serialized).not.toContain('"public"');
    expect(serialized).not.toContain('"expectedDiagnostics"');
    expect(rule.documentation?.examples[1]?.expectedDiagnostics).toHaveLength(1);
    expect(Object.isFrozen(rule.documentation?.examples[1]?.expectedDiagnostics?.[0]?.location.end)).toBe(true);
    expect(published?.examples.every((example) => example.fixedFiles !== undefined)).toBe(true);
  });

  it("supports safe relative multi-file projects", () => {
    const rule = documentedRule(documentation([
      {
        id: "multi-file-case",
        title: "A project-level relationship",
        outcome: "match",
        files: [
          { path: "src/input.ts", source: "export const value = 1;" },
          { path: "src/consumer.ts", source: 'import { value } from "./input.js";' },
        ],
        focusPath: "src/consumer.ts",
        expectedCount: 1,
      },
    ]));

    expect(rule.documentation?.examples[0]?.files).toHaveLength(2);
  });

  it.each(["../secret.ts", "/tmp/input.ts", "C:\\tmp\\input.ts"])(
    "rejects unsafe example path %s",
    (path) => {
      expect(() => documentedRule(documentation([
        {
          id: "unsafe-path",
          title: "An unsafe virtual path",
          outcome: "match",
          files: [{ path, source: "const value = 1;" }],
          focusPath: path,
          expectedCount: 1,
        },
      ]))).toThrow("safe relative path");
    },
  );

  it("requires both outcomes before any examples become public", () => {
    expect(() => documentedRule(documentation([
      {
        id: "only-positive",
        title: "An incomplete public example set",
        outcome: "match",
        files: [{ path: "src/input.ts", source: "const value = 1;" }],
        focusPath: "src/input.ts",
        expectedCount: 1,
        public: true,
      },
    ]))).toThrow("matching and non-matching");
  });
});

describe("every shipped rule", () => {
  it("has a documentation module and no orphaned one", () => {
    expect(Object.keys(RULE_DOCUMENTATION)).toEqual(Object.keys(PLUGIN.rules));
  });

  it.each(Object.entries(RULES))("%s documents a public matching and a public non-matching example", (_name, rule) => {
    const outcomes = new Set(rule.documentation.publicExamples.map((example) => example.outcome));
    expect(outcomes).toEqual(new Set(["match", "no-match"]));
  });
});

describe("installed example dependency projection", () => {
  it.each(["zod", "@example/typed"])("publishes only declared dependency fields for %s", (module) => {
    const dependency = { module, version: "1.2.3", internalFixtureNote: "unpublished-dependency-note" };
    const file = { path: "src/input.ts", source: "export {};", internalFixtureNote: "unpublished-file-note" };
    const options = [{ reviewedConfiguration: { values: ["literal", 1, true] } }];
    const matching: RuleExample = {
      id: "rejected-case", title: "A reviewed rejection", outcome: "match", expectedCount: 1, public: true,
      focusPath: file.path, files: [file], installedDependencies: [dependency], ruleOptions: options,
    };
    const rule = documentedRule(documentation([
      matching, { ...matching, id: "accepted-case", title: "A reviewed acceptance", outcome: "no-match", expectedCount: 0 },
    ]));
    const [published] = publicDocumentation({ "representative-rule": rule });
    const example = published?.examples[0];
    expect(rule.documentation?.examples[0]?.installedDependencies).toEqual([dependency]);
    expect(example?.installedDependencies).toEqual([{ module, version: "1.2.3" }]);
    expect(example?.ruleOptions).toEqual(options);
    expect(example?.files).toEqual([{ path: file.path, source: file.source }]);
    expect(JSON.stringify(published)).not.toContain("unpublished-");
    expect(Object.isFrozen(example?.installedDependencies?.[0])).toBe(true);
  });

  it.each(["omitted", "empty"])("preserves %s dependency and option setup", (setup) => {
    const base: RuleExample = {
      id: "rejected-case", title: "A reviewed rejection", outcome: "match", expectedCount: 1, public: true,
      focusPath: "src/input.ts", files: [{ path: "src/input.ts", source: "export {};" }],
    };
    const matching = setup === "empty" ? { ...base, installedDependencies: [], ruleOptions: [] } : base;
    const rule = documentedRule(documentation([
      matching, { ...matching, id: "accepted-case", title: "A reviewed acceptance", outcome: "no-match", expectedCount: 0 },
    ]));
    const [published] = publicDocumentation({ "representative-rule": rule });
    const example = published?.examples[0];
    expect(Object.hasOwn(example ?? {}, "installedDependencies")).toBe(setup === "empty");
    expect(Object.hasOwn(example ?? {}, "ruleOptions")).toBe(setup === "empty");
    expect(example?.installedDependencies).toEqual(setup === "empty" ? [] : undefined);
    expect(example?.ruleOptions).toEqual(setup === "empty" ? [] : undefined);
  });
});
