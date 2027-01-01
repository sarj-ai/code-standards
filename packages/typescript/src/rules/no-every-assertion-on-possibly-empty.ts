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
  "all", "entries", "keys", "map", "reverse", "slice", "sort", "toReversed", "toSorted", "values", "with",
]);
const KEEPING_STATICS: ReadonlySet<string> = new Set([
  "Array.from", "Object.entries", "Object.keys", "Object.values", "Promise.all", "Promise.allSettled",
]);
const KEEPING_COLLECTIONS: ReadonlySet<string> = new Set(["Map", "Set"]);
/** Testing Library throws when these find nothing. */
const THROWS_WHEN_EMPTY = /^(?:get|find)AllBy[A-Z]/u;
const WEAK_MATCHERS: ReadonlySet<string> = new Set(["toBeDefined", "toBeFalsy", "toBeHidden", "toBeNull", "toBeUndefined"]);
const COUNTED_EXPECT: ReadonlySet<string> = new Set(["expect.assertions", "expect.hasAssertions"]);
const SUITE_NAMES: ReadonlySet<string> = new Set(["describe", "suite"]);
const BOUND_MATCHER = /^toBe(?:Greater|Less)Than/u;
const NEGATIVE_ASSERT = /^(?:doesNot|ifError|not)/u;
const FILLING_METHODS: ReadonlySet<string> = new Set(["add", "push", "set", "unshift"]);
const SIZE_PROPERTIES: ReadonlySet<string> = new Set(["at", "length", "size"]);
const CONSTANT_NAME = /^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$/u;
const CANDIDATE = /\bevery\b|\bof\b/u;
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
 * Null for tables of cases, as in `it.each` or a loop that defines tests, where an empty list can be right for some of them.
 */
function enclosingTest(node: Node, source: SourceCode): TestFunction | null {
  let test: TestFunction | null = null;
  for (let current = parentOf(node); current !== null; current = parentOf(current)) {
    if (test !== null && current.type === "ForOfStatement") return null;
    if (!isFunction(current)) continue;
    const callee = directArgumentCall(current)?.callee;
    const root = callee === undefined ? null : rootIdentifier(callee);
    if (callee === undefined || root === null) continue;
    const name = runtimeTestFrameworkName(source, root, "test") ?? vitestFixtureTestName(source, root);
    const isTable = callee.type === "CallExpression" || callee.type === "TaggedTemplateExpression";
    if (isTable && SUITE_NAMES.has(root.name)) return null;
    if (name !== "test" && name !== "it") continue;
    if (isTable) return null;
    test = current;
  }
  return test;
}

function isOutermostLoop(loop: ESTree.ForOfStatement, test: TestFunction): boolean {
  for (let current = parentOf(loop); current !== null && current !== test; current = parentOf(current)) if (current.type === "ForOfStatement") return false;
  return true;
}

function ownNodes(root: Node, source: SourceCode): readonly Node[] {
  const nodes: Node[] = [];
  const collect = (node: Node): void => {
    nodes.push(node);
    forEachAstChild(node, source.visitorKeys, (child) => { if (!isFunction(child)) collect(child); });
  };
  collect(root);
  return nodes;
}

function namesFromElement(loop: ESTree.ForOfStatement, nodes: readonly Node[], source: SourceCode): ReadonlySet<string> {
  const names = new Set(source.getDeclaredVariables(loop.left).map((variable) => variable.name));
  for (const node of nodes) {
    const [declaration, value] = node.type === "ForOfStatement" ? [node.left, node.right] : node.type === "VariableDeclarator" ? [node, node.init] : [node, null];
    if (value === null || !mentionsName(value, names, source)) continue;
    for (const variable of source.getDeclaredVariables(declaration)) names.add(variable.name);
  }
  return names;
}

function mentionsName(node: Node, names: ReadonlySet<string>, source: SourceCode): boolean {
  if (node.type === "Identifier") return names.has(node.name);
  if (node.type === "MemberExpression" && !node.computed) return mentionsName(node.object, names, source);
  if (node.type === "Property" && !node.computed) return mentionsName(node.value, names, source);
  let found = false;
  forEachAstChild(node, source.visitorKeys, (child) => { found ||= mentionsName(child, names, source); });
  return found;
}

