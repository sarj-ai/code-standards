/** @fileoverview prefer-shared-nonempty-string-schema — reuse the project's stock non-empty string constraints. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";
import { ZOD_FIELD_WRAPPERS, type ZodMethod, zodExtensionShape, zodFactory, zodObjectFields, zodObjectShape, zodSchemaChain } from "./_zod-schema.js";

const NAME = "prefer-shared-nonempty-string-schema";
const SUMMARY = "Reuse a shared schema for a stock non-empty string constraint.";
const SEMANTIC_FIELD = /^(?:id|uri|url)$|(?:Id|ID|Uri|URI|Url|URL|_id|_uri|_url)$/u;
const FIELD_WRAPPERS: ReadonlySet<string> = new Set([...ZOD_FIELD_WRAPPERS].filter((name) => name !== "brand"));

interface Options {
  readonly schema?: string;
  readonly trimmedSchema?: string;
}

function stockMinimum(method: ZodMethod): boolean {
  if (method.name === "nonempty") return method.call.arguments.length === 0;
  const [value] = method.call.arguments;
  return method.name === "min" && method.call.arguments.length === 1 &&
    value?.type === "Literal" && value.value === 1;
}

const ELEMENT_FACTORIES: ReadonlySet<string> = new Set(["array", "set"]);
const RECORD_FACTORIES: ReadonlySet<string> = new Set(["record", "partialRecord"]);

function collectionElement(node: ESTree.CallExpression, source: Readonly<SourceCode>): boolean {
  const value = outerExpression(node);
  const parent = parentOf(value);
  if (parent?.type === "CallExpression" && !parent.optional) {
    const factory = zodFactory(parent.callee, source);
    if (factory !== null && ELEMENT_FACTORIES.has(factory)) return parent.arguments[0] === value;
    if (factory !== null && RECORD_FACTORIES.has(factory)) {
      return parent.arguments.length === 1 ? parent.arguments[0] === value : parent.arguments[1] === value;
    }
    return false;
  }
  if (parent?.type !== "MemberExpression" || parent.optional || parent.object !== value || getPropertyName(parent) !== "array") return false;
  const member = outerExpression(parent);
  const call = parentOf(member);
  return call?.type === "CallExpression" && !call.optional && call.callee === member && call.arguments.length === 0;
}

function inlineField(node: Node, source: Readonly<SourceCode>): boolean {
  const field = parentOf(node);
  if (field?.type !== "Property" || field.value !== node) return false;
  const shape = parentOf(field);
  if (shape?.type !== "ObjectExpression") return false;
  const owner = parentOf(outerExpression(shape));
  return owner?.type === "CallExpression" &&
    (zodObjectShape(owner, source) === shape || zodExtensionShape(owner) === shape) &&
    zodObjectFields(shape).some(({ name, property }) => property === field && !SEMANTIC_FIELD.test(name));
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [{
      type: "object",
      properties: {
        schema: { type: "string", minLength: 1 },
        trimmedSchema: { type: "string", minLength: 1 },
      },
      additionalProperties: false,
    }],
    messages: {
      shared: "Declare or reuse `{{schema}}` for this non-empty string constraint.",
    },
  },
  createOnce(context) {
    let schema: string;
    let trimmedSchema: string;
    return {
      before() {
        const options = context.options[0] as Readonly<Options> | undefined;
        schema = options?.schema ?? "NonEmptyStringSchema";
        trimmedSchema = options?.trimmedSchema ?? "NonBlankStringSchema";
        return isGeneratedFile(context, context.sourceCode.text) ? false : undefined;
      },
      CallExpression(node) {
        const value = outerExpression(node);
        if (!collectionElement(node, context.sourceCode) && !inlineField(value, context.sourceCode)) return;
        const chain = zodSchemaChain(node, context.sourceCode);
        if (chain?.factory !== "string" || chain.base.arguments.length !== 0) return;
        const checks = chain.methods.filter(({ name }) => !FIELD_WRAPPERS.has(name));
        const [first, second] = checks;
        if (first === undefined) return;
        if (checks.length === 1 && stockMinimum(first)) {
          context.report({ node: first.call, messageId: "shared", data: { schema } });
        } else if (checks.length === 2 && first.name === "trim" && first.call.arguments.length === 0 &&
          second !== undefined && stockMinimum(second)) {
          context.report({ node: second.call, messageId: "shared", data: { schema: trimmedSchema } });
        }
      },
    };
  },
});
