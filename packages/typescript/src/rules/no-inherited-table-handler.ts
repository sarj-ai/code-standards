/**
 * @fileoverview no-inherited-table-handler — keep a lookup by an open string from running a function of `Object.prototype`.
 *
 * Syntax drops the reads that do not use the value as a function, and those whose key is checked or comes from a record
 * of the program. Types then tell whether the key is an open string and the value a function.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { contains, isFunction, outerExpression, parentOf, unconditionallyTerminates, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { type NativeTypes, nativeTypes, unionMembers } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isScriptFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { enclosingFunction, localValue } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { tsrsServices } from "../utils/tsrs-services.js";

const NAME = "no-inherited-table-handler";
/** Calls that only compare or test their argument. */
const COMPARING_CALL = /^Boolean$|\.(?:has|includes|indexOf)$/u;
/** Names of objects that hold what a caller sent, such as `body`, `ctx.body` and `toolInput`. */
const REQUEST_DATA = /(?:args|body|input|params|payload|query|req|request)\b/iu;
/** Methods that give their callback the entries of a collection. */
const ENTRY_METHOD = /^(?:every|filter|find|findLast|flatMap|forEach|map|reduce|some)$/u;

/** The first place that calls the value, returns it or passes it on. */
function handlerUse(node: Node, source: SourceCode, seen = new Set<Node>()): Node | null {
  const value = outerExpression(node);
  const parent = parentOf(value);
  switch (parent?.type) {
    case "CallExpression":
      return COMPARING_CALL.test(source.getText(parent.callee)) ? null : value;
    case "ArrowFunctionExpression":
    case "JSXExpressionContainer":
    case "Property":
    case "ReturnStatement":
      return value;
    case "MemberExpression":
      return /^(?:apply|bind|call)$/u.test(getPropertyName(parent) ?? "") ? value : null;
    case "AwaitExpression":
    case "ChainExpression":
      return handlerUse(parent, source, seen);
    case "LogicalExpression":
      return parent.operator === "&&" && parent.left === value ? null : handlerUse(parent, source, seen);
    case "ConditionalExpression":
      return parent.test === value ? null : handlerUse(parent, source, seen);
    case "VariableDeclarator":
      // `const { length } = TABLE[key]` holds a field of the value.
      if (parent.id.type !== "Identifier") return null;
      return referencesTo(parent, seen, source).map((read) => handlerUse(read, source, seen)).find((use) => use !== null) ?? null;
    default:
      return null;
  }
}

/** The references to a variable, or none the second time: `var handler = handler || TABLE[key]` reads itself. */
function referencesTo(declarator: ESTree.VariableDeclarator, seen: Set<Node>, source: SourceCode): readonly Node[] {
  if (seen.has(declarator)) return [];
  seen.add(declarator);
  return source.getDeclaredVariables(declarator).flatMap(({ references }) => references.map(({ identifier }) => identifier));
}

/** Whether a condition on the value, or on a variable that holds it, decides if the read or the use is reached. */
function decides(node: Node, [read, use]: readonly [Node, Node], source: SourceCode, seen = new Set<Node>()): boolean {
  const parent = parentOf(node);
  if (parent === null) return false;
  const surrounds = contains(parent, read) || contains(parent, use);
  switch (parent.type) {
    case "VariableDeclarator":
      return referencesTo(parent, seen, source).some((variable) => decides(variable, [read, use], source, seen));
    case "IfStatement":
      return surrounds || unconditionallyTerminates(parent.consequent) || parent.alternate !== null && unconditionallyTerminates(parent.alternate);
    case "ConditionalExpression":
    case "LogicalExpression":
      return surrounds || decides(parent, [read, use], source, seen);
    default:
      return !parent.type.endsWith("Statement") && decides(parent, [read, use], source, seen);
  }
}

/** Whether a call about the key decides if the value is used: `Object.hasOwn(TABLE, key)`, `NAMES.has(key)`, `isVerb(key)`. */
function isChecked(read: ESTree.MemberExpression, use: Node, calls: readonly ESTree.CallExpression[], source: SourceCode): boolean {
  const [key, table] = [read.property, read.object].map((node) => source.getText(unwrapExpression(node)));
  return calls.some((call) => {
    const owner = enclosingFunction(call);
    const texts = call.arguments.map((argument) => source.getText(unwrapExpression(argument)));
    // `tokenFor(store, key)` is mostly about something else, so a plain function must take the key first, or the table too.
    const isAboutKey = call.callee.type === "Identifier" && !texts.includes(table ?? "") ? texts[0] === key : texts.includes(key ?? "");
    return call.range[1] <= Math.max(read.range[0], use.range[0]) && owner !== null && contains(owner, read) &&
      isAboutKey && decides(call, [read, use], source);
  });
}

