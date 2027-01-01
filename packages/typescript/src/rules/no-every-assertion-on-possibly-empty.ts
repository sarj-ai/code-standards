/**
 * @fileoverview no-every-assertion-on-possibly-empty — `[].every(...)` is true, so such an assertion passes when nothing was checked.
 *
 * Examples: https://github.com/sarj-ai/code-standards/blob/main/packages/typescript/tests/rules/no-every-assertion-on-possibly-empty.test.ts
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { directArgumentCall, forEachAstChild, isFunction, outerExpression, parentOf, rootIdentifier, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { localValue } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";
import { runtimeTestFrameworkName, vitestFixtureTestName } from "../utils/test-mock-provenance.js";

const NAME = "no-every-assertion-on-possibly-empty";

const EQUALITY_MATCHERS: ReadonlySet<string> = new Set(["toBe", "toEqual", "toStrictEqual"]);
const EQUALITY_ASSERTS: ReadonlySet<string> = new Set(["deepEqual", "deepStrictEqual", "equal", "strictEqual"]);
/** Matchers that an empty list passes too. */
const PRESENCE_MATCHERS: ReadonlySet<string> = new Set(["toBeDefined", "toBeTruthy"]);
/** Methods whose result has elements when the list they start from has enough of them. */
const KEEPING_METHODS: ReadonlySet<string> = new Set([
  "entries", "keys", "map", "reverse", "slice", "sort", "toReversed", "toSorted", "values", "with",
]);
const KEEPING_STATICS: ReadonlySet<string> = new Set([
  "Array.from", "Object.entries", "Object.keys", "Object.values", "Promise.all", "Promise.allSettled",
]);
/** Testing Library throws when these find nothing. */
const THROWS_WHEN_EMPTY = /^(?:get|find)AllBy[A-Z]/u;
const SIZE_PROPERTIES: ReadonlySet<string> = new Set(["at", "length", "size"]);
const CONSTANT_NAME = /^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$/u;
const PREVIEW_CHARS = 60;

type Call = ESTree.CallExpression;
type TestFunction = ESTree.ArrowFunctionExpression | ESTree.Function;

/** `assert`, `assert.equal` and the like: the method, `ok` for a bare call, else null. */
function nodeAssertion(call: Call, source: SourceCode): string | null {
  const callee = unwrapExpression(call.callee);
  const owner = callee.type === "MemberExpression" ? rootIdentifier(callee) : callee;
  if (owner?.type !== "Identifier" || runtimeTestFrameworkName(source, owner, "assertion") !== "assert") return null;
  return callee.type === "MemberExpression" ? getPropertyName(callee) : owner.name === "assert" ? "ok" : owner.name;
}

interface Expectation {
  readonly matcher: string;
  readonly negated: boolean;
  readonly expected: Node | undefined;
}

/** The matcher applied to an `expect(...)` call, skipping `resolves` and `rejects`. */
function expectation(call: Call, source: SourceCode): Expectation | null {
  const callee = unwrapExpression(call.callee);
  const root = callee.type === "MemberExpression" ? rootIdentifier(callee) : callee;
  if (root?.type !== "Identifier" || runtimeTestFrameworkName(source, root, "assertion") !== "expect") return null;
  let negated = false;
  for (let member = parentOf(outerExpression(call)); member?.type === "MemberExpression"; member = parentOf(outerExpression(member))) {
    const matcher = getPropertyName(member);
    const applied = parentOf(outerExpression(member));
    if (matcher === null) return null;
    if (applied?.type === "CallExpression") return { matcher, negated, expected: applied.arguments[0] };
    negated ||= matcher === "not";
  }
  return null;
}

/** Whether the test fails unless `every` answered true. */
function assertsTrue(every: Call, source: SourceCode): boolean {
  const call = directArgumentCall(every);
  if (call === null || unwrapExpression(call.arguments[0] ?? call) !== every) return false;
  const method = nodeAssertion(call, source);
  if (method !== null) return method === "ok" || EQUALITY_ASSERTS.has(method) && isTrue(call.arguments[1]);
  const expected = expectation(call, source);
  return expected !== null && !expected.negated &&
    (expected.matcher === "toBeTruthy" || EQUALITY_MATCHERS.has(expected.matcher) && isTrue(expected.expected));
}

