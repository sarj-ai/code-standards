/** @fileoverview prefer-strict-request-schema — keep a module's own request schemas in one unknown-key mode: strict. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { getPropertyName, staticString } from "../utils/static-string.js";
import { zodFactory } from "./_zod-schema.js";

const NAME = "prefer-strict-request-schema";
const REQUEST_PARTS: ReadonlySet<string> = new Set(["query", "params", "headers", "cookies"]);
const VALIDATOR_TARGETS: ReadonlySet<string> = new Set(["query", "json", "param", "form", "header", "cookie"]);
const OPTIONAL_METHODS: ReadonlySet<string> = new Set(["optional", "default", "nullish", "prefault", "catch"]);
const OPTIONAL_WRAPPER_FACTORIES: ReadonlySet<string> = new Set(["optional", "nullish", "prefault", "catch"]);
const EXTENSION_METHODS: ReadonlySet<string> = new Set(["extend", "safeExtend"]);
const MODE_METHODS: ReadonlySet<string> = new Set(["strict", "loose", "passthrough", "catchall", "strip"]);

type Mode = "strict" | "strip" | "other";

/** Identifiers used as request schemas: route `request` parts (`body` through `schema`) and `zValidator(target, Schema)`. */
function requestSchemaReferences(node: ESTree.ObjectExpression, inBody = false): Node[] {
  return node.properties.flatMap((property) => {
    if (property.type !== "Property") return [];
    const name = getPropertyName(property);
    const value = unwrapExpression(property.value);
    if (value.type === "ObjectExpression") return requestSchemaReferences(value, inBody || name === "body");
    return value.type === "Identifier" && (REQUEST_PARTS.has(name ?? "") || inBody && name === "schema") ? [value] : [];
  });
}

/** The unknown-key mode of a const's `z.object` / `z.strictObject` chain; null when the value is not one. */
function objectMode(declaration: ESTree.VariableDeclarator, source: SourceCode): Mode | null {
  const methods: string[] = [];
  const extensionCalls: ESTree.CallExpression[] = [];
  let factory: string | null = null;
  let root: ESTree.CallExpression | null = null;
  let node = declaration.init === null ? null : unwrapExpression(declaration.init);
  while (node?.type === "CallExpression" && !node.optional) {
    const matchedFactory = zodFactory(node.callee, source);
    if (matchedFactory !== null) {
      factory = matchedFactory;
      root = node;
      break;
    }
    const callee = unwrapExpression(node.callee);
    if (callee.type !== "MemberExpression" || callee.optional) return null;
    const method = getPropertyName(callee) ?? "";
    methods.push(method);
    if (EXTENSION_METHODS.has(method)) extensionCalls.push(node);
    node = unwrapExpression(callee.object);
  }
  if (root === null || (factory !== "object" && factory !== "strictObject")) return null;
  const modifier = methods.find((method) => MODE_METHODS.has(method));
  if (modifier !== undefined) return modifier === "strict" ? "strict" : "other";
  if (factory === "strictObject") return "strict";
  return [root, ...extensionCalls].some((call) => hasOptionalKey(call, source)) ? "strip" : "other";
}

/** A key whose own chain makes it optional or defaulted: its absence, or a misspelling of it, selects a different value. */
function hasOptionalKey(call: ESTree.CallExpression, source: SourceCode): boolean {
  const shape = call.arguments[0] === undefined ? null : unwrapExpression(call.arguments[0]);
  return shape?.type === "ObjectExpression" && shape.properties.some((property) => {
    let value = property.type === "Property" ? unwrapExpression(property.value) : null;
    while (value?.type === "CallExpression" && !value.optional) {
      const factory = zodFactory(value.callee, source);
      if (factory !== null) return OPTIONAL_WRAPPER_FACTORIES.has(factory);
      const callee = unwrapExpression(value.callee);
      if (callee.type !== "MemberExpression" || callee.optional) return false;
      const method = getPropertyName(callee) ?? "";
      if (OPTIONAL_METHODS.has(method)) return true;
      value = unwrapExpression(callee.object);
    }
    return false;
  });
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Declare a module's own request schemas strict once one of them is strict.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      stripRequest: "This request schema strips unknown keys while another request schema in this module rejects them, so a misspelt query or body key is silently dropped. Declare it with z.strictObject({...}).",
    },
  },
  createOnce(context) {
    let references: Node[] = [];
    return {
      before() {
        references = [];
        return !isTestFile(context) && !isGeneratedFile(context, context.sourceCode.text);
      },
      Property(node) {
        const value = unwrapExpression(node.value);
        if (getPropertyName(node) === "request" && value.type === "ObjectExpression") references.push(...requestSchemaReferences(value));
      },
      CallExpression(node) {
        const [target, schema] = node.arguments;
        const callee = unwrapExpression(node.callee);
        if (callee.type === "Identifier" && callee.name === "zValidator" && target !== undefined && VALIDATOR_TARGETS.has(staticString(target) ?? "") &&
          schema !== undefined && unwrapExpression(schema).type === "Identifier") references.push(unwrapExpression(schema));
      },
      "Program:exit"() {
        const schemas = new Map<ESTree.VariableDeclarator, Mode>();
        for (const reference of references) {
          if (reference.type !== "Identifier") continue;
          const declaration = stableConstInitializer(context.sourceCode, reference)?.declaration ?? null;
          const mode = declaration === null ? null : objectMode(declaration, context.sourceCode);
          if (declaration !== null && mode !== null) schemas.set(declaration, mode);
        }
        if (![...schemas.values()].includes("strict")) return;
        for (const [declaration, mode] of schemas) {
          if (mode === "strip") context.report({ node: declaration.id, messageId: "stripRequest" });
        }
      },
    };
  },
});
