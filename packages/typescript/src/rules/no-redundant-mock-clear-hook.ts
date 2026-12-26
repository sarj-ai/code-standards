/**
 * @fileoverview no-redundant-mock-clear-hook — report `vi.clearAllMocks()` and `mock.mockClear()` in per-test hooks.
 *
 * Vitest 5 turns `clearMocks` on by default: it empties the recorded calls of every mock before each test, ahead of
 * the `beforeEach` hooks. A hook that clears again changes nothing unless something called or read a mock in between.
 */

import type { FixFn } from "@oxlint/plugins";

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { forEachAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { enclosingFunction } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { acceptedTestFrameworkName, runtimeImportModule } from "../utils/test-mock-provenance.js";
import { mayTurnOffClearMocks } from "../utils/may-turn-off-clear-mocks.js";
import { vitestMajor } from "../utils/vitest-major.js";
import { testVitestMockMethod } from "./_test-vitest-mock-method.js";

const NAME = "no-redundant-mock-clear-hook";
const FIRST_MAJOR_THAT_CLEARS = 5;
const HOOKS: ReadonlySet<string> = new Set(["afterAll", "afterEach", "aroundEach", "beforeAll", "beforeEach"]);
const HOOKS_BEFORE_A_TEST: ReadonlySet<string> = new Set(["aroundEach", "beforeEach"]);
// These set up or reset the test environment without calling a mock.
const SILENT_VI_METHODS: ReadonlySet<string> = new Set([
  "clearAllMocks", "fn", "mocked", "resetAllMocks", "resetModules", "restoreAllMocks", "setSystemTime", "spyOn",
  "stubEnv", "stubGlobal", "unstubAllEnvs", "unstubAllGlobals", "useFakeTimers", "useRealTimers",
]);
const MOCK_SETUP_METHOD = /^mock(?:Clear|Reset|Restore|Implementation|Return|Resolved|Rejected|Throw)/u;
// An afterEach or afterAll that reads calls depends on when they are cleared.
const READS_CALLS = /\bexpect\b|\bassert|\.mock\b|\blastCall\b/u;
// Code that runs around the hooks: wrappers, per-test callbacks and the fixtures of an extended test.
const OTHER_SETUP = /\b(?:aroundAll|aroundEach|onTestFailed|onTestFinished)\b|\.\s*extend\b/u;
// `vi.setConfig` beside the word `clearMocks`, or with options that are not all written in place.
const SETS_CLEAR_MOCKS = /\.\s*setConfig\s*\(\s*(?:[^{\s]|\{[^;]*(?:\.\.\.|\[))|\bclearMocks\b[^]*\.\s*setConfig\s*\(|\.\s*setConfig\s*\([^]*\bclearMocks\b/u;
// A scoped package, a Node module or a plain name; `test/helpers` can be a path alias of the project.
const PACKAGE = /^(?:node:.+|@[a-z][^/]*\/.+|[a-z][^/]*)$/u;
const MAKES_A_MOCK = /^\w+\.(?:fn|hoisted|spyOn)\b/u;
const CONTINUES_A_STATEMENT = /^[([`+\-/]/u;

interface Hook {
  readonly name: string;
  readonly call: ESTree.CallExpression;
  readonly suite: Node | null;
  /** The hook's statements, or null when its callback is not written in place. */
  readonly statements: readonly Node[] | null;
}

interface SourceEdit {
  readonly start: number;
  readonly end: number;
  readonly text: string;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Leave out mock clearing that Vitest already does before each test.", url: docsUrl(NAME) },
    fixable: "code",
    schema: [],
    messages: {
      noRedundantMockClearHook:
        "Vitest clears the calls of every mock before each test (`clearMocks` is on by default since Vitest 5). Remove this call, and the hook if nothing else is left in it.",
    },
  },
  createOnce(context) {
    let hooks: Hook[] = [];
    return {
      before() {
        hooks = [];
        const source = context.sourceCode;
        return /\b(?:clearAllMocks|mockClear)\b/u.test(source.text) &&
          !isGeneratedFile({ filename: context.filename, cwd: context.cwd }, source.text) &&
          source.ast.body.some((statement) =>
            statement.type === "ImportDeclaration" && statement.source.value === "vitest" && statement.importKind !== "type") &&
          !hasOtherSetup(source) && !SETS_CLEAR_MOCKS.test(source.text) && (vitestMajor(context.filename) ?? 0) >= FIRST_MAJOR_THAT_CLEARS &&
          !mayTurnOffClearMocks(context.filename);
      },
      CallExpression(node: Node) {
        if (node.type !== "CallExpression") return;
        const name = hookName(context.sourceCode, node.callee);
        if (name !== null) hooks.push({ name, call: node, suite: enclosingFunction(node), statements: callbackStatements(node) });
      },
      "Program:exit"() {
        const source = context.sourceCode;
        const findings = hooks.flatMap((hook) => {
          const [first, ...others] = redundantClears(source, hook, hooks);
          return first === undefined ? [] : [{ node: first, removals: removals(source, hook, [first, ...others]) }];
        });
        // Two hooks can hold the only uses of one import, so a single fix carries the edits of the whole file.
        const carrier = findings.find((finding) => finding.removals !== null);
        const fix = removalFix(source, findings.flatMap((finding) => finding.removals ?? []));
        for (const { node } of findings) {
          const report = { node, messageId: "noRedundantMockClearHook" };
          context.report(node === carrier?.node && fix !== null ? { ...report, fix } : report);
        }
      },
    };
  },
});

/** A `test` or `pageTest` from another module may be an extended one, with fixtures that run around the hooks. */
function hasOtherSetup(source: SourceCode): boolean {
  return OTHER_SETUP.test(source.text) || source.ast.body.some((statement) =>
    statement.type === "ImportDeclaration" && statement.source.value !== "vitest" &&
    statement.specifiers.some((specifier) => /\b(?:it|test|\w+Test)\b/u.test(source.getText(specifier))));
}

/** `beforeEach` from Vitest, or the same hook of an extended test such as `test.beforeEach`. */
function hookName(source: SourceCode, callee: Node): string | null {
  if (callee.type === "Identifier") return acceptedTestFrameworkName(source, callee, "test", HOOKS);
  const name = callee.type === "MemberExpression" ? getPropertyName(callee) : null;
  return name !== null && HOOKS.has(name) ? name : null;
}

/** Null also for a callback with parameters: fixtures run after Vitest's own clear and may call mocks. */
function callbackStatements(call: ESTree.CallExpression): readonly Node[] | null {
  const callback = call.arguments[0];
  if (callback?.type !== "ArrowFunctionExpression" && callback?.type !== "FunctionExpression" || callback.params.length > 0) return null;
  return callback.body?.type === "BlockStatement" ? callback.body.body : callback.body ? [callback.body] : null;
}

function redundantClears(source: SourceCode, hook: Hook, hooks: readonly Hook[]): readonly Node[] {
  if (hook.statements === null) return [];
  if (hook.name === "afterEach") {
    return hooks.some((other) => mayReadCalls(source, other))
      ? [] : hook.statements.filter((statement) => isClear(source, statement));
  }
  if (hook.name !== "beforeEach" || hooks.some((other) => runsBefore(other, hook) && !isSilent(source, other.statements))) return [];
  const firstNoisy = hook.statements.findIndex((statement) => mayCallMock(source, statement));
  return hook.statements.slice(0, firstNoisy === -1 ? undefined : firstNoisy).filter((statement) => isClear(source, statement));
}

/** Hooks of an outer suite run first wherever they stand, hooks of one suite in source order; a helper may register its hooks anywhere. */
function runsBefore(other: Hook, hook: Hook): boolean {
  if (other === hook || !HOOKS_BEFORE_A_TEST.has(other.name)) return false;
  if (other.suite === hook.suite) return other.call.range[0] < hook.call.range[0];
  return other.suite === null || isInHelper(other.suite) ||
    hook.suite !== null && other.suite.range[0] < hook.suite.range[0] && other.suite.range[1] > hook.suite.range[1];
}

/** Not only inside the callbacks of `describe`, but in a function that any suite may call. */
function isInHelper(suite: Node): boolean {
  if (parentOf(suite)?.type !== "CallExpression") return true;
  const outer = enclosingFunction(suite);
  return outer !== null && isInHelper(outer);
}

function isSilent(source: SourceCode, statements: readonly Node[] | null): boolean {
  return statements !== null && !statements.some((statement) => mayCallMock(source, statement));
}

/** Teardown, and `beforeAll` of a later suite, is trusted only when each call is known; a setup hook can also return a teardown. */
function mayReadCalls(source: SourceCode, hook: Hook): boolean {
  if (READS_CALLS.test(source.getText(hook.call))) return true;
  const isSetup = hook.name === "beforeEach" || hook.name === "beforeAll";
  if (hook.statements !== null) {
    return hook.statements.some((statement) =>
      isSetup && mayReturnTeardown(source, statement) || hook.name !== "beforeEach" && callsUnknown(source, statement));
  }
  if (isSetup) return true;
  const callback = hook.call.arguments[0];
  return callback?.type !== "Identifier" || !isPackageImport(source, callback);
}

function mayReturnTeardown(source: SourceCode, node: Node): boolean {
  if (node.type === "ReturnStatement") return node.argument !== null;
  // The body of an arrow function without braces is its return value.
  if (node.parent?.type === "ArrowFunctionExpression") return node.type !== "CallExpression" || !isSetupCall(source, node);
  return !isFunction(node) && forEachAstChild(node, source.visitorKeys, (child) => mayReturnTeardown(source, child));
}

/** Any call that is not to Vitest, to a package or to a global such as `document`. */
function callsUnknown(source: SourceCode, node: Node): boolean {
  if (node.type === "NewExpression" || node.type === "TaggedTemplateExpression") return true;
  if (node.type === "CallExpression" && !isSetupCall(source, node)) {
    let root = unwrapExpression(node.callee);
    while (root.type === "MemberExpression") root = unwrapExpression(root.object);
    if (root.type !== "Identifier" || findVariable(source.getScope(root), root.name)?.defs.length && !isPackageImport(source, root)) return true;
  }
  return forEachAstChild(node, source.visitorKeys, (child) => callsUnknown(source, child));
}

function isPackageImport(source: SourceCode, identifier: Identifier): boolean {
  return PACKAGE.test(runtimeImportModule(source, identifier) ?? "");
}

function isFunction(node: Node) {
  return node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression" || node.type === "FunctionDeclaration";
}

function isClear(source: SourceCode, statement: Node): boolean {
  const call = unwrapExpression(statement.type === "ExpressionStatement" ? statement.expression : statement);
  if (call.type !== "CallExpression" || call.arguments.length > 0) return false;
  if (testVitestMockMethod(source, call) === "clearAllMocks") return true;
  const callee = unwrapExpression(call.callee);
  return callee.type === "MemberExpression" && getPropertyName(callee) === "mockClear" && isPlainReceiver(source, callee.object);
}

/** `mock`, `api.mock` or `vi.mocked(mock)`, if Vitest made the mock: others are not cleared by it, and reading these has no effect. */
function isPlainReceiver(source: SourceCode, expression: Node): boolean {
  const receiver = unwrapExpression(expression);
  if (receiver.type === "CallExpression") {
    const [mocked] = receiver.arguments;
    return testVitestMockMethod(source, receiver) === "mocked" && mocked !== undefined && isPlainReceiver(source, mocked);
  }
  const root = rootIdentifier(receiver);
  const module = root === null ? null : runtimeImportModule(source, root);
  if (module !== null) return ["mock", "doMock"].some((method) => [`("${module}"`, `(import("${module}")`].some((call) => source.text.includes(method + call)));
  const origin = originOf(source, receiver);
  return origin !== null && (MAKES_A_MOCK.test(source.getText(origin)) || origin.type === "CallExpression" && isPlainReceiver(source, origin));
}

function rootIdentifier(expression: Node): Identifier | null {
  const node = unwrapExpression(expression);
  if (node.type === "MemberExpression") return node.computed ? null : rootIdentifier(node.object);
  return node.type === "Identifier" ? node : null;
}

/** The expression that made this value; what `vi.hoisted` returns is followed no further. */
function originOf(source: SourceCode, expression: Node): Node | null {
  const node = unwrapExpression(expression);
  if (node.type === "Identifier") {
    const definition = findVariable(source.getScope(node), node.name)?.defs[0]?.node;
    return definition?.type === "VariableDeclarator" && definition.init !== null ? unwrapExpression(definition.init) : null;
  }
  const object = node.type === "MemberExpression" ? originOf(source, node.object) : null;
  if (object?.type !== "ObjectExpression") return object;
  const property = object.properties.find((candidate) => getPropertyName(candidate) === getPropertyName(node));
  return property?.type === "Property" ? unwrapExpression(property.value) : null;
}

/** Whether running this code could call a mock: any call that is not known to only set up or reset. */
function mayCallMock(source: SourceCode, node: Node): boolean {
  if (isFunction(node)) return false;
  if (node.type === "AwaitExpression" || node.type === "NewExpression" || node.type === "TaggedTemplateExpression" || node.type === "ImportExpression" || (node.type === "CallExpression" && !isSetupCall(source, node))) return true;
  return forEachAstChild(node, source.visitorKeys, (child) => mayCallMock(source, child));
}

function isSetupCall(source: SourceCode, call: ESTree.CallExpression): boolean {
  const method = testVitestMockMethod(source, call);
  if (method !== null) return SILENT_VI_METHODS.has(method);
  const callee = unwrapExpression(call.callee);
  return callee.type === "MemberExpression" && MOCK_SETUP_METHOD.test(getPropertyName(callee) ?? "");
}

/** The nodes to remove for these clears; null when the code around them needs a person. */
function removals(source: SourceCode, hook: Hook, clears: readonly Node[]): readonly Node[] | null {
  const hookStatement = hook.call.parent;
  const owner = hookStatement.parent;
  // Without braces, `if (condition) beforeEach(...)` would take the next statement as its body.
  if (hookStatement.type !== "ExpressionStatement" || owner?.type !== "Program" && owner?.type !== "BlockStatement" ||
    hook.call.arguments.length > 1) return null;
  const removed = clears.length === hook.statements?.length ? [hookStatement] : clears;
  return removed.some((node) => touchesComment(source, removalEdit(source, node))) ? null : removed;
}

function removalFix(source: SourceCode, removed: readonly Node[]): FixFn | null {
  const imports = unusedImportEdits(source, removed);
  if (imports === null || removed.some((node) => joinsNeighbours(source, node, removed))) return null;
  const edits = [...imports, ...removed.map((node) => removalEdit(source, node))];
  return (fixer) => edits.map(({ start, end, text }) => fixer.replaceTextRange([start, end], text));
}

/** A comment inside, on the line above or behind it on the same line would lose its subject. */
function touchesComment(source: SourceCode, { start, end }: SourceEdit): boolean {
  const newline = source.text.indexOf("\n", end - 1);
  return source.getAllComments().some(({ range }) => range[1] >= start - 2 && range[0] <= (newline === -1 ? source.text.length : newline));
}

/** Without its semicolon, the statement in front would run on into the one behind. */
function joinsNeighbours(source: SourceCode, node: Node, removed: readonly Node[]): boolean {
  const isKept = ({ range }: { readonly range: readonly [number, number] }) =>
    !removed.some((other) => range[0] >= other.range[0] && range[1] <= other.range[1]);
  const next = source.getTokenAfter(node, isKept);
  const previous = source.getTokenBefore(node, isKept);
  return next !== null && previous !== null && previous.value !== ";" && CONTINUES_A_STATEMENT.test(next.value);
}

/** The statement with its indentation and line break when it stands alone, and one of two blank lines around it. */
function removalEdit(source: SourceCode, node: Node): SourceEdit {
  const { text } = source;
  let [start, end] = node.range;
  while (start > 0 && (text[start - 1] === " " || text[start - 1] === "\t")) start -= 1;
  const lineEnd = /^[ \t]*(?:\r?\n|$)/u.exec(text.slice(end));
  if (lineEnd === null || start > 0 && text[start - 1] !== "\n") return { start: node.range[0], end: node.range[1], text: "" };
  end += lineEnd[0].length;
  if (/(?:^|\n)[ \t]*\r?\n$/u.test(text.slice(0, start))) end += /^[ \t]*\r?\n/u.exec(text.slice(end))?.[0].length ?? 0;
  return { start, end, text: "" };
}

/** Drop Vitest imports that only the removed code used; null when that needs a person. */
function unusedImportEdits(source: SourceCode, removed: readonly Node[]): readonly SourceEdit[] | null {
  const edits: SourceEdit[] = [];
  for (const statement of source.ast.body) {
    if (statement.type !== "ImportDeclaration" || statement.source.value !== "vitest") continue;
    const kept = statement.specifiers.filter((specifier) => !onlyUsedIn(source, specifier, removed));
    if (kept.length === statement.specifiers.length) continue;
    if (statement.specifiers.some((specifier) => specifier.type !== "ImportSpecifier") || source.getCommentsInside(statement).length > 0) return null;
    const open = source.getFirstToken(statement, (token) => token.value === "{");
    const close = source.getLastToken(statement, (token) => token.value === "}");
    if (open === null || close === null) return null;
    const edit = kept.length === 0
      ? removalEdit(source, statement)
      : { start: open.range[0], end: close.range[1], text: `{ ${kept.map((specifier) => source.getText(specifier)).join(", ")} }` };
    if (kept.length === 0 && (touchesComment(source, edit) || !hasOtherModuleSyntax(source, statement))) return null;
    edits.push(edit);
  }
  return edits;
}

/** A file without any import or export is a script, not a module. */
function hasOtherModuleSyntax(source: SourceCode, statement: ESTree.ImportDeclaration): boolean {
  return source.ast.body.some((other) => other !== statement && /^(?:Import|Export)/u.test(other.type) &&
    !(other.type === "ImportDeclaration" && other.source.value === "vitest"));
}

function onlyUsedIn(source: SourceCode, specifier: ESTree.ImportDeclarationSpecifier, removed: readonly Node[]): boolean {
  const references = findVariable(source.getScope(specifier), specifier.local.name)?.references ?? [];
  return references.length > 0 && references.every(({ identifier }) =>
    removed.some((node) => identifier.range[0] >= node.range[0] && identifier.range[1] <= node.range[1]));
}
