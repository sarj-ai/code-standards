/**
 * @fileoverview no-spy-outliving-test — report `vi.spyOn(shared, "method").mockReturnValue(value)` that a test never gives back.
 *
 * Vitest at most clears recorded calls between tests and keeps the fake: later tests of the file call it too.
 */

import type { FixFn } from "@oxlint/plugins";

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { directArgumentCall, forEachAstChild, isWrittenOrDeleted, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { enclosingFunction, isConstDeclaration } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";
import { acceptedTestFrameworkName, runtimeImportModule, vitestFixtureTestName } from "../utils/test-mock-provenance.js";
import { mayGiveBackSpies } from "../utils/vitest-settings.js";
import { vitestMajor } from "../utils/vitest-major.js";
import { testVitestMockMethod } from "./_test-vitest-mock-method.js";

const NAME = "no-spy-outliving-test";
const FIRST_SUPPORTED_MAJOR = 4;
const TESTS: ReadonlySet<string> = new Set(["it", "test"]);
const SUITES: ReadonlySet<string> = new Set(["describe", "suite"]);
const TABLES: ReadonlySet<string> = new Set(["each", "for"]);
const MODIFIERS: ReadonlySet<string> = new Set([...TABLES, "concurrent", "fails", "only", "runIf", "sequential", "shuffle", "skip", "skipIf"]);
const LOOP = /^(?:DoWhile|For|ForIn|ForOf|While)Statement$/u;
const PERMANENT_FAKE = /^mock(?:Implementation|RejectedValue|ResolvedValue|ReturnThis|ReturnValue|Throw)$/u;
const GIVES_BACK: ReadonlySet<string> = new Set(["mockReset", "mockRestore"]);
const GIVES_ALL_BACK: ReadonlySet<string> = new Set(["resetAllMocks", "restoreAllMocks"]);
const EVERY_SPY = "*";
const ONCE_PER_FILE: ReadonlySet<string> = new Set(["afterAll", "beforeAll"]);
const GIVES_BACK_BY_CONFIG = /\b(?:mockReset|restoreMocks)\b/u;
const VI_FN_PROPERTY = /\b(\w+)\s*:\s*vi\s*\.\s*fn\b/gu;
const REPLACES: ReadonlySet<string> = new Set(["doMock", "mock", "stubGlobal"]);
const FAKED_BY_TIMERS = /\b(?:Date|performance|nextTick|queueMicrotask|(?:clear|set)(?:Immediate|Interval|Timeout)|(?:cancel|request)(?:AnimationFrame|IdleCallback))\b/u;

type TestCallback = NonNullable<ReturnType<typeof enclosingFunction>>;

interface Spy {
  readonly call: ESTree.CallExpression;
  readonly target: Node;
  readonly method: string | null;
  /** The spied member as written, such as `services.user.me`. */
  readonly member: string;
  /** The test around the spy, also when a function of the test makes it. */
  readonly test: TestCallback | null;
  /** The mock methods called on it, or null when it is given back or other code may do that. */
  readonly mockMethods: ReadonlySet<string> | null;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Restore a faked method when the test that fakes it ends.", url: docsUrl(NAME) },
    hasSuggestions: true,
    schema: [],
    messages: {
      noSpyOutlivingTest:
        "Vitest does not restore this method when the test ends, so any test that runs after it in this file gets the fake too. Write `using {{name}} = vi.spyOn(...)` in the test's own block: the original is back when that block ends.",
      declareWithUsing: "Declare the spy with `using`, which restores the original when the test ends.",
    },
  },
  createOnce(context) {
    let spies: Spy[] = [];
    // Needs no reset: every spy in a test comes after the start of a test of the same file.
    let lastTestStart = 0;
    let givenBack = new Map<string, Set<TestCallback | null>>();
    let replaced = new Set<string | null | undefined>();
    /** Notes that this test, or null for code outside the tests, gives back a member or may use the spy on it. */
    const giveBack = (member: string, test: TestCallback | null): void => {
      givenBack.set(member, (givenBack.get(member) ?? new Set()).add(test));
    };
    return {
      before() {
        spies = [];
        givenBack = new Map();
        const { text } = context.sourceCode;
        replaced = new Set(text.matchAll(VI_FN_PROPERTY).map(([, name]) => name));
        return /\bspyOn\b/u.test(text) &&
          !isGeneratedFile({ filename: context.filename, cwd: context.cwd }, text) &&
          (vitestMajor(context.filename) ?? 0) >= FIRST_SUPPORTED_MAJOR && !mayGiveBackSpies(context.filename);
      },
      CallExpression(node: Node) {
        if (node.type !== "CallExpression") return;
        const source = context.sourceCode;
        if (isTestCallee(source, node.callee)) lastTestStart = node.range[0];
        const spy = spyOf(source, node);
        if (spy !== null) spies.push(spy);
        if (spy !== null && (spy.test === null || spy.mockMethods === null)) giveBack(spy.member, spy.test);
        const [name] = node.arguments;
        if (name !== undefined && REPLACES.has(testVitestMockMethod(source, node) ?? "")) {
          replaced.add(staticString(name.type === "ImportExpression" ? name.source : name));
        }
      },
      MemberExpression(node: Node) {
        if (node.type !== "MemberExpression") return;
        const source = context.sourceCode;
        const isEverySpy = givesAllBack(source, node);
        // A chain that starts with a call names no member of a shared object.
        if (!isEverySpy && rootIdentifier(node) === null) return;
        const test = enclosingTest(source, node);
        const member = isEverySpy ? EVERY_SPY : memberName(source, node.object, getPropertyName(node));
        if (isEverySpy || test === null || isRestored(node)) giveBack(member, test);
        if (test === null && isWrittenOrDeleted(node)) giveBack(`${member}.`, null);
      },
      "Program:exit"() {
        const source = context.sourceCode;
        const offered = new Set<string>();
        for (const spy of spies) {
          const { test } = spy;
          if (test === null || enclosingFunction(spy.call) !== test || !staysFaked(spy) || !isShared(source, spy.target) ||
            lastTestStart < test.range[1] && !runsRepeatedly(source, test) || isReplaced(source, spy, replaced) ||
            [EVERY_SPY, spy.member, ...pathsTo(spy.member)].some((member) => givenBack.get(member)?.has(null) || givenBack.get(member)?.has(test))) continue;
          const suggestion = usingSuggestion(source, spy, test);
          const declaration = `${test.range[0]} ${suggestion?.name}`;
          context.report({
            node: spy.call,
            messageId: "noSpyOutlivingTest",
            data: { name: suggestion?.name ?? "spy" },
            suggest: suggestion === null || offered.has(declaration) ? [] : [{ messageId: "declareWithUsing", fix: suggestion.fix }],
          });
          offered.add(declaration);
        }
      },
    };
  },
});

