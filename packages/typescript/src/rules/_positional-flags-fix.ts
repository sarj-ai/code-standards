/** @fileoverview _positional-flags-fix — name every argument of a function that only this file can call. */

import type { FixFn } from "@oxlint/plugins";

import type { ESTree, Identifier, Node, SourceCode } from "../types.js";
import { parentOf } from "../utils/ast.js";
import { findVariable } from "../utils/static-string.js";

/** Types that need parentheses inside a union. */
const LOOSE_TYPES: ReadonlySet<string> = new Set(["TSConditionalType", "TSConstructorType", "TSFunctionType"]);

const PREDICATE_TYPES: ReadonlySet<string> = new Set([
  "BinaryExpression", "CallExpression", "LogicalExpression", "UnaryExpression",
]);

interface NamedParameter {
  readonly name: string;
  readonly isOptional: boolean;
  readonly binding: string;
  readonly member: string;
}

/**
 * Turn all parameters into one destructured object, and each direct call into an object literal with the
 * same order. Moving every argument keeps their evaluation order; any other use of the function has no fix.
 */
export function positionalFlagsFix(node: Node, sourceCode: Readonly<SourceCode>, filename: string): FixFn | null {
  if (
    (node.type !== "FunctionDeclaration" && node.type !== "ArrowFunctionExpression") || node.typeParameters ||
    !/\.[cm]?tsx?$/u.test(filename) || !sourceCode.ast.body.some(isModuleSyntax)
  )
    return null;
  const parameters = node.params.map((parameter) => namedParameter(parameter, sourceCode));
  const name = privateName(node);
  const first = node.params[0];
  const last = node.params.at(-1);
  if (name === null || first === undefined || last === undefined || !parameters.every((parameter) => parameter !== null)) return null;
  const list = { range: [first.range[0], last.range[1]] } as const;
  if (hasComment(sourceCode, list.range) || readsArguments(node, sourceCode) || hasDirective(node) || mayInferPredicate(node))
    return null;
  const variable = findVariable(sourceCode.getScope(name), name.name);
  if (variable?.defs.length !== 1 || variable.defs[0]?.name !== name) return null;
  const calls: ESTree.CallExpression[] = [];
  for (const reference of variable.references) {
    if (reference.init === true) continue;
    const call = parentOf(reference.identifier);
    if (call?.type !== "CallExpression" || call.callee !== reference.identifier || !isNameable(call, parameters, sourceCode)) return null;
    calls.push(call);
  }
  const bindings = parameters.map((parameter) => parameter.binding).join(", ");
  const members = parameters.map((parameter) => parameter.member).join("; ");
  return (fixer) => [
    fixer.replaceTextRange([...list.range], `{ ${bindings} }: { ${members} }`),
    ...calls.flatMap((call) => [
      ...call.arguments.map((argument, index) => {
        const key = parameters[index]?.name ?? "";
        const label = argument.type === "Identifier" && argument.name === key ? "" : `${key}: `;
        return fixer.insertTextBefore(argument, `${index === 0 ? "{ " : ""}${label}`);
      }),
      ...call.arguments.slice(-1).map((argument) => fixer.insertTextAfter(argument, " }")),
    ]),
  ];
}

function isModuleSyntax(statement: Node): boolean {
  return statement.type === "ImportDeclaration" || statement.type.startsWith("Export");
}

function namedParameter(parameter: Node, sourceCode: Readonly<SourceCode>): NamedParameter | null {
  const target = parameter.type === "AssignmentPattern" ? parameter.left : parameter;
  // TypeScript allows an unused `_name` as a parameter but not as an object binding; this covers `__proto__` too.
  if (target.type !== "Identifier" || target.name === "this" || target.name.startsWith("_")) return null;
  const { name } = target;
  const value = parameter.type === "AssignmentPattern" ? parameter.right : null;
  const annotation = target.typeAnnotation?.typeAnnotation;
  // Only a literal default is independent of the other parameters, and only a boolean one shows its type.
  const isPlain = annotation ? value === null || value.type === "Literal" : value?.type === "Literal" && typeof value.value === "boolean";
  if (!isPlain) return null;
  const text = annotation ? sourceCode.getText(annotation) : "boolean";
  // An object type cannot hold `this` or read a binding of its own pattern, and a binding with a default excludes undefined.
  if (/\b(?:this|typeof)\b/u.test(text) || (value !== null && /\bundefined\b/u.test(text))) return null;
  const type = annotation && LOOSE_TYPES.has(annotation.type) ? `(${text})` : text;
  const isOptional = value !== null || Boolean(target.optional);
  return {
    name,
    isOptional,
    binding: value === null ? name : `${name} = ${sourceCode.getText(value)}`,
    member: isOptional ? `${name}?: ${type} | undefined` : `${name}: ${type}`,
  };
}

/** The name of a function that no other module can import or replace. */
function privateName(node: ESTree.Function | ESTree.ArrowFunctionExpression): Identifier | null {
  const parent = parentOf(node);
  if (node.type === "FunctionDeclaration")
    return parent?.type === "Program" || parent?.type === "BlockStatement" ? node.id : null;
  if (parent?.type !== "VariableDeclarator" || parent.id.type !== "Identifier" || parent.id.typeAnnotation) return null;
  const declaration = parentOf(parent);
  return declaration?.type === "VariableDeclaration" && declaration.kind === "const" &&
    parentOf(declaration)?.type !== "ExportNamedDeclaration" ? parent.id : null;
}

function isNameable(
  call: ESTree.CallExpression,
  parameters: readonly NamedParameter[],
  sourceCode: Readonly<SourceCode>,
): boolean {
  const required = parameters.findLastIndex((parameter) => !parameter.isOptional) + 1;
  return call.arguments.length >= Math.max(required, 1) && call.arguments.length <= parameters.length &&
    call.arguments.every((argument) => {
      const before = sourceCode.getTokenBefore(argument);
      const after = sourceCode.getTokenAfter(argument);
      // Text inserted inside `(value)` would split the parentheses.
      return argument.type !== "SpreadElement" && (after?.value === "," || after?.value === ")") &&
        (before?.value === "," || (before?.value === "(" && argument === call.arguments[0])) &&
        !(before.value === "(" && sourceCode.getTokenBefore(before)?.value === "(");
    });
}

function hasComment(sourceCode: Readonly<SourceCode>, [start, end]: readonly [number, number]): boolean {
  return sourceCode.getAllComments().some((comment) => comment.range[0] >= start && comment.range[1] <= end);
}

function readsArguments(node: ESTree.Function | ESTree.ArrowFunctionExpression, sourceCode: Readonly<SourceCode>): boolean {
  return node.type === "FunctionDeclaration" && /\barguments\b/u.test(sourceCode.getText(node));
}

/** A function with its own directive, such as "use strict" or "use server", keeps its parameter list. */
function hasDirective(node: ESTree.Function | ESTree.ArrowFunctionExpression): boolean {
  const first = node.body?.type === "BlockStatement" ? node.body.body[0] : undefined;
  return first?.type === "ExpressionStatement" && first.directive != null;
}

/** TypeScript infers `value is T` from a returned test of a parameter, but not of a destructured binding. */
function mayInferPredicate(node: ESTree.Function | ESTree.ArrowFunctionExpression): boolean {
  if (node.returnType || !node.body) return false;
  const last = node.body.type === "BlockStatement" ? node.body.body.at(-1) : undefined;
  const result = node.body.type === "BlockStatement" ? (last?.type === "ReturnStatement" ? last.argument : null) : node.body;
  return result !== null && PREDICATE_TYPES.has(result.type);
}