function assertsWhatElementIs(node: Node, element: ReadonlySet<string>, source: SourceCode): boolean {
  if (node.type !== "CallExpression" || node.arguments[0] === undefined || !mentionsName(node.arguments[0], element, source)) return false;
  const method = nodeAssertion(node, source);
  if (method === "ok") return saysWhatElementsAre(node.arguments[0]);
  if (method !== null) return !NEGATIVE_ASSERT.test(method) && !rulesOut(node.arguments[1]);
  const expected = expectation(node, source);
  if (expected === null || expected.negated || WEAK_MATCHERS.has(expected.matcher) || BOUND_MATCHER.test(expected.matcher)) return false;
  return expected.matcher === "toBeTruthy" || isTrue(expected.expected) ? saysWhatElementsAre(node.arguments[0]) : !rulesOut(expected.expected) && !expectsNothing(expected);
}

function expectsNothing({ matcher, expected }: Expectation): boolean {
  return expected?.type === "ArrayExpression" && expected.elements.length === 0 ||
    (matcher === "toHaveLength" || matcher === "toHaveCount") && expected?.type === "Literal" && expected.value === 0;
}

function rulesOut(expected: Node | undefined): boolean {
  return expected !== undefined && (isAbsent(expected) || expected.type === "Literal" && expected.value === false);
}

function collectedNames(nodes: readonly Node[]): readonly Node[] {
  return nodes.flatMap((node) => {
    if (node.type === "AssignmentExpression") return rootIdentifier(node.left) ?? [];
    if (node.type === "UpdateExpression") return rootIdentifier(node.argument) ?? [];
    return node.type === "CallExpression" && node.callee.type === "MemberExpression" && FILLING_METHODS.has(getPropertyName(node.callee) ?? "")
      ? rootIdentifier(node.callee.object) ?? [] : [];
  });
}