function spyOf(source: SourceCode, call: ESTree.CallExpression): Spy | null {
  const [target, method] = call.arguments;
  if (target === undefined || method === undefined || testVitestMockMethod(source, call) !== "spyOn") return null;
  const name = staticString(method);
  const mockMethods = new Set<string>();
  return {
    call,
    target,
    method: name,
    member: memberName(source, target, name ?? source.getText(method)),
    test: enclosingTest(source, call),
    mockMethods: staysInTest(source, call, mockMethods) ? mockMethods : null,
  };
}

/** `services.user.me`, without the `!` of `services.user!.me`. */
function memberName(source: SourceCode, object: Node, name: string | null): string {
  return `${source.getText(object).replaceAll("!", "")}.${name}`;
}

/** `services.user.` for `services.user.me`: the key of an object that code outside the tests replaces. */
function pathsTo(member: string): readonly string[] {
  return [...member.matchAll(/\./gu)].map(({ index }) => member.slice(0, index + 1));
}

function enclosingTest(source: SourceCode, node: Node): TestCallback | null {
  const callback = enclosingFunction(node);
  if (callback === null) return null;
  const call = directArgumentCall(callback);
  return call !== null && isTestCallee(source, call.callee) ? callback : enclosingTest(source, callback);
}

/** Whether this is `it`, or a form of it such as `it.concurrent` or `it.each(rows)`. */
function isTestCallee(source: SourceCode, callee: Node): boolean {
  const root = frameworkRoot(callee);
  return root !== null && (acceptedTestFrameworkName(source, root, "test", TESTS) ?? vitestFixtureTestName(source, root)) !== null;
}

