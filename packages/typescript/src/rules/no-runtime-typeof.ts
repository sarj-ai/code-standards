/**
 * @fileoverview no-runtime-typeof — prefer Zod boundary schemas or discriminated unions over runtime typeof checks.
 *
 * Port of the 18.x `no-runtime-typeof` rule. Same algorithm; the
 * generated-file, test-file and AST-tooling gates run in `before()`.
 *
 * Examples: https://github.com/sarj-ai/code-standards/blob/main/packages/typescript/tests/rules/no-runtime-typeof.test.ts
 */

import type { VisitorWithHooks } from "@oxlint/plugins";

import type { ESTree, Identifier, Node, SourceCode } from "../types.js";
import { defineRule } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { hasLocalValueBinding } from "../utils/has-local-value-binding.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable } from "../utils/static-string.js";

const NAME = "no-runtime-typeof";
const EQUALITY_OPERATORS: ReadonlySet<string> = new Set(["===", "!==", "==", "!="]);
// Lint rules and code generators read primitive AST literal values; that union is the framework's contract.
const AST_TOOLING_IMPORT = /^(?:(?:@oxlint\/plugins|eslint|typescript|oxc-parser)(?:\/|$)|@typescript-eslint\/|@babel\/)/u;
const PRIMITIVE_TYPES: ReadonlySet<string> = new Set([
  "TSStringKeyword", "TSNumberKeyword", "TSBooleanKeyword", "TSBigIntKeyword", "TSSymbolKeyword", "TSLiteralType",
]);
const OPEN_TYPES: ReadonlySet<string> = new Set(["TSUnknownKeyword", "TSAnyKeyword"]);

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Prefer Zod boundary schemas or discriminated unions over runtime typeof checks.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      runtimeTypeof:
        "Replace runtime typeof with a specific Zod schema at the boundary or an explicit discriminated union. Explain a required raw-parser or generic-utility check in a local suppression.",
    },
  },
  createOnce(context): VisitorWithHooks {
    return {
      before(): boolean | void {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, context.sourceCode.text) ||
          importsAstTooling(context.sourceCode.ast)) return false;
      },
      UnaryExpression(node): void {
        if (node.operator !== "typeof") return;
        const probe = outerExpression(node);
        const parent = parentOf(probe);
        const argument = unwrapExpression(node.argument);
        const compared = parent?.type === "BinaryExpression" && EQUALITY_OPERATORS.has(parent.operator)
          ? unwrapExpression(parent.left === probe ? parent.right : parent.left) : null;
        const literal = compared?.type === "Literal" ? compared.value : null;
        // A callable-versus-value check has no schema or discriminator equivalent.
        if (literal === "function" || (argument.type === "Identifier" && ((literal === "undefined" &&
          !hasLocalValueBinding(context.sourceCode, argument, context.languageOptions.sourceType)) ||
          narrowsDeclaredPrimitive(context.sourceCode, argument)))) return;
        context.report({ node, messageId: "runtimeTypeof" });
      },
    };
  },
});

function importsAstTooling(program: ESTree.Program): boolean {
  return program.body.some(statement => statement.type === "ImportDeclaration" && AST_TOOLING_IMPORT.test(statement.source.value));
}

/** Narrowing a declared primitive union, or a primitive type predicate's parameter, follows an existing contract. */
function narrowsDeclaredPrimitive(source: SourceCode, argument: Identifier): boolean {
  const definition = findVariable(source.getScope(argument), argument.name)?.defs[0];
  if (definition?.name.type !== "Identifier") return false;
  const declared = declaredType(definition.name);
  const members = declared === null ? [] : declared.type === "TSUnionType" ? declared.types : [declared];
  if (members.some(member => OPEN_TYPES.has(member.type))) return false;
  if (members.length > 1 && members.some(member => PRIMITIVE_TYPES.has(member.type))) return true;
  return declared !== null && definition.type === "Parameter" && primitivePredicate(definition.node, definition.name.name);
}

/** The same-file annotation of a parameter, variable or destructured property binding. */
function declaredType(binding: ESTree.BindingIdentifier): ESTree.TSType | null {
  if (binding.typeAnnotation) return binding.typeAnnotation.typeAnnotation;
  let current: Node = binding;
  if (parentOf(current)?.type === "AssignmentPattern") current = parentOf(current) as Node;
  const property = parentOf(current);
  const pattern = property === null ? null : parentOf(property);
  if (property?.type !== "Property" || pattern?.type !== "ObjectPattern" || !pattern.typeAnnotation) return null;
  return propertyType(pattern.typeAnnotation.typeAnnotation, keyName(property));
}

function keyName(property: Node): string | null {
  return property.type === "Property" && !property.computed && property.key.type === "Identifier" ? property.key.name : null;
}

function propertyType(type: ESTree.TSType, name: string | null): ESTree.TSType | null {
  const literals = type.type === "TSIntersectionType" ? type.types : [type];
  for (const literal of literals) {
    if (literal.type !== "TSTypeLiteral") continue;
    const member = literal.members.find(item =>
      item.type === "TSPropertySignature" && !item.computed && item.key.type === "Identifier" && item.key.name === name);
    if (member?.type === "TSPropertySignature" && member.typeAnnotation) return member.typeAnnotation.typeAnnotation;
  }
  return null;
}

function primitivePredicate(owner: Node, parameter: string): boolean {
  if (owner.type !== "FunctionDeclaration" && owner.type !== "FunctionExpression" && owner.type !== "ArrowFunctionExpression") return false;
  const predicate = owner.returnType?.typeAnnotation;
  if (predicate?.type !== "TSTypePredicate" || predicate.parameterName.type !== "Identifier" ||
    predicate.parameterName.name !== parameter || !predicate.typeAnnotation) return false;
  const asserted = predicate.typeAnnotation.typeAnnotation;
  return (asserted.type === "TSUnionType" ? asserted.types : [asserted]).every(member => PRIMITIVE_TYPES.has(member.type));
}
