/** @fileoverview no-zod-any-unknown-field — forbid z.any() and raw z.unknown() fields inside z.object / z.strictObject schemas. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";
import { isZodModule } from "../utils/zod.js";
import {
  ZOD_FIELD_WRAPPERS, unwrapZodFieldWrappers, zodExtensionShape, zodFactory, zodObjectFields, zodObjectShape,
  zodSchemaChain, type ZodSchemaChain,
} from "./_zod-schema.js";

const NAME = "no-zod-any-unknown-field";
const CHECKED_OBJECT_FACTORIES: ReadonlySet<string> = new Set(["object", "strictObject", "looseObject"]);
const REFINING_METHODS: ReadonlySet<string> = new Set(["pipe", "refine", "superRefine", "transform"]);

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Avoid `z.any()` and unrefined `z.unknown()` in Zod object fields.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noZodAnyField:
        "Field `{{field}}` uses `z.any()`, disabling runtime and static validation. Declare a concrete schema or discriminated union.",
      noZodUnknownField:
        "Field `{{field}}` uses raw `z.unknown()` without narrowing. Declare the expected schema, a discriminated union, or `z.json()` for arbitrary JSON. For recoverable fields, use a concrete schema with an explicit fallback.",
    },
  },
  createOnce(context) {
    let hasZodImport = false;
    return {
      before() {
        hasZodImport = false;
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text);
      },
      ImportDeclaration(node: Node) {
        if (node.type === "ImportDeclaration" && node.importKind !== "type" && isZodModule(node.source.value)) {
          hasZodImport = true;
        }
      },
      CallExpression(node: Node) {
        if (!hasZodImport || node.type !== "CallExpression") return;
        const factory = zodFactory(node.callee, context.sourceCode);
        const shape =
          factory !== null && CHECKED_OBJECT_FACTORIES.has(factory)
            ? zodObjectShape(node, context.sourceCode)
            : zodExtensionShape(node);
        if (shape === null) return;
        const fields = zodObjectFields(shape, { source: context.sourceCode });
        const allowsUnknownMeta = factory === "looseObject" || hasCatchallModifier(node) || isJsonSchemaMetaObject(fields);
        for (const field of fields) {
          const kind = classifyWeakFieldSchema(field.property.value, context.sourceCode);
          if (kind === null || (kind === "unknown" && allowsUnknownMeta)) continue;
          context.report({
            node: field.property.value,
            messageId: kind === "any" ? "noZodAnyField" : "noZodUnknownField",
            data: { field: field.name },
          });
        }
      },
    };
  },
});

function isJsonSchemaMetaObject(fields: readonly { readonly name: string }[]): boolean {
  const names = new Set(fields.map((field) => field.name));
  return names.has("$schema") && names.has("$ref");
}

function hasCatchallModifier(objectCall: ESTree.CallExpression): boolean {
  let current: Node | null = outerExpression(objectCall);
  while (current !== null) {
    const parent = parentOf(current);
    if (parent?.type !== "MemberExpression" || parent.object !== current || parent.optional) return false;
    const method = getPropertyName(parent);
    const call = parentOf(parent);
    if (call?.type !== "CallExpression" || call.callee !== parent) return false;
    if (method === "catchall" || method === "passthrough") return true;
    current = outerExpression(call);
  }
  return false;
}

function classifyWeakFieldSchema(expression: ESTree.Expression, source: Readonly<SourceCode>): "any" | "unknown" | null {
  const chain = zodSchemaChain(unwrapZodFieldWrappers(expression, source), source);
  if (chain === null) return null;
  if (chain.factory === "any") return "any";
  if (chain.factory === "unknown") {
    const isUnrefined =
      !chain.methods.some((method) => REFINING_METHODS.has(method.name)) &&
      chain.methods.every((method) => ZOD_FIELD_WRAPPERS.has(method.name));
    return isUnrefined ? "unknown" : null;
  }
  if (
    (chain.factory === "tuple" && tupleHasAnyElement(chain, source)) ||
    ((chain.factory === "array" || chain.factory === "set") && isZodAnyArg(chain.base.arguments[0], source)) ||
    (chain.factory === "record" &&
      (isZodAnyArg(chain.base.arguments[1], source) ||
        (chain.base.arguments.length === 1 && isZodAnyArg(chain.base.arguments[0], source)))) ||
    ((chain.factory === "partialRecord" || chain.factory === "looseRecord" || chain.factory === "map") &&
      isZodAnyArg(chain.base.arguments[1], source))
  ) {
    return "any";
  }
  return null;
}

function tupleHasAnyElement(chain: ZodSchemaChain, source: Readonly<SourceCode>): boolean {
  const items = chain.base.arguments[0];
  const rest = chain.methods.findLast((method) => method.name === "rest");
  const restSchema = rest === undefined ? chain.base.arguments[1] : rest.call.arguments[0];
  return (
    (items?.type === "ArrayExpression" && items.elements.some((item) => item !== null && isZodAnyArg(item, source))) ||
    isZodAnyArg(restSchema, source)
  );
}

function isZodAnyArg(argument: ESTree.CallExpression["arguments"][number] | undefined, source: Readonly<SourceCode>): boolean {
  if (argument === undefined || argument.type === "SpreadElement") return false;
  return zodSchemaChain(unwrapZodFieldWrappers(argument, source), source)?.factory === "any";
}