/** Whether `TABLE[key] = ...` comes before the read in the same function, as in a cache. */
function isWritten(read: ESTree.MemberExpression, reads: readonly ESTree.MemberExpression[], source: SourceCode): boolean {
  return reads.some((write) => write.parent.type === "AssignmentExpression" && write.parent.left === write &&
    write.range[0] < read.range[0] && contains(enclosingFunction(write) ?? write, read) && source.getText(write) === source.getText(read));
}

/** Whether the key starts with `/`, has fixed text, or is a field or an entry of something not named as request data. */
function isOwnKey(key: Node, source: SourceCode): boolean {
  const name = unwrapChain(key);
  const value = unwrapChain(name.type === "Identifier" ? localValue(source, name) ?? name : name);
  // The type of `${kind}:${id}` is only a template between the brackets, not in a variable.
  if (value.type === "TemplateLiteral") return value.quasis.some((quasi) => quasi.value.raw !== "");
  if ((value.type === "Identifier" ? value.name : getPropertyName(value)) === "pathname") return true;
  const origin = value.type === "Identifier" ? collectionOf(value, source) : value.type === "MemberExpression" && !value.computed ? value.object : null;
  return origin !== null && !REQUEST_DATA.test(source.getText(origin));
}

/** The collection that a loop variable or the parameter of a callback takes its value from. */
function collectionOf(key: Identifier, source: SourceCode): Node | null {
  const definition = findVariable(source.getScope(key), key.name)?.defs[0]?.node;
  if (definition?.type === "VariableDeclarator") {
    const loop = parentOf(definition.parent);
    return loop?.type === "ForOfStatement" || loop?.type === "ForInStatement" ? loop.right : null;
  }
  const call = definition !== undefined && isFunction(definition) ? parentOf(definition) : null;
  const callee = call?.type === "CallExpression" ? call.callee : null;
  return callee?.type === "MemberExpression" && ENTRY_METHOD.test(getPropertyName(callee) ?? "") ? callee.object : null;
}

function findsInheritedFunction(read: ESTree.MemberExpression, native: NativeTypes): boolean {
  const { checker, sync } = native;
  const [key, value] = [read.property, read].map((node) => native.outerNode(node));
  return key !== undefined && value !== undefined && checker.getTypeAtLocation(key).flags === sync.TypeFlags.String &&
    unionMembers(checker.getTypeAtLocation(value)).some((type) => checker.getSignaturesOfType(type, sync.SignatureKind.Call).length > 0);
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Do not run a handler that an open string finds in a plain object without an own-key check.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      inherited:
        "`{{read}}` also finds the functions that every object inherits: for the key \"constructor\" or \"toString\" it is not `undefined`, and the wrong function runs instead of the answer for an unknown key. " +
        "Read it with `Object.hasOwn({{table}}, {{key}}) ? {{read}} : undefined`. Or make the table a `Map`, then replace `Object.keys({{table}})` by `[...{{table}}.keys()]`.",
    },
  },
  createOnce(context) {
    let reads: ESTree.MemberExpression[] = [];
    let calls: ESTree.CallExpression[] = [];
    return {
      before() {
        const path = { filename: context.filename, cwd: context.cwd };
        reads = [];
        calls = [];
        return !isTestFile(path) && !isStoryFile(path) && !isScriptFile(path) && !isGeneratedFile(path, context.sourceCode.text);
      },
      CallExpression(node) {
        calls.push(node);
      },
      MemberExpression(node) {
        // The first two conditions only save requests for types. At module level the key comes from the program, not from a request.
        if (node.computed && node.property.type !== "Literal" && enclosingFunction(node) !== null) reads.push(node);
      },
      "Program:exit"() {
        const source = context.sourceCode;
        const candidates = reads.filter((read) => {
          const use = handlerUse(read, source);
          return use !== null && !isOwnKey(read.property, source) && !isWritten(read, reads, source) && !isChecked(read, use, calls, source);
        });
        if (candidates.length === 0) return;
        const found = tsrsServices(context)?.run((file) => candidates.filter((read) => findsInheritedFunction(read, nativeTypes(file)))) ?? [];
        for (const node of found) {
          const [read, table, key] = [node, node.object, node.property].map((part) => source.getText(part).replaceAll(/\s+/gu, " "));
          context.report({ node, messageId: "inherited", data: { read, table, key } });
        }
      },
    };
  },
});
