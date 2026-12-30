import { readFileSync } from "node:fs";
import { extname } from "node:path";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";

import { format as prettierFormat } from "prettier";
import ts from "typescript";
import { describe, expect, it } from "vitest";
import { z } from "zod";

import { RULES } from "../src/catalog.js";
import type { ExampleFile, RuleExample } from "../src/documentation.js";
import { verifyRuleExamples } from "../src/verify-rule-examples.js";

interface DisplayExample {
  readonly id: string;
  readonly focusPath: string;
  readonly expectedCount: number;
  readonly files: readonly ExampleFile[];
  readonly fixedFiles: readonly ExampleFile[];
}

interface DisplayCatalog {
  readonly rules: Readonly<Record<string, { readonly examples: readonly DisplayExample[] }>>;
}

const DISPLAY = JSON.parse(readFileSync(new URL("../../../apps/docs/src/generated/formatted-code.v1.json", import.meta.url), "utf8")) as DisplayCatalog;
const DOCUMENTED_RULES = Object.entries(RULES).sort(([left], [right]) => left.localeCompare(right));
const SETUP = { installedDependencyRoot: fileURLToPath(new URL("../", import.meta.url)) };

describe("every shipped rule's authored examples", () => {
  it.each(DOCUMENTED_RULES)("%s executes its matching, nonmatching and private examples", async (_id, rule) => {
    await expect(verifyRuleExamples(rule, SETUP)).resolves.toBe(rule.documentation.examples.length);
  });
});

describe("every shipped rule's displayed examples", () => {
  it.each(DOCUMENTED_RULES)("%s preserves behavior after documentation formatting", async (id, rule) => {
    const spec = rule.documentation;
    const display = DISPLAY.rules[spec.key];
    if (display === undefined) throw new Error(`${id}: missing displayed examples`);
    const examples = spec.examples.filter((example) => example.public === true).map((example) => {
      const formatted = display.examples.find((item) => item.id === example.id);
      if (formatted === undefined) throw new Error(`${id}:${example.id}: missing displayed example`);
      expect(formatted.focusPath).toBe(example.focusPath);
      expect(formatted.expectedCount).toBe(example.expectedCount);
      expect(formatted.files.map((file) => file.path)).toEqual(example.files.map((file) => file.path));
      expect(formatted.fixedFiles.map((file) => file.path)).toEqual((example.fixedFiles ?? []).map((file) => file.path));
      return { ...example, files: formatted.files, fixedFiles: formatted.fixedFiles };
    });
    await expect(verifyRuleExamples({ ...rule, documentation: { ...spec, examples } }, { ...SETUP, formatFixedSource: formatDisplayedFixedSource })).resolves.toBe(examples.length);
  });
});

async function formatDisplayedFixedSource(file: ExampleFile, example: RuleExample): Promise<string> {
  if (!example.public) return file.source;
  const lower = file.path.toLowerCase();
  let parser: "typescript" | "babel";
  if (/\.(?:ts|cts|mts)$/u.test(lower) || lower.endsWith(".tsx")) parser = "typescript";
  else if (/\.(?:js|cjs|mjs)$/u.test(lower) || lower.endsWith(".jsx")) parser = "babel";
  else throw new Error(`${example.id}: no displayed source formatter for ${file.path}`);
  const normalize = (source: string): string => `${source.replaceAll("\r\n", "\n").replaceAll("\r", "\n").trimEnd()}\n`;
  const extension = extname(lower);
  return normalize(await prettierFormat(normalize(file.source), {
    filepath: `example${extension === "" ? ".txt" : extension}`,
    parser,
    plugins: [],
    printWidth: 88,
    tabWidth: 2,
  }));
}

function focusSource(ruleId: keyof typeof RULES, exampleId: string): string {
  const example = RULES[ruleId].documentation.examples.find((item) => item.id === exampleId);
  const source = example?.files.find((file) => file.path === example.focusPath)?.source;
  if (source === undefined) throw new Error(`${ruleId}:${exampleId}: missing source`);
  return source;
}

function execute(source: string, expression: string, globals: Readonly<Record<string, unknown>> = {}): unknown {
  const compiled = ts.transpileModule(`${source}\n${expression}`, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } });
  return runInNewContext(compiled.outputText, { exports: {}, ...globals });
}

it("the switch remediation preserves every documented branch and the fallback", () => {
  const inputs = '["a", "b", "c", "missing"]';
  const before = execute(focusSource("prefer-switch-for-repeated-equality", "repeated-equality"), `JSON.stringify(${inputs}.map(render));`);
  const after = execute(focusSource("prefer-switch-for-repeated-equality", "switch-dispatch"), `JSON.stringify(${inputs}.map(render));`);
  expect(before).toBe('["alpha","beta","gamma","unknown"]');
  expect(after).toBe(before);
});

