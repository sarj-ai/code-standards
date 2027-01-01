/**
 * @fileoverview no-unguarded-origin-url-parse — Parse the `Origin` header without throwing on `null`.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { contains, isFunction, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, isUnshadowedGlobal, staticValue } from "../utils/static-string.js";
import { requestHeaderRead } from "./_request-header-read.js";

const NAME = "no-unguarded-origin-url-parse";
const ORIGIN_CHECK = /origin|csrf|cors|site/iu;

interface OriginValue {
  /** The request, or the Hono context that holds it. */
  readonly request: TsVariable;
  /** The constants that hold the header. */
  readonly constants: readonly TsVariable[];
}

function originValue(input: Node, source: SourceCode): OriginValue | null {
  const node = unwrapExpression(input);
  switch (node.type) {
    case "Identifier": {
      const initializer = stableConstInitializer(source, node);
      const origin = initializer === null ? null : originValue(initializer.value, source);
      return initializer === null || origin === null ? null : { ...origin, constants: [...origin.constants, initializer.variable] };
    }
    case "LogicalExpression":
      // The text "null" is truthy, so no fallback replaces it.
      return node.operator === "&&" ? null : originValue(node.left, source);
    case "CallExpression": {
      const read = requestHeaderRead(node, source);
      return read?.header === "origin" ? { request: read.request, constants: [] } : null;
    }
    default:
      return null;
  }
}

function mayBeChecked({ constants, request }: OriginValue, parse: Node, source: SourceCode): boolean {
  // Whether earlier code uses the header in a way that may already refuse the text "null".
  const declarations = constants.flatMap((constant) => constant.defs.map(({ node }) => node));
  const reads = request.references.flatMap(({ identifier }) => {
    const call = memberCall(identifier);
    return call !== null && requestHeaderRead(call, source)?.header === "origin" ? [call] : [];
  });
  if (request.references.some(({ identifier }) => identifier.range[0] < parse.range[0] && isGivenToOriginCheck(identifier))) return true;
  const mentions: readonly Node[] = [...reads, ...constants.flatMap(({ references }) => references.map(({ identifier }) => identifier))];
  return mentions.some((mention) => mention.range[0] < parse.range[0] &&
    !declarations.some((declaration) => contains(declaration, mention)) && !acceptsNullText(mention, source));
}

function isGivenToOriginCheck(request: Node): boolean {
  // Whether a helper named like an origin check gets the whole request, as in `isAllowedOrigin(c)`.
  let node = outerExpression(request);
  let parent = parentOf(node);
  while (parent?.type === "MemberExpression" && parent.object === node && /^(?:headers|raw|req)$/u.test(getPropertyName(parent) ?? "")) {
    node = outerExpression(parent);
    parent = parentOf(node);
  }
  if (parent?.type !== "CallExpression" || parent.callee === node) return false;
  const callee = unwrapExpression(parent.callee);
  const name = callee.type === "Identifier" ? callee.name : getPropertyName(callee);
  return name !== null && ORIGIN_CHECK.test(name);
}

function memberCall(root: Node): ESTree.CallExpression | null {
  let node = outerExpression(root);
  let parent = parentOf(node);
  while (parent?.type === "MemberExpression" && parent.object === node) {
    node = outerExpression(parent);
    parent = parentOf(node);
  }
  return parent?.type === "CallExpression" && parent.callee === node ? parent : null;
}

function acceptsNullText(mention: Node, source: SourceCode): boolean {
  // Whether this use treats the text "null" like a real origin, such as a test for a missing header.
  const node = outerExpression(mention);
  const parent = parentOf(node);
  switch (parent?.type) {
    case "UnaryExpression":
      return parent.operator === "!" || parent.operator === "typeof";
    case "LogicalExpression":
      return parent.operator === "&&" && parent.left === node;
    case "IfStatement":
    case "ConditionalExpression":
      return parent.test === node;
    case "BinaryExpression":
      return isMissing(parent.left === node ? parent.right : parent.left);
    case "CallExpression": {
      const callee = unwrapExpression(parent.callee);
      return callee.type === "Identifier" && callee.name === "Boolean";
    }
    case "NewExpression":
      return isUrlParse(parent, source) && !isCaught(parent, source);
    default:
      return false;
  }
}

function isMissing(input: Node): boolean {
  const node = unwrapExpression(input);
  const value = staticValue(node)?.value;
  return node.type === "Identifier" && node.name === "undefined" || value === null || value === "";
}

function isUrlParse(node: ESTree.NewExpression, source: SourceCode): boolean {
  // With a base, "null" is a relative path and does not throw.
  const callee = unwrapExpression(node.callee);
  return callee.type === "Identifier" && callee.name === "URL" && node.arguments.length === 1 && isUrlClass(callee, source);
}

function isUrlClass(callee: Extract<Node, { type: "Identifier" }>, source: SourceCode): boolean {
  if (isUnshadowedGlobal(source, callee)) return true;
  const definition = findVariable(source.getScope(callee), callee.name)?.defs[0];
  return definition?.type === "ImportBinding" && definition.parent?.type === "ImportDeclaration" &&
    /^(?:node:)?url$/u.test(definition.parent.source.value);
}

function isCaught(node: Node, source: SourceCode, seen: Set<TsVariable> = new Set()): boolean {
  // Whether an error thrown here is caught, by this function or by a caller in the same file.
  for (let child = node, parent = parentOf(node); parent !== null; child = parent, parent = parentOf(parent)) {
    if (parent.type === "TryStatement" && parent.handler !== null && parent.block === child ||
      parent.type === "MemberExpression" && parent.object === child && getPropertyName(parent) === "catch") return true;
    const binding = isFunction(parent) ? functionBinding(parent, source) : null;
    if (binding === null || seen.has(binding)) continue;
    seen.add(binding);
    if (binding.references.some(({ identifier, init }) => init !== true && isCaught(identifier, source, seen))) return true;
  }
  return false;
}

function functionBinding(callable: ESTree.Function | ESTree.ArrowFunctionExpression, source: SourceCode): TsVariable | null {
  const parent = parentOf(callable);
  const name = parent?.type === "VariableDeclarator" ? parent.id : callable.id;
  return name?.type === "Identifier" ? findVariable(source.getScope(name), name.name) : null;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Parse the `Origin` header without throwing on `null`.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      throwingOrigin:
        "Use `URL.parse(...)?.host`, or test the header with `URL.canParse` first. Browsers send `Origin: null` from sandboxed frames and after some redirects. `new URL` throws on it, so the client gets status 500 and not your refusal.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        return /["'`]origin["'`]/iu.test(source.text) && /\bnew\s+URL\b/u.test(source.text) && !isTestFile(file) && !isGeneratedFile(file, source.text);
      },
      NewExpression(node) {
        const source = context.sourceCode;
        const [value] = node.arguments;
        if (value === undefined || !isUrlParse(node, source)) return;
        const origin = originValue(value, source);
        if (origin === null || isCaught(node, source) || mayBeChecked(origin, node, source)) return;
        context.report({ node, messageId: "throwingOrigin" });
      },
    };
  },
});
