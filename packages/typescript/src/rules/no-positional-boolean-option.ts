/** @fileoverview no-positional-boolean-option — Name defaulted boolean options at local call sites. */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { hasSideEffect } from "../utils/has-side-effect.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable } from "../utils/static-string.js";
import { positionalFlagsFix } from "./_positional-flags-fix.js";
import { secondBoolean } from "./no-adjacent-boolean-parameters.js";
import { singleStatementSelection } from "./no-boolean-selector-parameter.js";

const NAME = "no-positional-boolean-option";
type Callable = ESTree.Function | ESTree.ArrowFunctionExpression;

function booleanLiteral(node: Node): boolean {
  return node.type === "Literal" && typeof node.value === "boolean";
}

/** A logical right operand may just supply data. Follow it to the enclosing test. */
function controlsBranch(identifier: Identifier): boolean {
  let value = outerExpression(identifier);
  for (let parent = parentOf(value); parent !== null; parent = parentOf(value)) {
    if (parent.type === "LogicalExpression" && parent.operator !== "??") {
      if (parent.left === value) return true;
    } else if (parent.type !== "UnaryExpression" || parent.operator !== "!") {
      return (parent.type === "IfStatement" || parent.type === "ConditionalExpression") && parent.test === value;
    }
    value = outerExpression(parent);
  }
  return false;
}

/** Leave single-statement action selection to the typed selector rule. */
function selectsAction(node: Callable, flag: Identifier, source: SourceCode): boolean {
  const body = node.body;
  const selection = body?.type === "BlockStatement"
    ? body.body.length === 1 && singleStatementSelection(body.body[0])
    : body?.type === "ConditionalExpression" && body;
  if (!selection || selection.alternate === null) return false;
  const test = selection.test.type === "UnaryExpression" && selection.test.operator === "!" ? selection.test.argument : selection.test;
  return test.type === "Identifier" && test.name === flag.name &&
    (hasSideEffect(selection.consequent, source) || hasSideEffect(selection.alternate, source));
}

function localCalls(node: Callable, source: SourceCode): ESTree.CallExpression[] {
  const name = localName(node);
  if (name === null) return [];
  const binding = findVariable(source.getScope(name), name.name);
  if (binding?.defs.length !== 1 || binding.defs[0]?.name !== name) return [];
  const calls: ESTree.CallExpression[] = [];
  for (const reference of binding.references) {
    if (reference.init === true) continue;
    const call = parentOf(reference.identifier);
    if (call?.type !== "CallExpression" || call.callee !== reference.identifier) return [];
    calls.push(call);
  }
  return calls;
}

function localName(node: Callable): Identifier | null {
  if (node.type === "FunctionDeclaration") return node.id;
  const parent = parentOf(node);
  if (parent?.type !== "VariableDeclarator" || parent.id.type !== "Identifier" || parent.id.typeAnnotation) return null;
  const declaration = parentOf(parent);
  return declaration?.type === "VariableDeclaration" && declaration.kind === "const" ? parent.id : null;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Name defaulted boolean options at local call sites.", url: docsUrl(NAME) },
    schema: [],
    fixable: "code",
    messages: {
      noPositionalBooleanOption: 'This boolean controls a branch. Consider naming "{{name}}" in an options object so the call shows its role.',
    },
  },
  createOnce(context) {
    function check(node: Callable): void {
      const index = node.params.findIndex((parameter) => parameter.type === "AssignmentPattern" && booleanLiteral(parameter.right));
      if (index < 1 || secondBoolean(node) || node.returnType?.typeAnnotation.type === "TSTypePredicate") return;
      const first = node.params[0];
      if (first?.type === "Identifier" && first.name === "this") return;
      const option = node.params[index];
      if (option?.type !== "AssignmentPattern" || option.left.type !== "Identifier") return;
      const flag = option.left;
      if (flag.typeAnnotation && flag.typeAnnotation.typeAnnotation.type !== "TSBooleanKeyword") return;
      const source = context.sourceCode;
      const calls = localCalls(node, source);
      const call = calls.find(({ arguments: args }) => {
        const argument = args[index];
        return argument !== undefined && booleanLiteral(unwrapExpression(argument)) &&
          !args.slice(0, index).some((item) => item.type === "SpreadElement");
      });
      if (!call || selectsAction(node, flag, source)) return;
      const binding = findVariable(source.getScope(flag), flag.name);
      if (binding?.defs.length !== 1 || binding.defs[0]?.name !== flag ||
        binding.references.some((reference) => reference.isWrite() && reference.init !== true) ||
        !binding.references.some(({ identifier }) => controlsBranch(identifier))) return;

      // Omitted fields can be inherited. Moving anonymous functions to object fields can give them names.
      const simple = node.returnType &&
        node.params.every((param) => param === option || param.type === "Identifier" && !param.optional) &&
        calls.every((site) => site.arguments.length === node.params.length &&
          source.getCommentsInside(site).length === 0 &&
          site.arguments.every((item) => item.type === "Identifier" || item.type === "Literal"));
      // An inferred predicate can disappear after destructuring. Preserve parameter documentation and dynamic calls.
      const fix = simple && !/\\u|\beval\b|@(?:param|arg|argument)\b/iu.test(source.text)
        ? positionalFlagsFix(node, source, context.filename) : null;
      context.report({
        node: call.arguments[index]!,
        messageId: "noPositionalBooleanOption",
        data: { name: flag.name },
        ...(fix !== null && { fix }),
      });
    }

    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text);
      },
      FunctionDeclaration: check,
      FunctionExpression: check,
      ArrowFunctionExpression: check,
    };
  },
});
