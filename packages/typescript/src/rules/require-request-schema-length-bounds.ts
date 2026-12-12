/**
 * @fileoverview require-request-schema-length-bounds — Require explicit max() or length() bounds on string and array fields in inbound request schemas.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile, scopedFilename } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { getPropertyName, staticString } from "../utils/static-string.js";
import { isZodModule } from "../utils/zod.js";
import { type ZodMethod, zodObjectFields, zodObjectShape, zodSchemaChain } from "./_zod-schema.js";

const NAME = "require-request-schema-length-bounds";
const SUMMARY = "Require explicit max() or length() bounds on string and array fields in inbound request schemas.";

const INBOUND_SCHEMA_NAME = /(?:Request|Input|Payload|Body|Query|Params)Schema$|[a-z0-9]CommandSchema$/u;
const EXCLUDED_SCHEMA_NAME =
  /(?:Response|Reply|Output|Result|Error|Webhook|Event|Upstream|External)(?:Payload|Body|Query|Params|Request)?Schema$/u;
const ROUTE_FILE_RE = /(?:^|\/)route\.[cm]?[jt]sx?$/iu;
const VALIDATOR_TARGETS: ReadonlySet<string> = new Set(["query", "json", "param", "form", "header", "cookie"]);
const REQUEST_PARTS: ReadonlySet<string> = new Set(["query", "params", "headers", "cookies"]);
const PARSE_METHODS: ReadonlySet<string> = new Set(["parse", "parseAsync", "safeParse", "safeParseAsync"]);
const STRING_FACTORIES: ReadonlySet<string> = new Set(["string", "coerce.string"]);

const BOUNDED_STRING_METHODS: ReadonlySet<string> = new Set([
  "brand", "cidr", "cuid", "cuid2", "date", "datetime", "duration", "e164", "email", "emoji",
  "httpUrl", "ip", "jwt", "length", "max", "nanoid", "pipe", "refine", "regex", "superRefine",
  "time", "transform", "ulid", "url", "uuid",
]);
const BOUNDED_ARRAY_METHODS: ReadonlySet<string> = new Set([
  "length", "max", "pipe", "refine", "superRefine", "transform",
]);

type BoundMessageId = "unboundedString" | "unboundedArray";
type BoundReporter = (node: Node, messageId: BoundMessageId, field: string) => void;

function hasUseServerDirective(sourceCode: Readonly<SourceCode>): boolean {
  for (const statement of sourceCode.ast.body) {
    if (statement.type !== "ExpressionStatement") break;
    if (staticString(statement.expression) === "use server") return true;
  }
  return false;
}

function isNamedInboundSchema(call: ESTree.CallExpression): boolean {
  const outer = outerExpression(call);
  const parent = parentOf(outer);
  if (parent?.type !== "VariableDeclarator" || parent.init !== outer || parent.id.type !== "Identifier") return false;
  return INBOUND_SCHEMA_NAME.test(parent.id.name) && !EXCLUDED_SCHEMA_NAME.test(parent.id.name);
}

function isInlineBoundaryParse(call: ESTree.CallExpression): boolean {
  let current: Node = outerExpression(call);
  while (true) {
    const parent = parentOf(current);
    if (parent?.type !== "MemberExpression" || parent.object !== current || parent.optional) return false;
    const method = getPropertyName(parent);
    const outerCall = parentOf(parent);
    if (outerCall?.type !== "CallExpression" || outerCall.callee !== parent) return false;
    if (method !== null && PARSE_METHODS.has(method)) return true;
    current = outerExpression(outerCall);
  }
}

function collectRequestPropertySchemas(objectNode: ESTree.ObjectExpression, inBody: boolean, out: Node[]): void {
  for (const property of objectNode.properties) {
    if (property.type !== "Property") continue;
    const key = getPropertyName(property);
    const value = unwrapExpression(property.value);
    if (value.type === "ObjectExpression") {
      collectRequestPropertySchemas(value, inBody || key === "body", out);
    } else if (REQUEST_PARTS.has(key ?? "") || (inBody && key === "schema")) {
      out.push(value);
    }
  }
}

function resolveObjectCall(node: Node, sourceCode: Readonly<SourceCode>): ESTree.CallExpression | null {
  let current = unwrapExpression(node);
  if (current.type === "Identifier") {
    const resolved = stableConstInitializer(sourceCode, current);
    if (resolved === null) return null;
    current = unwrapExpression(resolved.value);
  }
  return resolveInlineObjectCall(current, sourceCode);
}

function resolveInlineObjectCall(node: Node, sourceCode: Readonly<SourceCode>): ESTree.CallExpression | null {
  let current = unwrapExpression(node);
  while (current.type === "CallExpression" && !current.optional) {
    if (zodObjectShape(current, sourceCode) !== null) return current;
    const callee = unwrapExpression(current.callee);
    if (callee.type !== "MemberExpression" || callee.optional) return null;
    current = unwrapExpression(callee.object);
  }
  return null;
}

function inspectObjectCall(
  call: ESTree.CallExpression,
  sourceCode: Readonly<SourceCode>,
  reported: Set<Node>,
  report: BoundReporter,
): void {
  if (reported.has(call)) return;
  reported.add(call);
  const shape = zodObjectShape(call, sourceCode);
  if (shape === null) return;
  for (const { property } of zodObjectFields(shape)) {
    checkFieldSchema(property, sourceCode, reported, report);
  }
}

function checkFieldSchema(
  property: ESTree.ObjectProperty,
  sourceCode: Readonly<SourceCode>,
  reported: Set<Node>,
  report: BoundReporter,
): void {
  const fieldName = getPropertyName(property) ?? "field";
  const nestedCall = resolveInlineObjectCall(property.value, sourceCode);
  if (nestedCall !== null) {
    inspectObjectCall(nestedCall, sourceCode, reported, report);
    return;
  }
  const chain = zodSchemaChain(property.value, sourceCode);
  if (chain === null) return;
  if (STRING_FACTORIES.has(chain.factory)) {
    const arrayIndex = chain.methods.findIndex((method) => method.name === "array");
    const stringMethods = arrayIndex === -1 ? chain.methods : chain.methods.slice(0, arrayIndex);
    if (!hasBoundedMethod(stringMethods, BOUNDED_STRING_METHODS)) {
      report(property, "unboundedString", fieldName);
    }
    if (arrayIndex !== -1 && !hasBoundedMethod(chain.methods.slice(arrayIndex + 1), BOUNDED_ARRAY_METHODS)) {
      report(property, "unboundedArray", fieldName);
    }
    return;
  }
  if (chain.factory === "array") {
    if (!hasBoundedMethod(chain.methods, BOUNDED_ARRAY_METHODS)) {
      report(property, "unboundedArray", fieldName);
    }
    const [elementArg] = chain.base.arguments;
    if (elementArg !== undefined && elementArg.type !== "SpreadElement") {
      const elementObject = resolveInlineObjectCall(elementArg, sourceCode);
      if (elementObject !== null) inspectObjectCall(elementObject, sourceCode, reported, report);
    }
  }
}

function hasBoundedMethod(methods: readonly ZodMethod[], allowed: ReadonlySet<string>): boolean {
  return methods.some((method) => allowed.has(method.name));
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      unboundedString:
        "Inbound request field `{{field}}` uses an unbounded `z.string()`. Add `.max(...)`, `.length(...)`, or a fixed-format schema.",
      unboundedArray:
        "Inbound request field `{{field}}` uses an unbounded `z.array()`. Add `.max(...)` or `.length(...)` to bound payload size.",
    },
  },
  createOnce(context) {
    let hasZodImport = false;
    let isBoundaryFile = false;
    let candidateNodes: Node[] = [];

    return {
      before() {
        hasZodImport = false;
        candidateNodes = [];
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        isBoundaryFile = ROUTE_FILE_RE.test(scopedFilename(file)) || hasUseServerDirective(context.sourceCode);
        return undefined;
      },
      ImportDeclaration(node: Node) {
        if (node.type === "ImportDeclaration" && node.importKind !== "type" && isZodModule(node.source.value)) {
          hasZodImport = true;
        }
      },
      Property(node: ESTree.ObjectProperty) {
        if (!hasZodImport || getPropertyName(node) !== "request") return;
        const value = unwrapExpression(node.value);
        if (value.type === "ObjectExpression") collectRequestPropertySchemas(value, false, candidateNodes);
      },
      CallExpression(node: ESTree.CallExpression) {
        if (!hasZodImport) return;
        const callee = unwrapExpression(node.callee);
        if (callee.type === "Identifier" && callee.name === "zValidator") {
          const [target, schema] = node.arguments;
          if (
            target !== undefined &&
            target.type !== "SpreadElement" &&
            VALIDATOR_TARGETS.has(staticString(target) ?? "") &&
            schema !== undefined &&
            schema.type !== "SpreadElement"
          ) {
            candidateNodes.push(schema);
          }
          return;
        }
        if (zodObjectShape(node, context.sourceCode) === null) return;
        if (isNamedInboundSchema(node) || (isBoundaryFile && isInlineBoundaryParse(node))) {
          candidateNodes.push(node);
        }
      },
      "Program:exit"() {
        if (!hasZodImport || candidateNodes.length === 0) return;
        const inspected = new Set<Node>();
        const report: BoundReporter = (node, messageId, field) => {
          context.report({ node, messageId, data: { field } });
        };
        for (const candidate of candidateNodes) {
          const objectCall = resolveObjectCall(candidate, context.sourceCode);
          if (objectCall !== null) inspectObjectCall(objectCall, context.sourceCode, inspected, report);
        }
      },
    };
  },
});