function frameworkRoot(callee: Node): Identifier | null {
  const node = unwrapExpression(callee);
  if (node.type === "Identifier") return node;
  if (node.type === "CallExpression") return frameworkRoot(node.callee);
  if (node.type === "TaggedTemplateExpression") return frameworkRoot(node.tag);
  return node.type === "MemberExpression" && MODIFIERS.has(getPropertyName(node) ?? "") ? frameworkRoot(node.object) : null;
}

/** Collects the mock methods called on a spy; false when it is given back or leaves the test, where other code may do so. */
function staysInTest(source: SourceCode, spy: Node, mockMethods: Set<string>): boolean {
  const value = outerExpression(spy);
  const parent = parentOf(value);
  if (parent?.type === "MemberExpression" && parent.object === value) {
    const name = getPropertyName(parent);
    if (name === null || GIVES_BACK.has(name)) return false;
    const call = chainedCall(value);
    if (call === null) return true;
    // Without a function, `mockImplementation()` keeps calling the original.
    if (name !== "mockImplementation" || call.arguments.length > 0) mockMethods.add(name);
    return staysInTest(source, call, mockMethods);
  }
  if (parent?.type === "VariableDeclarator" && parent.id.type === "Identifier") {
    const { id } = parent;
    return !isUsing(parentOf(parent)) && (findVariable(source.getScope(id), id.name)?.references ?? []).every(({ identifier }) =>
      identifier === id || staysInTest(source, identifier, mockMethods));
  }
  return parent?.type === "ExpressionStatement" || parent?.type === "CallExpression" && (parent.callee === value || isExpect(parent.callee));
}

/** The call in `spy.mockReturnValue(value)`: every such method returns the spy itself. */
function chainedCall(spy: Node): ESTree.CallExpression | null {
  const member = parentOf(outerExpression(spy));
  if (member?.type !== "MemberExpression" || !getPropertyName(member)?.startsWith("mock")) return null;
  const call = parentOf(member);
  return call?.type === "CallExpression" && call.callee === member ? call : null;
}

function isUsing(declaration: Node | null): boolean {
  return declaration?.type === "VariableDeclaration" && /using$/u.test(declaration.kind);
}

/** `expect(spy)` or `expect.soft(spy)`. */
function isExpect(callee: Node): boolean {
  const root = callee.type === "MemberExpression" ? callee.object : callee;
  return root.type === "Identifier" && root.name === "expect";
}

function staysFaked({ mockMethods }: Spy): boolean {
  return mockMethods !== null && [...mockMethods].some((name) => PERMANENT_FAKE.test(name));
}

function rootIdentifier(target: Node): Identifier | null {
  const node = unwrapExpression(target);
  if (node.type === "MemberExpression") return rootIdentifier(node.object);
  return node.type === "Identifier" ? node : null;
}

/** Whether later tests can reach the target: a global, or a variable of the module that no code sets again. */
function isShared(source: SourceCode, target: Node): boolean {
  const root = rootIdentifier(target);
  if (root === null) return false;
  const variable = findVariable(source.getScope(root), root.name);
  return variable === null || variable.scope.block.type === "Program" &&
    !variable.references.some((reference) => reference.isWrite() && reference.init !== true);
}

/** `member.mockRestore()`, also through a call that only types it, such as `vi.mocked(member)`. */
function isRestored(member: Node): boolean {
  const receiver = parentOf(directArgumentCall(member) ?? outerExpression(member));
  return receiver?.type === "MemberExpression" && GIVES_BACK.has(getPropertyName(receiver) ?? "");
}

