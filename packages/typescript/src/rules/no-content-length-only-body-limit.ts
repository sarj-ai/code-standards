/**
 * @fileoverview no-content-length-only-body-limit — Count the bytes that arrive when you limit a request body.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { contains, isFunction, outerExpression, parentOf, unconditionallyTerminates, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isFetchRequestType } from "../utils/is-fetch-request-type.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, scopedStaticString, staticValue } from "../utils/static-string.js";
import { isHonoContext } from "./_http-hono-bindings.js";

const NAME = "no-content-length-only-body-limit";
const BODY_READERS: ReadonlySet<string> = new Set(["arrayBuffer", "blob", "bytes", "formData", "json", "parseBody", "text"]);
const CONVERSIONS: ReadonlySet<string> = new Set(["Number", "parseFloat", "parseInt"]);
const FINITE_TESTS: ReadonlySet<string> = new Set(["isFinite", "isInteger", "isSafeInteger"]);

const REFUSES_ZERO = /\.(?:check|gt|positive|refine|superRefine|min\(\s*[1-9])/u;

/** What a missing header turns into: `null` from `Headers`, `undefined` from Hono, or the value computed from it. */
type Missing = number | string | null | undefined;

interface DeclaredLength {
  /** The request, or the Hono context that holds it. */
  readonly request: TsVariable;
  readonly missing: Missing;
  /** The constants that hold the header or the number made from it. */
  readonly constants: readonly TsVariable[];
}

/** `request.headers.get("content-length")` or `c.req.header("content-length")`. */
function headerRead(call: ESTree.CallExpression, source: SourceCode): DeclaredLength | null {
  const [name] = call.arguments;
  if (name === undefined || scopedStaticString(name, source)?.toLowerCase() !== "content-length") return null;
  const target = memberPath(call.callee, source);
  if (target === null) return null;
  const { path, root: request } = target;
  if (path === "headers.get" && isFetchRequest(request, source) || path === "req.raw.headers.get" && isHonoContext(request, source)) return { request, missing: null, constants: [] };
  return path === "req.header" && isHonoContext(request, source) ? { request, missing: undefined, constants: [] } : null;
}

/** The variable and property names of `request.headers` or `c.req.raw.headers`. */
function memberPath(node: Node, source: SourceCode): { readonly root: TsVariable; readonly path: string } | null {
  const names: string[] = [];
  let current = unwrapExpression(node);
  while (current.type === "MemberExpression") {
    const name = getPropertyName(current);
    if (name === null) return null;
    names.unshift(name);
    current = unwrapExpression(current.object);
  }
  const root = current.type === "Identifier" ? findVariable(source.getScope(current), current.name) : null;
  return root === null ? null : { root, path: names.join(".") };
}

function isFetchRequest(variable: TsVariable, source: SourceCode): boolean {
  const definition = variable.defs.length === 1 ? variable.defs[0] : undefined;
  const type = definition?.type === "Parameter" && definition.name.type === "Identifier"
    ? definition.name.typeAnnotation?.typeAnnotation : undefined;
  return type?.type === "TSTypeReference" && type.typeName.type === "Identifier" && isFetchRequestType(type.typeName, source);
}

/** Follow a compared length back to the header and compute what a missing header makes of it. */
function declaredLength(input: Node, source: SourceCode): DeclaredLength | null {
  const node = unwrapExpression(input);
  switch (node.type) {
    case "Identifier": {
      const initializer = stableConstInitializer(source, node);
      const length = initializer === null ? null : declaredLength(initializer.value, source);
      return initializer === null || length === null ? null : { ...length, constants: [...length.constants, initializer.variable] };
    }
    case "LogicalExpression": {
      const length = node.operator === "&&" ? null : declaredLength(node.left, source);
      if (length === null || length.missing != null && (node.operator === "??" || Boolean(length.missing))) return length;
      const fallback = staticValue(unwrapExpression(node.right))?.value;
      return typeof fallback === "number" || typeof fallback === "string" ? { ...length, missing: fallback } : null;
    }
    case "UnaryExpression": {
      const length = node.operator === "+" ? declaredLength(node.argument, source) : null;
      return length === null ? null : { ...length, missing: Number(length.missing) };
    }
    case "CallExpression":
      return headerRead(node, source) ?? convertedLength(node, source);
    default:
      return null;
  }
}