it("the structural comparator remediation ignores insertion order and retains value differences", () => {
  const source = focusSource("no-json-stringify-object-equality", "domain-comparator");
  expect(execute(source, "same;")).toBe(true);
  expect(execute(source, "sameRecord({ id: '1', state: 'ready' }, { id: '1', state: 'failed' });")).toBe(false);
  expect(execute(focusSource("no-json-stringify-object-equality", "serialized-object-equality"), "same;")).toBe(false);
});

const ZOD_GLOBALS = { require: (specifier: string): { readonly z: typeof z } => {
  if (specifier !== "zod") throw new Error(`Unexpected example dependency: ${specifier}`);
  return { z };
} };

it("hoisting the documented refinement preserves acceptance, rejection and trimming", () => {
  const expression = "JSON.stringify([1, ' Ada ', '', 'x'.repeat(129)].map(value => { try { return { accepted: true, value: parse(value) }; } catch { return { accepted: false }; } }));";
  const before = execute(focusSource("prefer-module-level-refined-schema", "local-refinement"), expression, ZOD_GLOBALS);
  const after = execute(focusSource("prefer-module-level-refined-schema", "module-refinement"), expression, ZOD_GLOBALS);
  expect(before).toBe('[{"accepted":false},{"accepted":true,"value":"Ada"},{"accepted":false},{"accepted":false}]');
  expect(after).toBe(before);
});

it("the documented payload validator validates actual response data", async () => {
  const source = focusSource("prefer-schema-for-api-payload", "validated-payload");
  await expect(execute(source, "load(new Response(JSON.stringify({ id: 'user-1' })));", { ...ZOD_GLOBALS, Response })).resolves.toBe("user-1");
  await expect(execute(source, "load(new Response(JSON.stringify({ id: 1 })));", { ...ZOD_GLOBALS, Response })).rejects.toThrow(z.ZodError);
});

it("removing declaration commentary preserves the enum's public values", () => {
  const before = execute(focusSource("no-declaration-comment-wall", "restated-enum-members"), "JSON.stringify(Status);");
  const after = execute(focusSource("no-declaration-comment-wall", "uncommented-members"), "JSON.stringify(Status);");
  expect(after).toBe(before);
});

it("removing member commentary preserves fields, types and optionality", () => {
  const fields = (source: string): readonly object[] => {
    const tree = ts.createSourceFile("example.ts", source, ts.ScriptTarget.Latest, true);
    const declaration = tree.statements.find(ts.isInterfaceDeclaration);
    if (declaration === undefined) throw new Error("Missing interface");
    return declaration.members.map((member) => ({
      name: member.name?.getText(tree),
      optional: ts.isPropertySignature(member) && member.questionToken !== undefined,
      type: ts.isPropertySignature(member) ? member.type?.getText(tree) : undefined,
    }));
  };
  expect(fields(focusSource("no-declaration-comment-wall", "uncommented-type-members"))).toEqual(fields(focusSource("no-declaration-comment-wall", "restated-type-members")));
});

it("the documented never helper makes an added union member a compiler error", () => {
  const codes = (source: string): readonly number[] => {
    const filename = "/sarj-example/render.ts";
    const options: ts.CompilerOptions = { noEmit: true, strict: true, target: ts.ScriptTarget.ES2022, types: [] };
    const host = ts.createCompilerHost(options);
    const original = host.getSourceFile.bind(host);
    host.getSourceFile = (path, ...args) => path === filename
      ? ts.createSourceFile(path, source, ts.ScriptTarget.ES2022, true)
      : original(path, ...args);
    const program = ts.createProgram([filename], options, host);
    return ts.getPreEmitDiagnostics(program).map((diagnostic) => diagnostic.code);
  };
  const source = focusSource("require-assert-never", "assert-never-default");
  expect(codes(source)).toEqual([]);
  expect(codes(source.replace("'a' | 'b'", "'a' | 'b' | 'c'"))).toContain(2345);
});

