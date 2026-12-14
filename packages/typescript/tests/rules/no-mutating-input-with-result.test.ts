// vitest: shared-module-graph
import rule from "../../src/rules/no-mutating-input-with-result.js";
import { ruleTester } from "./_tester.js";

const RULE_TESTER = ruleTester();

RULE_TESTER.run("no-mutating-input-with-result", rule, {
  valid: [
    { name: "documented example returns-replacement", filename: "src/config.ts", code: "interface Config { enabled: boolean; } function enable(config: Config): Config { return { ...config, enabled: true }; }" },
    { name: "void command", code: "function enable(config: { enabled: boolean }): void { config.enabled = true; }" },
    { name: "async void command", code: "async function enable(config: { enabled: boolean }): Promise<void> { config.enabled = true; }" },
    { name: "receiver state belongs to its owner", code: "class Counter { value = 0; increment(): number { this.value++; return this.value; } }" },
    { name: "copy then change", code: "function enable(config: { enabled: boolean }): boolean { const result = { ...config }; result.enabled = true; return result.enabled; }" },
    { name: "parameter rebound to fresh value", code: "function enable(config: { enabled: boolean }): boolean { config = { enabled: false }; config.enabled = true; return true; }" },
    { name: "readonly writes are compiler-owned", code: "function enable(config: { readonly enabled: boolean }): boolean { config.enabled = true; return true; }" },
    { name: "array ownership has a separate rule", code: "function enable(config: boolean[]): boolean[] { config[0] = true; return config; }" },
    { name: "nested callback owns its command", code: "function enable(config: { enabled: boolean }): boolean { register(() => { config.enabled = true; }); return true; }" },
    { name: "nested descendant is outside direct contract", code: "function enable(config: { child: { enabled: boolean } }): boolean { config.child.enabled = true; return true; }" },
    { name: "imported domain is unresolved", code: "import { Config } from './config.js'; function enable(config: Config): boolean { config.enabled = true; return true; }" },
    { name: "throw-only body has no result", code: "function enable(config: { enabled: boolean }): boolean { config.enabled = true; throw new Error('failed'); }" },
    { name: "return makes later write unreachable", code: "function enable(config: { enabled: boolean }): boolean { return true; config.enabled = true; }" },
    { name: "literal false never writes", code: "function enable(config: { enabled: boolean }): boolean { if (false) config.enabled = true; return true; }" },
    { name: "short circuit never writes", code: "function enable(config: { enabled: boolean }): boolean { false && (config.enabled = true); return true; }" },
    { name: "accumulator with unrelated result", code: "interface Tally { count: number; } function record(tally: Tally, item: string): boolean { tally.count += 1; return item.length > 0; }" },
    { name: "recorder returning another value", code: "interface State { called: boolean; } function handler(state: State): Response { state.called = true; return Response.json({}); }" },
    { name: "generated artifact", filename: "src/generated/config.ts", code: "interface Config { enabled: boolean; } function enable(config: Config): Config { config.enabled = true; return config; }" },
  ],
  invalid: [
    { code: "interface Config { enabled: boolean; } function enable(config: Config): Config { config.enabled = true; return config; }", errors: [{ messageId: "inputWrite" }] },
    ...[
      ["inline object contract", "function enable(config: { enabled: boolean }): { enabled: boolean } { config.enabled = true; return { enabled: true }; }"],
      ["spread replacement", "interface Config { enabled: boolean; } function bump(config: Config): Config { config.enabled = false; return { ...config }; }"],
      ["returned input of another type", "function enable(config: { enabled: boolean }): unknown { config.enabled = true; return config; }"],
      ["spread input of another type", "function enable(config: { enabled: boolean }): object { config.enabled = true; return { ...config }; }"],
      ["named model class", "class Config { enabled = false; } function enable(config: Config): Config { config.enabled = true; return config; }"],
      ["object alias", "type Config = { enabled: boolean }; function enable(config: Config): Config { config.enabled = true; return config; }"],
      ["property increment", "function increment(config: { version: number }): unknown { config.version++; return config; }"],
      ["property deletion", "function clear(config: { version?: number }): unknown { delete config.version; return config; }"],
      ["implicit arrow result", "const enable = (config: { enabled: boolean }): { enabled: boolean } => (config.enabled = true, config);"],
      ["async result", "interface Config { enabled: boolean; } async function enable(config: Config): Promise<Config> { config.enabled = true; return config; }"],
    ].map(([name, code]) => ({ name, code, errors: [{ messageId: "inputWrite" as const }] })),
  ],
});