/** `Number(...)`, `parseInt(...)` or a schema's `parse(...)` around the header. */
function convertedLength(call: ESTree.CallExpression, source: SourceCode): DeclaredLength | null {
  const [value] = call.arguments;
  const length = value === undefined ? null : declaredLength(value, source);
  if (length === null) return null;
  const callee = unwrapExpression(call.callee);
  const name = functionName(call);
  if (name === "Number") return { ...length, missing: Number(length.missing) };
  // Unlike `Number`, these turn null and an empty string into NaN.
  if (name === "parseInt" || name === "parseFloat") return { ...length, missing: length.missing == null || length.missing === "" ? Number.NaN : Number(length.missing) };
  if (name !== "parse" || callee.type !== "MemberExpression" || length.missing == null || length.missing === "") return null;
  const schema = unwrapExpression(callee.object);
  const definition = schema.type === "Identifier" ? stableConstInitializer(source, schema)?.value : schema;
  // A schema for positive numbers refuses the usual fallback of zero.
  return definition !== undefined && REFUSES_ZERO.test(source.getText(definition)) ? null : { ...length, missing: Number(length.missing) };
}

/** The name of a called function or method, as in `parseInt(...)` and `Number.parseInt(...)`. */
function functionName(call: ESTree.CallExpression): string | null {
  const callee = unwrapExpression(call.callee);
  if (callee.type === "Identifier") return callee.name;
  return callee.type === "MemberExpression" ? getPropertyName(callee) : null;
}

/** Whether a use of the length in the test of the limit may be true for a missing header, as in `!length` or `length < 1`. */
function mayCatchMissing(mention: Node, missing: Missing): boolean {
  const node = outerExpression(mention);
  const parent = parentOf(node);
  const negated = parent !== null && isNegated(parent);
  switch (parent?.type) {
    case "UnaryExpression":
      return parent.operator !== "+";
    case "BinaryExpression":
      return comparisonCatches(parent, node, missing, negated);
    case "CallExpression": {
      const name = functionName(parent);
      if (name !== null && CONVERSIONS.has(name)) return mayCatchMissing(parent, missing);
      if (name !== null && FINITE_TESTS.has(name)) return negated && Number.isNaN(missing);
      return name !== "isNaN" || Number.isNaN(missing);
    }
    default:
      return false;
  }
}

function comparisonCatches(comparison: Extract<Node, { type: "BinaryExpression" }>, length: Node, missing: Missing, negated: boolean): boolean {
  const { left, operator, right } = comparison;
  if (operator === "!==" || operator === "!=") return negated;
  if (negated || operator === "==" || operator === "===") return true;
  const first = left === length;
  if (operator.startsWith(first ? ">" : "<")) return false;
  const bound = staticValue(first ? right : left)?.value;
  return typeof bound !== "number" || Number(missing) < bound || operator.endsWith("=") && Number(missing) === bound;
}

function isNegated(node: Node): boolean {
  const parent = parentOf(outerExpression(node));
  return parent?.type === "UnaryExpression" && parent.operator === "!";
}

/** The outermost member chain that starts at a reference, with its property names. */
function usedPath(reference: Node): { readonly node: Node; readonly path: string } {
  const names: string[] = [];
  let node = outerExpression(reference);
  for (let parent = parentOf(node); parent?.type === "MemberExpression" && parent.object === node; parent = parentOf(node)) {
    names.push(getPropertyName(parent) ?? "?");
    node = outerExpression(parent);
  }
  return { node, path: names.join(".") };
}

function calledWith(node: Node): ESTree.CallExpression | null {
  const call = parentOf(node);
  return call?.type === "CallExpression" && call.callee === node ? call : null;
}