/** One spelling for `a?.b`, `a!.b` and a chain broken over lines. */
function spelling(node: Node, source: SourceCode): string {
  return source.getText(unwrapExpression(node)).replaceAll(/\s|!(?=[.[])|\?\.(?=\[)|\?(?=\.)/gu, "");
}

function listSources(list: Node, source: SourceCode): readonly Node[] {
  const sources = new Set([unwrapExpression(list)]);
  for (const node of sources) for (const item of elementSources(node, source)) if (item !== null) sources.add(unwrapExpression(item));
  return [...sources];
}

/** The expressions `node` takes its elements from, one step back. */
function elementSources(node: Node, source: SourceCode): readonly (Node | null)[] {
  switch (node.type) {
    case "ArrayExpression":
      return node.elements.map((element) => element?.type === "SpreadElement" ? element.argument : null);
    case "AwaitExpression":
      return [node.argument];
    case "Identifier":
      return [localValue(source, node)];
    case "NewExpression":
      return KEEPING_COLLECTIONS.has(source.getText(node.callee)) ? node.arguments.slice(0, 1) : [];
    case "CallExpression": {
      if (node.callee.type === "Identifier") return [onlyReturn(localValue(source, node.callee), source)];
      if (node.callee.type !== "MemberExpression") return [];
      if (getPropertyName(node.callee) === "concat") return [node.callee.object, ...node.arguments];
      if (KEEPING_STATICS.has(source.getText(node.callee))) return node.arguments.slice(0, 1);
      return KEEPING_METHODS.has(getPropertyName(node.callee) ?? "") ? [node.callee.object] : [];
    }
    default:
      return [];
  }
}

function onlyReturn(helper: Node | null, source: SourceCode): Node | null {
  if (helper === null || !isFunction(helper) || helper.body === null) return null;
  if (helper.body.type !== "BlockStatement") return helper.body;
  const [only, ...others] = ownNodes(helper.body, source).filter((node) => node.type === "ReturnStatement");
  return others.length === 0 ? only?.argument ?? null : null;
}

function alwaysHasElements(node: Node, source: SourceCode, known = new Map<Node, boolean>()): boolean {
  switch (node.type) {
    case "ArrayExpression":
      return node.elements.some((element) => element !== null && element.type !== "SpreadElement");
    case "ObjectExpression":
      return node.properties.some((property) => property.type === "Property" &&
        (getPropertyName(property) !== "length" || property.value.type !== "Literal" || property.value.value !== 0));
    case "Identifier":
      return CONSTANT_NAME.test(node.name);
    case "MemberExpression":
      return isConstantMember(node, source);
    case "Literal":
      return typeof node.value === "string" && node.value !== "";
    case "ConditionalExpression": {
      const answer = known.get(node);
      if (answer !== undefined) return answer;
      known.set(node, false);
      const holds = [node.consequent, node.alternate].every((branch) => listSources(branch, source).some((item) => alwaysHasElements(item, source, known)));
      known.set(node, holds);
      return holds;
    }
    case "CallExpression": {
      const callee = unwrapExpression(node.callee);
      const name = callee.type === "Identifier" ? callee.name : getPropertyName(callee);
      return name === "split" || name !== null && THROWS_WHEN_EMPTY.test(name);
    }
    default:
      return false;
  }
}

function isConstantMember(node: ESTree.MemberExpression, source: SourceCode): boolean {
  const root = rootIdentifier(node);
  if (root === null || !CONSTANT_NAME.test(root.name)) return false;
  const value = localValue(source, root);
  return value === null || !["AwaitExpression", "CallExpression", "NewExpression"].includes(unwrapExpression(value).type);
}

/** Whether anything in the test, apart from the claim itself, depends on the list having elements. */
function showsElements(test: TestFunction, sources: readonly Node[], claim: Node, source: SourceCode): boolean {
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
  const filled = test.body === null ? [] : ownNodes(test.body, source);
  if (filled.some((node) => node.type === "CallExpression" && node.callee.type === "MemberExpression" &&
    FILLING_METHODS.has(getPropertyName(node.callee) ?? "") && reads(node.callee.object))) return true;
  const proves = (node: Node): boolean => {
    if (node === claim) return false;
    if (node.type === "MemberExpression" && reads(node.object) && (node.computed || SIZE_PROPERTIES.has(getPropertyName(node) ?? "")) ||
      node.type === "IfStatement" && mentions(node.test) ||
      node.type === "AssignmentExpression" && reads(node.left) && listSources(node.right, source).some((item) => alwaysHasElements(item, source)) ||
      node.type === "CallExpression" && COUNTED_EXPECT.has(source.getText(node.callee)) ||
      node.type === "CallExpression" && isPositiveAssertion(node, source) && assertionOperands(node, source).some(mentions)) return true;
    let found = false;
    forEachAstChild(node, source.visitorKeys, (child) => { found ||= proves(child); });
    return found;
  };
  return proves(test);
}

function isEvery(node: Node): boolean {
  return node.type === "CallExpression" && node.callee.type === "MemberExpression" && getPropertyName(node.callee) === "every";
}

function assertionOperands(call: Call, source: SourceCode): readonly Node[] {
  const expected = expectation(call, source)?.expected;
  return expected === undefined ? call.arguments : [...call.arguments, expected];
}

function isPositiveAssertion(call: Call, source: SourceCode): boolean {
  const method = nodeAssertion(call, source);
  if (method !== null) return !method.startsWith("not") && !isPresenceCheck(method, call);
  const expected = expectation(call, source);
  return expected !== null && !PRESENCE_MATCHERS.has(expected.matcher) && expected.negated === expectsNothing(expected);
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
      emptyLoop: "This loop checks nothing when `{{list}}` is empty, so the test passes then; assert the length too, or compare the mapped values with the expected ones.",
    },
  },
  createOnce(context) {
    const preview = (node: Node): string => {
      const list = context.sourceCode.getText(node).replaceAll(/\s+/gu, " ");
      return list.length > PREVIEW_CHARS ? `${list.slice(0, PREVIEW_CHARS)}…` : list;
    };
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return CANDIDATE.test(context.sourceCode.text) && isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text) ? undefined : false;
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
        context.report({ node, messageId: "possiblyEmpty", data: { list: preview(node.callee.object) } });
      },
      ForOfStatement(node): void {
        const source = context.sourceCode;
        if (node.await) return;
        const nodes = ownNodes(node.body, source);
        const element = namesFromElement(node, nodes, source);
        if (!nodes.some((item) => assertsWhatElementIs(item, element, source))) return;
        const test = enclosingTest(node, source);
        if (test === null || !isOutermostLoop(node, test)) return;
        const sources = listSources(node.right, source);
        if (sources.some((item) => alwaysHasElements(item, source)) || showsElements(test, [...sources, ...collectedNames(nodes)], node, source)) return;
        context.report({ node: node.right, messageId: "emptyLoop", data: { list: preview(node.right) } });
      },
    };
  },
});