function queryExample() {
  class QueryClient {}
  type Selection = { id: string; opening: number } | { id: string; revision: number; readPreview: (id: string) => Promise<string> };
  let client: QueryClient | undefined;
  let state: Selection | undefined;
  let answer: unknown;
  let read: (() => Promise<unknown>) | undefined;
  const keys: unknown[] = [];
  const result = { isPending: true, isFetching: false, isSuccess: false, isError: false, data: undefined };
  const globals = { result, require(specifier: string) {
    if (specifier === "react") return {
      useState(initial: Selection | (() => QueryClient)) {
        if (typeof initial === "function") return [client ??= initial()];
        const update = (next: Selection | ((previous: Selection) => Selection)) => {
          state = typeof next === "function" ? next(state ?? initial) : next;
        };
        return [state ??= initial, update];
      },
    };
    if (specifier === "./approval-actions") return { getApproval: () => Promise.resolve(answer) };
    if (specifier !== "@tanstack/react-query") throw new Error(`Unexpected example dependency: ${specifier}`);
    return {
      QueryClient,
      queryOptions: (options: unknown) => options,
      useQuery(options: { queryKey: unknown[]; enabled?: boolean; throwOnError?: boolean; queryFn: () => Promise<unknown> }, owner: unknown) {
        expect(owner).toBeInstanceOf(QueryClient);
        expect(owner).toBe(client);
        expect(options).toMatchObject({
          gcTime: 0, staleTime: Infinity, retry: false, networkMode: "always",
          refetchOnReconnect: false, refetchOnWindowFocus: false,
        });
        if (options.queryKey[0] === "approval") {
          expect(options.enabled).toBe(keys.length > 0);
          expect(options.throwOnError ?? false).toBe(false);
        }
        if (options.enabled) read = options.queryFn;
        keys.push(options.queryKey);
        return result;
      },
    };
  } };
  const check = (reply: unknown) => {
    if (read === undefined) throw new Error("Missing approval query");
    answer = reply;
    return read();
  };
  return { globals, keys, check };
}

it("no-server-data-in-effect isolates replacement readers and leaves retry to the user", () => {
  const { globals, keys } = queryExample();
  const source = focusSource("no-server-data-in-effect", "query-loads-the-answer");
  expect(execute(source, `
    const first = async () => "first";
    const second = async () => "second";
    const show = (readPreview, id = "a") => usePreview({ id, readPreview });
    show(first);
    show(first);
    show(second);
    Object.assign(result, { isPending: false, isError: true });
    const failed = show(first);
    const returned = failed.retry();
    show(first);
    show(first, "b");
    show(first);
    [failed.text, returned];
  `, globals)).toEqual(["Unavailable", undefined]);
  expect(keys).toEqual([0, 0, 1, 2, 3, 4, 5].map((revision) => ["preview", revision === 4 ? "b" : "a", revision]));
});

it("no-server-data-in-handler checks each opening and requires a positive verdict only for a mandatory check", async () => {
  const { globals, keys, check } = queryExample();
  const source = focusSource("no-server-data-in-handler", "query-for-the-selection");
  expect(execute(source, `
    const returned = useReview(false).open("a");
    const pending = useReview(false);
    pending.open("a");
    Object.assign(result, { isPending: false, isError: true });
    const failed = useReview(false);
    result.data = true;
    const blocked = useReview(true);
    failed.open("a");
    Object.assign(result, { isError: false, isSuccess: true, data: false });
    const denied = useReview(true);
    result.data = true;
    const approved = useReview(true);
    result.isFetching = true;
    const refreshing = useReview(true);
    ({ returned, warning: failed.warning, disabled: [pending, failed, blocked, denied, approved, refreshing].map(view => view.disabled) });
  `, globals)).toEqual({ returned: undefined, warning: "Check unavailable", disabled: [true, false, true, true, false, true] });
  expect(keys.slice(1)).toEqual([1, 2, 2, 3, 3, 3].map((opening) => ["approval", "a", opening]));
  await expect(check({ error: "Unavailable" })).rejects.toThrow("Check unavailable");
  await expect(check(false)).resolves.toBe(false);
  await expect(check(true)).resolves.toBe(true);
});

it.each([false, true])("no-server-data-in-handler passes navigation signals to the router (required = %s)", async (required) => {
  const { globals, check } = queryExample();
  const source = focusSource("no-server-data-in-handler", "query-for-the-selection");
  const redirect = new Error("Redirect");
  const rethrowNavigation = (error: unknown) => {
    if (error === redirect) throw redirect;
  };
  const scope = { ...globals, required, rethrowNavigation };
  expect(execute(source, `
    useReview(required, rethrowNavigation).open("a");
    useReview(required, rethrowNavigation);
  `, scope)).toMatchObject({ disabled: true, warning: null });
  await expect(check(Promise.reject(redirect))).rejects.toBe(redirect);
  expect(execute(source, `
    Object.assign(result, { isPending: false, isError: true, error: redirect });
    try { useReview(required, rethrowNavigation); } catch (error) { error; }
  `, { ...scope, redirect })).toBe(redirect);
  expect(execute(source, `
    Object.assign(result, { isPending: false, isError: true, error: new Error("Offline") });
    useReview(required, rethrowNavigation);
  `, scope)).toMatchObject({ disabled: required, warning: "Check unavailable" });
});