/** Whether the handler may answer a request that declares no length: any use of the length outside the limit counts. */
function mayHandleMissing({ constants, missing, request }: DeclaredLength, limit: ESTree.IfStatement, source: SourceCode): boolean {
  const declarations = constants.flatMap((constant) => constant.defs.map(({ node }) => node));
  const handles = (mention: Node): boolean => {
    if (contains(limit.test, mention)) return mayCatchMissing(mention, missing);
    return !contains(limit.consequent, mention) && !declarations.some((declaration) => contains(declaration, mention));
  };
  if (constants.some((constant) => constant.references.some(({ identifier }) => handles(identifier)))) return true;
  return request.references.some(({ identifier }) => {
    const { node, path } = usedPath(identifier);
    const call = calledWith(node);
    if (call === null) return false;
    if (headerRead(call, source) !== null) return handles(call);
    const [name] = call.arguments;
    return path.endsWith("headers.has") && name !== undefined && scopedStaticString(name, source)?.toLowerCase() === "content-length";
  });
}

/** The first call after the limit that loads the whole body, or that passes an unread body to the next Hono handler. */
function unboundedRead(request: TsVariable, limit: ESTree.IfStatement, source: SourceCode): string | null {
  const hono = isHonoContext(request, source);
  const block = parentOf(limit);
  for (const { identifier } of request.references) {
    const { node, path } = usedPath(identifier);
    const member = contains(limit, node) ? null : requestMember(path, hono);
    if (member === null) continue;
    const after = node.range[0] > limit.range[1];
    // The bytes may be counted where the stream, or after the limit the request itself, is used.
    if (/^(?:body|clone)\b/u.test(member) || after && member === "") return null;
    if (after && BODY_READERS.has(member) && calledWith(node) !== null) return block !== null && contains(block, node) ? member : null;
  }
  return hono ? nextCall(request, limit, source) : null;
}

/** What a member chain reads from the request: `text` for `c.req.raw.text`, an empty string for the request itself. */
function requestMember(path: string, hono: boolean): string | null {
  if (!hono || path === "") return path;
  return /^req(?:\.raw)?(?:$|\.(?!raw\b))(.*)$/u.exec(path)?.[1] ?? null;
}

function nextCall(context: TsVariable, limit: Node, source: SourceCode): string | null {
  const handler = context.defs[0]?.node;
  const next = handler !== undefined && isFunction(handler) ? handler.params[1] : undefined;
  if (next?.type !== "Identifier") return null;
  const binding = findVariable(source.getScope(limit), next.name);
  return binding?.references.some(({ identifier }) =>
    identifier.range[0] > limit.range[1] && calledWith(outerExpression(identifier)) !== null) === true ? next.name : null;
}

/** The `if` in which a comparison, alone or in `&&` and `||`, decides an early exit. */
function limitStatement(comparison: Node): ESTree.IfStatement | null {
  let node = outerExpression(comparison);
  let parent = parentOf(node);
  while (parent?.type === "LogicalExpression") {
    node = outerExpression(parent);
    parent = parentOf(node);
  }
  return parent?.type === "IfStatement" && parent.test === node && unconditionallyTerminates(parent.consequent) ? parent : null;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Count the bytes that arrive when you limit a request body.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      fetchRequest:
        "Read `body` as a stream and stop when the bytes pass the limit. A chunked request has no `Content-Length`, so it passes this check and `{{reader}}()` loads a body of any size.",
      honoContext:
        "Use `bodyLimit` from `hono/body-limit`, which counts the bytes. A chunked request has no `Content-Length`, so it passes this check and `{{reader}}()` gets a body of any size.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        return /content-length/iu.test(source.text) && !/transfer-encoding|hono\/body-limit/iu.test(source.text) &&
          !isTestFile(file) && !isGeneratedFile(file, source.text);
      },
      BinaryExpression(node) {
        const larger = node.operator === ">" || node.operator === ">=" ? node.left
          : node.operator === "<" || node.operator === "<=" ? node.right : null;
        const limit = larger === null ? null : limitStatement(node);
        if (larger === null || limit === null) return;
        const source = context.sourceCode;
        const bound = larger === node.left ? node.right : node.left;
        if (staticValue(bound)?.value === 0) return;
        const length = declaredLength(larger, source);
        if (length === null || mayHandleMissing(length, limit, source)) return;
        const reader = unboundedRead(length.request, limit, source);
        if (reader === null) return;
        context.report({ node, messageId: isHonoContext(length.request, source) ? "honoContext" : "fetchRequest", data: { reader } });
      },
    };
  },
});