function isTrue(node: Node | undefined): boolean {
  return node?.type === "Literal" && node.value === true;
}

/** The expression an inline callback returns, else null. */
function returnedExpression(callback: Node | undefined): Node | null {
  if (callback === undefined || !isFunction(callback) || callback.body === null) return null;
  if (callback.body.type !== "BlockStatement") return callback.body;
  const [only, ...others] = callback.body.body;
  return only?.type === "ReturnStatement" && others.length === 0 ? only.argument : null;
}

/** Whether a condition says what each element is. One that only rules something out is right for an empty list too. */
function saysWhatElementsAre(condition: Node): boolean {
  const node = unwrapExpression(condition);
  switch (node.type) {
    case "CallExpression":
    case "ChainExpression":
    case "Identifier":
    case "MemberExpression":
      return true;
    case "BinaryExpression":
      return (node.operator === "===" || node.operator === "==") && !isAbsent(node.left) && !isAbsent(node.right);
    case "LogicalExpression":
      return node.operator === "&&" ? saysWhatElementsAre(node.left) || saysWhatElementsAre(node.right)
        : saysWhatElementsAre(node.left) && saysWhatElementsAre(node.right);
    default:
      return false;
  }
}

function isAbsent(node: Node): boolean {
  return node.type === "Literal" && node.value === null && node.raw === "null" || node.type === "Identifier" && node.name === "undefined";
}

/**
 * The outermost test callback around an assertion, so that evidence of a parent test counts for its steps.
 * Null for the cases of `it.each`, where an empty list can be right for some of them.
 */
function enclosingTest(node: Node, source: SourceCode): TestFunction | null {
  let test: TestFunction | null = null;
  for (let current = parentOf(node); current !== null; current = parentOf(current)) {
    if (!isFunction(current)) continue;
    const callee = directArgumentCall(current)?.callee;
    const root = callee === undefined ? null : rootIdentifier(callee);
    if (callee === undefined || root === null) continue;
    const name = runtimeTestFrameworkName(source, root, "test") ?? vitestFixtureTestName(source, root);
    if (name !== "test" && name !== "it") continue;
    if (callee.type === "CallExpression" || callee.type === "TaggedTemplateExpression") return null;
    test = current;
  }
  return test;
}

