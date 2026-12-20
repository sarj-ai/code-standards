/** @fileoverview no-inline-zod-refinement — make inline Zod field constraints declarative or reusable. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";
import { zodExtensionShape, zodFactory, zodImportName, zodObjectFields, zodObjectShape, zodSchemaChain, type ZodMethod } from "./_zod-schema.js";
import { buildsLocalizedText, closesOverNothing, outermostEnclosingFunction, readsReceiver } from "./prefer-module-level-schema.js";

const NAME = "no-inline-zod-refinement";
const SUMMARY = "Use declarative constraints or a named schema for inline Zod refinements.";
const SINGLE_VALUE_COLLECTIONS: ReadonlySet<string> = new Set(["array", "set"]);
const VALUE_SECOND_COLLECTIONS: ReadonlySet<string> = new Set(["looseRecord", "map", "partialRecord", "record"]);
const STANDALONE_WRAPPERS: ReadonlySet<string> = new Set(["optional", "nullable", "nullish", "readonly", "nonoptional"]);
const CHECK_REFINEMENT_FACTORIES: ReadonlySet<string> = new Set(["refine", "superRefine"]);

function schemaTail(node: ESTree.CallExpression, source: Readonly<SourceCode>): Node {
  let current = outerExpression(node);
  for (;;) {
    const parent = parentOf(current);
    if (parent?.type === "CallExpression" && !parent.optional && parent.arguments[0] === current &&
      STANDALONE_WRAPPERS.has(zodFactory(parent.callee, source) ?? "")) {
      current = outerExpression(parent);
      continue;
    }
    if (parent?.type !== "MemberExpression" || parent.optional || parent.object !== current) return current;
    const call = parentOf(outerExpression(parent));
    if (call?.type !== "CallExpression" || call.optional || call.callee !== outerExpression(parent)) return current;
    current = outerExpression(call);
  }
}

function usedInline(value: Node, source: Readonly<SourceCode>): boolean {
  const parent = parentOf(value);
  if (parent?.type === "CallExpression" && !parent.optional) {
    const factory = zodFactory(parent.callee, source);
    if (
      factory !== null &&
      ((parent.arguments[0] === value && (SINGLE_VALUE_COLLECTIONS.has(factory) || (factory === "record" && parent.arguments.length === 1))) ||
        (parent.arguments[1] === value && VALUE_SECOND_COLLECTIONS.has(factory)))
    ) {
      return true;
    }
  }
  if (parent?.type !== "Property" || parent.value !== value) return false;
  const shape = parentOf(parent);
  if (shape?.type !== "ObjectExpression") return false;
  const object = parentOf(outerExpression(shape));
  return object?.type === "CallExpression" &&
    (zodObjectShape(object, source) === shape || zodExtensionShape(object) === shape) &&
    zodObjectFields(shape).some(({ property }) => property === parent);
}

function refinement(method: ZodMethod, source: Readonly<SourceCode>): boolean {
  if (method.name === "refine" || method.name === "superRefine") return true;
  return method.name === "check" && method.call.arguments.some((argument) => {
    if (argument.type === "SpreadElement") return false;
    const check = unwrapExpression(argument);
    return check.type === "ArrowFunctionExpression" || check.type === "FunctionExpression" ||
      (check.type === "CallExpression" && CHECK_REFINEMENT_FACTORIES.has(zodFactory(check.callee, source) ?? ""));
  });
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      inlineRefinement: "Encode this check in the field schema or give the refined schema a reusable module-level name.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const text = context.sourceCode.text;
        return isGeneratedFile(context, text) || isTestFile(context) ? false : undefined;
      },
      CallExpression(node) {
        const member = unwrapExpression(node.callee);
        if (member.type !== "MemberExpression") return;
        const method = getPropertyName(member);
        if (method !== "refine" && method !== "superRefine" && method !== "check") return;
        const shapeMember = schemaTail(node, context.sourceCode);
        if (!usedInline(shapeMember, context.sourceCode)) return;
        const chain = zodSchemaChain(node, context.sourceCode);
        if (chain?.methods.find((link) => refinement(link, context.sourceCode))?.call !== node) return;
        const owner = outermostEnclosingFunction(shapeMember);
        if (owner !== undefined && (readsReceiver(shapeMember) || buildsLocalizedText(shapeMember) ||
          !closesOverNothing(context.sourceCode, shapeMember, owner, (id) => zodImportName(id, context.sourceCode) !== null))) return;
        context.report({ node: member.property, messageId: "inlineRefinement" });
      },
    };
  },
});
