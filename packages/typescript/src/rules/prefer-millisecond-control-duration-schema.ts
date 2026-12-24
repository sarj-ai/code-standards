/**
 * @fileoverview prefer-millisecond-control-duration-schema — second-granularity control fields make application API timing imprecise.
 *
 * Port of the 18.x `prefer-millisecond-control-duration-schema` rule.
 * The rule is untyped, so the port covers all of it.
 *
 * Examples: https://github.com/sarj-ai/code-standards/blob/main/packages/typescript/tests/rules/prefer-millisecond-control-duration-schema.test.ts
 */

import { defineRule, type ESTree, type Node, type ObjectPropertyNode, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";
import { unwrapZodFieldWrappers, zodExtensionShape, zodFactory, zodMethodName, zodObjectShape } from "./_zod-schema.js";

const NAME = "prefer-millisecond-control-duration-schema";

type Identifier = Extract<Node, { type: "Identifier" }>;

const CONTROL_SECONDS_RE =
  /(?:^|_)(?:timeout|delay|interval|backoff|ttl|lease|heartbeat|debounce|throttle)_seconds$/i;
const CONTROL_SECONDS_CAMEL_RE =
  /(?:timeout|delay|interval|backoff|ttl|lease|heartbeat|debounce|throttle)Seconds$/i;
const NUMERIC_FACTORIES: ReadonlySet<string> = new Set([
  "number",
  "coerce.number",
  "int",
  "int32",
  "uint32",
  "float32",
  "float64",
]);
const NUMERIC_REFINEMENTS: ReadonlySet<string> = new Set([
  "int",
  "min",
  "max",
  "gte",
  "gt",
  "lte",
  "lt",
  "positive",
  "nonnegative",
  "negative",
  "nonpositive",
  "finite",
  "safe",
  "multipleOf",
  "optional",
  "nullable",
  "nullish",
  "default",
  "prefault",
  "describe",
  "meta",
  "brand",
  "readonly",
]);

function directIdentifierKey(node: ObjectPropertyNode): Identifier | null {
  return !node.computed && node.key.type === "Identifier" ? node.key : null;
}

function isNumericSchema(input: Node, sourceCode: SourceCode): boolean {
  const node = unwrapZodFieldWrappers(input, sourceCode);
  if (node.type !== "CallExpression") return false;
  const factory = zodFactory(node.callee, sourceCode);
  if (factory !== null && NUMERIC_FACTORIES.has(factory)) return true;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression") return false;
  const method = getPropertyName(callee);
  return method !== null && NUMERIC_REFINEMENTS.has(zodMethodName({ name: method, call: node }, sourceCode)) &&
    isNumericSchema(callee.object, sourceCode);
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Require application-owned Zod control-duration fields to use millisecond granularity.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      preferMilliseconds:
        "Zod control-duration field `{{name}}` uses seconds; define the owning API contract in milliseconds with an `Ms`/`_ms` suffix.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isGeneratedFile(file, context.sourceCode.text) || isTestFile(file, ["fixtureTree"])) return false;
        return undefined;
      },
      CallExpression(node: ESTree.CallExpression): void {
        const shape = zodObjectShape(node, context.sourceCode) ?? zodExtensionShape(node);
        if (shape === null) return;
        for (const member of shape.properties) {
          if (member.type !== "Property") continue;
          const key = directIdentifierKey(member);
          if (
            key === null ||
            (!CONTROL_SECONDS_RE.test(key.name) && !CONTROL_SECONDS_CAMEL_RE.test(key.name)) ||
            !isNumericSchema(member.value, context.sourceCode)
          ) {
            continue;
          }
          context.report({ node: key, messageId: "preferMilliseconds", data: { name: key.name } });
        }
      },
    };
  },
});