/** `vi.restoreAllMocks`, except in a hook that runs once for the whole file, or `vi.setConfig({ restoreMocks: true })`. */
function givesAllBack(source: SourceCode, member: ESTree.MemberExpression): boolean {
  const name = getPropertyName(member) ?? "";
  const parent = parentOf(member);
  if (name === "setConfig" && parent !== null) return GIVES_BACK_BY_CONFIG.test(source.getText(parent));
  if (!GIVES_ALL_BACK.has(name)) return false;
  for (let node = parent; node !== null; node = parentOf(node)) {
    if (node.type === "CallExpression" && node.callee.type === "Identifier" && ONCE_PER_FILE.has(node.callee.name)) return enclosingFunction(node) !== null;
  }
  return true;
}

/** Something else replaces the target or already fakes the method: undoing that drops the spy, and `using` would drop a default. */
function isReplaced(source: SourceCode, { member, target }: Spy, replaced: ReadonlySet<string | null | undefined>): boolean {
  const root = rootIdentifier(target);
  const module = root === null ? null : runtimeImportModule(source, root);
  return module !== null && replaced.has(module) || member.split(".").some((name) => replaced.has(name)) ||
    FAKED_BY_TIMERS.test(member) && /\buseFakeTimers\b/u.test(source.text);
}

/** A table, a test in a loop, or one that a function other than a plain suite registers. */
function runsRepeatedly(source: SourceCode, callback: TestCallback): boolean {
  const call = directArgumentCall(callback);
  if (call === null || isTable(call.callee)) return true;
  for (let node = parentOf(call); node !== null; node = parentOf(node)) {
    if (LOOP.test(node.type)) return true;
    if (node.type !== "ArrowFunctionExpression" && node.type !== "FunctionExpression" && node.type !== "FunctionDeclaration") continue;
    const suite = directArgumentCall(node);
    const root = suite === null ? null : frameworkRoot(suite.callee);
    if (suite === null || root === null || acceptedTestFrameworkName(source, root, "test", SUITES) === null || isTable(suite.callee)) return true;
  }
  return false;
}

function isTable(callee: Node): boolean {
  const node = unwrapExpression(callee);
  if (node.type === "CallExpression") return isTable(node.callee);
  if (node.type === "TaggedTemplateExpression") return isTable(node.tag);
  return node.type === "MemberExpression" && (TABLES.has(getPropertyName(node) ?? "") || isTable(node.object));
}

/** Only where the end of the test's block is the end of its work, and the spy is a statement of that block. */
function usingSuggestion(source: SourceCode, { call, method }: Spy, { body }: TestCallback): { readonly name: string; readonly fix: FixFn } | null {
  if (body?.type !== "BlockStatement" || returnsUnawaited(source, body)) return null;
  let value: Node = call;
  for (let next = chainedCall(value); next !== null; next = chainedCall(value)) value = next;
  const parent = parentOf(outerExpression(value));
  if (parent?.type === "ExpressionStatement") {
    const name = `_${method}`;
    return parentOf(parent) === body && /^\w+$/u.test(method ?? "") && findVariable(source.getScope(parent), name) === null
      ? { name, fix: (fixer) => fixer.insertTextBefore(parent, `using ${name} = `) } : null;
  }
  const declaration = parent?.type === "VariableDeclarator" ? parentOf(parent) : null;
  if (parent?.type !== "VariableDeclarator" || parent.id.type !== "Identifier" || declaration?.type !== "VariableDeclaration" ||
    !isConstDeclaration(declaration) || declaration.declarations.length > 1 || parentOf(declaration) !== body) return null;
  const [start] = declaration.range;
  return { name: parent.id.name, fix: (fixer) => fixer.replaceTextRange([start, start + "const".length], "using") };
}

function returnsUnawaited(source: SourceCode, node: Node): boolean {
  if (node.type === "ReturnStatement") return node.argument !== null && node.argument.type !== "AwaitExpression";
  return node.type !== "ArrowFunctionExpression" && node.type !== "FunctionExpression" && node.type !== "FunctionDeclaration" &&
    forEachAstChild(node, source.visitorKeys, (child) => returnsUnawaited(source, child));
}