/** One spelling for `a?.b`, `a!.b` and a chain broken over lines. */
function spelling(node: Node, source: SourceCode): string {
  return source.getText(unwrapExpression(node)).replaceAll(/\s|!(?=[.[])|\?\.(?=\[)|\?(?=\.)/gu, "");
}

function listSources(list: Node, source: SourceCode): readonly Node[] {
  const sources: Node[] = [];
  for (let node: Node | null = unwrapExpression(list); node !== null && !sources.includes(node); node = elementSource(node, source)) {
    sources.push(node);
  }
  return sources;
}

/** The expression `node` takes its elements from, one step back. */
function elementSource(node: Node, source: SourceCode): Node | null {
  if (node.type === "AwaitExpression") return unwrapExpression(node.argument);
  if (node.type === "Identifier") return localValue(source, node);
  if (node.type !== "CallExpression" || node.callee.type !== "MemberExpression") return null;
  const method = getPropertyName(node.callee);
  const argument = node.arguments[0];
  if (KEEPING_STATICS.has(source.getText(node.callee))) return argument === undefined ? null : unwrapExpression(argument);
  return method !== null && KEEPING_METHODS.has(method) ? unwrapExpression(node.callee.object) : null;
}

function alwaysHasElements(node: Node, source: SourceCode): boolean {
  switch (node.type) {
    case "ArrayExpression":
      return node.elements.some((element) => element !== null && (element.type !== "SpreadElement" ||
        listSources(element.argument, source).some((item) => alwaysHasElements(item, source))));
    case "ObjectExpression":
      return node.properties.some((property) => property.type === "Property" &&
        (getPropertyName(property) !== "length" || property.value.type !== "Literal" || property.value.value !== 0));
    case "Identifier":
      return CONSTANT_NAME.test(node.name);
    case "CallExpression": {
      const callee = unwrapExpression(node.callee);
      const name = callee.type === "Identifier" ? callee.name : getPropertyName(callee);
      return name !== null && THROWS_WHEN_EMPTY.test(name);
    }
    default:
      return false;
  }
}

/** Whether anything in the test, apart from `every` itself, depends on the list having elements. */
function showsElements(test: TestFunction, sources: readonly Node[], every: Call, source: SourceCode): boolean {
  const lists = new Set(sources.map((node) => spelling(node, source)));
  const reads = (node: Node): boolean => lists.has(spelling(node, source));
  const mentions = (node: Node): boolean => {
    if (isEvery(node)) return false;
    if ((node.type === "Identifier" || node.type === "MemberExpression" || node.type === "CallExpression") && reads(node)) return true;
    let found = false;
    forEachAstChild(node, source.visitorKeys, (child) => { found ||= mentions(child); });
    return found;
  };
  for (const list of [...lists]) {
    if (list.endsWith(".mock.calls")) lists.add(list.slice(0, -".mock.calls".length));
    // node-postgres counts `rows` in `rowCount`.
    if (list.endsWith(".rows")) lists.add(`${list.slice(0, -".rows".length)}.rowCount`);
  }
  const collectDerived = (node: Node): void => {
    if (node.type === "VariableDeclarator" && node.init !== null && !isFunction(unwrapExpression(node.init)) && mentions(node.init)) {
      for (const variable of source.getDeclaredVariables(node)) lists.add(variable.name);
    }
    forEachAstChild(node, source.visitorKeys, collectDerived);
  };
  collectDerived(test);
  const proves = (node: Node): boolean => {
    if (node === every) return false;
    if (node.type === "MemberExpression" && reads(node.object) && (node.computed || SIZE_PROPERTIES.has(getPropertyName(node) ?? "")) ||
      node.type === "IfStatement" && mentions(node.test) ||
      node.type === "CallExpression" && isPositiveAssertion(node, source) && node.arguments.some((argument) => mentions(argument))) return true;
    let found = false;
    forEachAstChild(node, source.visitorKeys, (child) => { found ||= proves(child); });
    return found;
  };
  return proves(test);
}

function isEvery(node: Node): boolean {
  return node.type === "CallExpression" && node.callee.type === "MemberExpression" && getPropertyName(node.callee) === "every";
}

function isPositiveAssertion(call: Call, source: SourceCode): boolean {
  const method = nodeAssertion(call, source);
  if (method !== null) return !method.startsWith("not") && !isPresenceCheck(method, call);
  const expected = expectation(call, source);
  return expected !== null && !expected.negated && !PRESENCE_MATCHERS.has(expected.matcher);
}

/** `assert.ok(rows)` and `assert.ok(!rows.includes(x))` also pass for an empty list. */
function isPresenceCheck(method: string, call: Call): boolean {
  const value = unwrapExpression(call.arguments[0] ?? call);
  return method === "ok" && (value.type === "Identifier" || value.type === "MemberExpression" || value.type === "UnaryExpression");
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Prove that a list has elements before a test asserts something about every element.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      possiblyEmpty: "`every` is also true when `{{list}}` is empty, so this passes without checking anything; assert the length too, or compare the mapped values with the expected ones.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return context.sourceCode.text.includes("every") && isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text) ? undefined : false;
      },
      CallExpression(node: Call): void {
        if (!isEvery(node) || node.callee.type !== "MemberExpression") return;
        const source = context.sourceCode;
        const condition = returnedExpression(node.arguments[0]);
        if (condition === null || !saysWhatElementsAre(condition) || !assertsTrue(node, source)) return;
        const test = enclosingTest(node, source);
        if (test === null) return;
        const sources = listSources(node.callee.object, source);
        if (sources.some((item) => alwaysHasElements(item, source)) || showsElements(test, sources, node, source)) return;
        const list = source.getText(node.callee.object).replaceAll(/\s+/gu, " ");
        context.report({ node, messageId: "possiblyEmpty", data: { list: list.length > PREVIEW_CHARS ? `${list.slice(0, PREVIEW_CHARS)}…` : list } });
      },
    };
  },
});
