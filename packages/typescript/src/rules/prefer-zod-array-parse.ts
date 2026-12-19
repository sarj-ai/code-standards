/** @fileoverview prefer-zod-array-parse — declare collection validation once for a homogeneous batch. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer, writtenMember } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";
import { isZodModule } from "../utils/zod.js";
import { zodFactory, zodImportName, zodSchemaChain } from "./_zod-schema.js";

const NAME = "prefer-zod-array-parse";
const SUMMARY = "Validate a homogeneous Zod batch with a collection schema.";

interface ParseCallback {
  readonly schema: Node;
  readonly value: Node;
}

function parseCallback(input: Node, source: Readonly<SourceCode>): ParseCallback | null {
  const callback = unwrapExpression(input);
  if ((callback.type !== "ArrowFunctionExpression" && callback.type !== "FunctionExpression") ||
    callback.async || ("generator" in callback && callback.generator) || callback.params.length !== 1) return null;
  const [parameter] = callback.params;
  if (parameter?.type !== "Identifier") return null;
  const expression = parsedValue(callback);
  if (expression === null) return null;
  const parsed = throwingParse(expression, source);
  if (parsed === null) return null;
  const value = unwrapExpression(parsed.value);
  return value.type === "Identifier" && value.name === parameter.name && schemaProven(parsed.schema, source)
    ? parsed : null;
}

function parsedValue(callback: ESTree.ArrowFunctionExpression | ESTree.Function): Node | null {
  if (callback.body === null) return null;
  const body = unwrapExpression(callback.body);
  if (body.type !== "BlockStatement") return body;
  const [statement] = body.body;
  return body.body.length === 1 && statement?.type === "ReturnStatement" ? statement.argument : null;
}

function throwingParse(expression: Node, source: Readonly<SourceCode>): ParseCallback | null {
  const call = unwrapExpression(expression);
  if (call.type !== "CallExpression" || call.optional) return null;
  const head = unwrapExpression(call.callee);
  const [first, second] = call.arguments;
  if (first === undefined || first.type === "SpreadElement") return null;
  if (call.arguments.length === 2 && second !== undefined && second.type !== "SpreadElement" &&
    zodFactory(head, source) === "parse") return { schema: first, value: second };
  return call.arguments.length === 1 && head.type === "MemberExpression" && !head.optional &&
    getPropertyName(head) === "parse" ? { schema: head.object, value: first } : null;
}

function schemaProven(expression: Node, source: Readonly<SourceCode>): boolean {
  let value = unwrapExpression(expression);
  while (value.type === "Identifier") {
    const local = stableConstInitializer(source, value);
    if (local === null || local.variable.references.some(({ identifier }) => {
      const member = parentOf(outerExpression(identifier));
      return member?.type === "MemberExpression" && writtenMember(member);
    })) return false;
    value = unwrapExpression(local.value);
  }
  return zodSchemaChain(value, source) !== null;
}

/** Literal inputs and a stock primitive schema cannot change the failure path or callback effects. */
function replacement(
  node: ESTree.CallExpression, input: Node, schema: Node, source: Readonly<SourceCode>,
): string | null {
  if (input.type !== "ArrayExpression" || input.elements.length === 0 ||
    !firstModuleInitializer(node, source) || source.getCommentsInside(node).length !== 0) return null;
  const chain = zodSchemaChain(schema, source);
  if (chain === null || chain.methods.length !== 0 || chain.base.arguments.length !== 0 ||
    (chain.factory !== "string" && chain.factory !== "boolean") ||
    chain.base.callee.type !== "MemberExpression" || chain.base.callee.computed ||
    zodImportName(chain.base.callee.object, source) !== "z") return null;
  const allValid = input.elements.every((element) => element?.type === "Literal" && typeof element.value === chain.factory);
  if (!allValid) return null;
  const namespace = source.getText(chain.base.callee.object);
  return `${namespace}.array(${source.getText(schema)}).parse(${source.getText(input)})`;
}

function firstModuleInitializer(node: ESTree.CallExpression, source: Readonly<SourceCode>): boolean {
  const expression = outerExpression(node);
  const declarator = parentOf(expression);
  if (declarator?.type !== "VariableDeclarator" || declarator.init !== expression) return false;
  const declaration = parentOf(declarator);
  if (declaration?.type !== "VariableDeclaration" || declaration.declarations.length !== 1) return false;
  const owner = parentOf(declaration);
  const statement = owner?.type === "ExportNamedDeclaration" ? owner : declaration;
  return source.ast.body.find((item) => item.type !== "ImportDeclaration") === statement &&
    source.ast.body.every((item) => item.type !== "ImportDeclaration" || isZodModule(item.source.value));
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    fixable: "code",
    messages: {
      batchParse: "Validate the collection with a named Zod array schema. Review issue paths and the batch rejection policy.",
    },
  },
  createOnce(context) {
    return {
      before() {
        return isGeneratedFile(context, context.sourceCode.text) || isTestFile(context) ? false : undefined;
      },
      CallExpression(node) {
        const member = unwrapExpression(node.callee);
        if (node.optional || member.type !== "MemberExpression" || member.optional) return;
        const method = getPropertyName(member);
        if (method === "from") {
          const receiver = unwrapExpression(member.object);
          const [, mapper] = node.arguments;
          if (
            node.arguments.length === 2 &&
            receiver.type === "Identifier" &&
            receiver.name === "Array" &&
            mapper !== undefined &&
            mapper.type !== "SpreadElement" &&
            parseCallback(mapper, context.sourceCode) !== null
          ) {
            context.report({ node, messageId: "batchParse" });
          }
          return;
        }
        const [mapper] = node.arguments;
        if (node.arguments.length !== 1 || mapper === undefined || mapper.type === "SpreadElement" || method !== "map") return;
        const parsed = parseCallback(mapper, context.sourceCode);
        if (parsed === null) return;
        const text = replacement(node, member.object, parsed.schema, context.sourceCode);
        if (text === null) context.report({ node, messageId: "batchParse" });
        else context.report({ node, messageId: "batchParse", fix: (fixer) => fixer.replaceText(node, text) });
      },
    };
  },
});
