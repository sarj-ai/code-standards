/**
 * @fileoverview no-throwing-parse-in-hono-handler — Validate request data in a Hono handler with `safeParse`.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { contains, isFunction, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticPropertyName, staticString } from "../utils/static-string.js";
import { ZOD_SCHEMA_NAME_RE } from "../utils/zod.js";
import { isHonoContext, isHonoRouter } from "./_http-hono-bindings.js";
import { zodObjectShape, zodSchemaChain, type ZodSchemaChain } from "./_zod-schema.js";

const NAME = "no-throwing-parse-in-hono-handler";
const THROWING_PARSES: ReadonlySet<string> = new Set(["parse", "parseAsync"]);
/** Methods that add no check, so they cannot make a schema reject a value. */
const HARMLESS_METHODS: ReadonlySet<string> = new Set([
  "brand", "default", "describe", "loose", "meta", "normalize", "nullable", "nullish", "openapi", "optional", "partial", "passthrough",
  "prefault", "readonly", "strip", "toLowerCase", "toUpperCase", "transform", "trim",
]);
const ABSENCE_METHODS: ReadonlySet<string> = new Set(["default", "nullish", "optional", "prefault"]);

/** What the client controls, narrowest first: the text only, also whether it is present, or any JSON or form value. */
const BREADTH = ["text", "optional-text", "payload"] as const;
type RequestData = (typeof BREADTH)[number];

const READERS: ReadonlyMap<string, RequestData> = new Map([
  ["param", "text"], ["query", "optional-text"], ["queries", "optional-text"], ["header", "optional-text"],
  ["json", "payload"], ["parseBody", "payload"], ["formData", "payload"],
]);
const CONVERTS_ZOD_ERROR = /(?:\binstanceof\s+(?:\w+\.)?|["'])\$?ZodError\b/u;

interface RequestRead {
  readonly data: RequestData;
  readonly context: Node;
}

function requestRead(input: Node, source: SourceCode): RequestRead | null {
  // The request read behind a parsed value, through `await`, a fallback, an object literal or a constant.
  const node = unwrapExpression(input);
  if (node.type === "AwaitExpression") return requestRead(node.argument, source);
  if (node.type === "LogicalExpression" && node.operator !== "&&") {
    const read = requestRead(node.left, source);
    return read?.data === "optional-text" && staticString(node.right) !== null ? { ...read, data: "text" } : read;
  }
  if (node.type === "Identifier") {
    const initializer = stableConstInitializer(source, node);
    return initializer === null ? null : requestRead(initializer.value, source);
  }
  if (node.type === "ObjectExpression") return widestRead(node, source);
  return node.type === "CallExpression" ? callRead(node, source) : null;
}

function widestRead(object: ESTree.ObjectExpression, source: SourceCode): RequestRead | null {
  return object.properties
    .map((property) => property.type === "Property" ? requestRead(property.value, source) : null)
    .filter((read) => read !== null)
    .toSorted((left, right) => BREADTH.indexOf(right.data) - BREADTH.indexOf(left.data))[0] ?? null;
}

function callRead(call: ESTree.CallExpression, source: SourceCode): RequestRead | null {
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression") return null;
  const method = getPropertyName(callee);
  // `c.req.json().catch(() => null)` still yields whatever valid JSON the client sent.
  if (method === "catch") return requestRead(callee.object, source);
  const data = method === null ? undefined : READERS.get(method);
  const request = unwrapExpression(callee.object);
  if (data === undefined || request.type !== "MemberExpression" || getPropertyName(request) !== "req") return null;
  return { data, context: unwrapExpression(request.object) };
}

function rejects(input: Node, data: RequestData, source: SourceCode): boolean {
  // Whether the schema is known to reject some value that the client can send.
  const schema = unwrapExpression(input);
  const chain = zodSchemaChain(schema, source);
  if (chain !== null) return chainRejects(chain, data, source);
  if (schema.type === "CallExpression") {
    const callee = unwrapExpression(schema.callee);
    return callee.type === "MemberExpression" && getPropertyName(callee) !== "catch" && rejects(callee.object, data, source);
  }
  if (schema.type !== "Identifier") return false;
  const initializer = stableConstInitializer(source, schema);
  if (initializer !== null) return rejects(initializer.value, data, source);
  return findVariable(source.getScope(schema), schema.name)?.defs[0]?.type === "ImportBinding" && ZOD_SCHEMA_NAME_RE.test(schema.name);
}

function chainRejects({ base, factory, methods }: ZodSchemaChain, data: RequestData, source: SourceCode): boolean {
  const names = methods.map(({ name }) => name);
  if (factory === "any" || factory === "unknown" || factory === "catch" || names.includes("catch")) return false;
  if (names.some((name) => !HARMLESS_METHODS.has(name)) || data === "payload") return true;
  if (factory === "coerce.string" || factory === "coerce.boolean") return false;
  if (factory === "string") return data === "optional-text" && !names.some((name) => ABSENCE_METHODS.has(name));
  const shape = factory === "object" || factory === "looseObject" ? zodObjectShape(base, source) : null;
  return shape === null || shape.properties.some((property) =>
    property.type === "Property" && staticPropertyName(property, source) !== null && rejects(property.value, data, source));
}

function escapesHandler(node: Node, context: Node, source: SourceCode): boolean {
  // Whether an exception thrown here leaves the handler, and the function is one whose failure Hono answers.
  const binding = context.type === "Identifier" ? findVariable(source.getScope(context), context.name) : null;
  const handler = binding?.defs[0]?.node;
  if (binding === null || handler === undefined || !isFunction(handler) || !isHonoContext(binding, source)) return false;
  for (let child = node, parent = parentOf(node); parent !== null && child !== handler; child = parent, parent = parentOf(parent)) {
    if (parent.type === "TryStatement" && parent.handler !== null && parent.block === child) return false;
  }
  const call = parentOf(outerExpression(handler));
  const callee = call?.type === "CallExpression" ? unwrapExpression(call.callee) : null;
  if (callee?.type === "MemberExpression" && isHonoRouter(callee.object, source)) return true;
  // A helper that takes a `Context` may be called inside a `try`; one that returns the response is a handler.
  const result = handler.returnType?.typeAnnotation;
  return result !== undefined && /^(?:Promise<)?Response>?$/u.test(source.getText(result));
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Validate request data in a Hono handler with `safeParse`.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      throwingParse:
        "Use `safeParse` here and return a 400 response when it fails. `{{method}}` throws on invalid request data, and Hono answers an uncaught `ZodError` with status 500.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        // A file that tests for `ZodError` converts it itself, for example in `onError`.
        return /from\s*["'](?:hono|@hono\/zod-openapi)["']/u.test(source.text) && !CONVERTS_ZOD_ERROR.test(source.text) &&
          !isTestFile(file) && !isGeneratedFile(file, source.text);
      },
      CallExpression(node) {
        const callee = unwrapExpression(node.callee);
        const [value] = node.arguments;
        if (callee.type !== "MemberExpression" || value === undefined || value.type === "SpreadElement") return;
        const method = getPropertyName(callee);
        if (method === null || !THROWING_PARSES.has(method)) return;
        const consumer = parentOf(outerExpression(node));
        if (method === "parseAsync" && consumer?.type === "MemberExpression" && contains(consumer.object, node)) return;
        const source = context.sourceCode;
        const read = requestRead(value, source);
        if (read === null || !rejects(callee.object, read.data, source) || !escapesHandler(node, read.context, source)) return;
        context.report({ node: callee.property, messageId: "throwingParse", data: { method } });
      },
    };
  },
});
