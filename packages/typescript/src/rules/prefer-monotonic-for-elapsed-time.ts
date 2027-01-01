/**
 * @fileoverview prefer-monotonic-for-elapsed-time — Measure elapsed time with a monotonic clock rather than wall-clock timestamps.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsReference } from "../types.js";
import { directArgumentCall, isFunction, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isLoop, type Loop } from "../utils/loop-flow.js";
import { nativeRuntimeUnchanged } from "../utils/native-runtime-unchanged.js";
import { isGeneratedFile } from "../utils/paths.js";
import { enclosingFunction, stableConstInitializer, stableValueBinding, typeOnlyReference } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";
import { importedTestMockNamespace, runtimeNamedImport } from "../utils/test-mock-provenance.js";
import { fieldClockStart, refClockStart } from "./_held-clock-start.js";

const NAME = "prefer-monotonic-for-elapsed-time";

function wallClock(input: Node, source: SourceCode): boolean {
  const node = unwrapExpression(input);
  if (node.type !== "CallExpression" || node.optional || node.arguments.length !== 0) return false;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== "now") return false;
  const owner = unwrapExpression(callee.object);
  return owner.type === "Identifier" && owner.name === "Date" &&
    !findVariable(source.getScope(owner), owner.name)?.defs.length;
}

function wallClockDeadline(input: Node, source: SourceCode): boolean {
  const node = unwrapExpression(input);
  return node.type === "BinaryExpression" && node.operator === "+" && (
    wallClock(node.left, source) && numericDuration(node.right, source) ||
    wallClock(node.right, source) && numericDuration(node.left, source)
  );
}

function numericDuration(input: Node, source: SourceCode): boolean {
  const node = unwrapExpression(input);
  if (numericLiteral(node)) return true;
  if (node.type !== "Identifier") return false;
  const initializer = stableConstInitializer(source, node);
  if (initializer !== null) return numericLiteral(initializer.value);
  const binding = findVariable(source.getScope(node), node.name);
  const definition = binding?.defs[0];
  return binding !== null && binding.defs.length === 1 && definition?.type === "Parameter" &&
    definition.name.type === "Identifier" && !definition.name.optional &&
    definition.name.typeAnnotation?.typeAnnotation.type === "TSNumberKeyword" && stableValueBinding(binding);
}

function numericLiteral(input: Node): boolean {
  const node = unwrapExpression(input);
  return node.type === "Literal" && typeof node.value === "number";
}

function deadlineReads(
  declaration: ESTree.VariableDeclarator,
  reads: readonly TsReference[],
  source: SourceCode,
): boolean {
  const owner = enclosingFunction(declaration);
  if (owner === null) return false;
  let boundsLoop = false;
  for (const { identifier } of reads) {
    if (enclosingFunction(identifier) !== owner) return false;
    const value = outerExpression(identifier);
    const read = parentOf(value);
    if (read?.type !== "BinaryExpression") return false;
    if (read.operator === "-" && read.left === value && wallClock(read.right, source)) continue;
    const other = read.left === value ? read.right : read.left;
    if (!(read.operator === "<" || read.operator === "<=" || read.operator === ">" || read.operator === ">=") ||
      !wallClock(other, source)) return false;
    const loop = boundedLoop(read);
    if (loop === null || !(declaration.range[1] <= loop.range[0] ||
      loop.type === "ForStatement" && loop.init === parentOf(declaration))) return false;
    boundsLoop = true;
  }
  return boundsLoop;
}

function boundedLoop(comparison: ESTree.BinaryExpression): Loop | null {
  let condition = outerExpression(comparison);
  let owner = parentOf(condition);
  while (owner?.type === "LogicalExpression" && owner.operator !== "??") {
    condition = outerExpression(owner);
    owner = parentOf(condition);
  }
  if (owner?.type === "IfStatement" && owner.test === condition) return exitedLoop(owner);
  if ((owner?.type === "WhileStatement" || owner?.type === "DoWhileStatement" || owner?.type === "ForStatement") &&
    owner.test === condition) return owner;
  return null;
}

function exitedLoop(statement: ESTree.IfStatement): Loop | null {
  const branch = statement.consequent;
  const exit = branch.type === "BlockStatement" && branch.body.length === 1 ? branch.body[0] : branch;
  const breaks = exit?.type === "BreakStatement" && exit.label === null;
  if (exit?.type !== "ReturnStatement" && !breaks) return null;
  for (let owner = parentOf(statement); owner !== null; owner = parentOf(owner)) {
    if (isFunction(owner) || breaks && owner.type === "SwitchStatement" ||
      owner.type === "TryStatement" && owner.finalizer !== null) return null;
    if (isLoop(owner)) return owner.type === "ForInStatement" || owner.type === "ForOfStatement" ? null : owner;
  }
  return null;
}

function isVitestTestCallback(node: Node, source: SourceCode): boolean {
  for (let owner = parentOf(node); owner !== null; owner = parentOf(owner)) {
    if (owner.type === "FunctionDeclaration") return false;
    if (owner.type !== "ArrowFunctionExpression" && owner.type !== "FunctionExpression") continue;
    const call = directArgumentCall(owner);
    if (call === null) return false;
    const callee = unwrapExpression(call.callee);
    if (callee.type !== "Identifier") return false;
    const imported = runtimeNamedImport(source, callee);
    if (imported !== null) return imported.module === "vitest" && (imported.name === "it" || imported.name === "test");
    const binding = findVariable(source.getScope(callee), callee.name);
    return (callee.name === "it" || callee.name === "test") && !binding?.defs.length &&
      !binding?.references.some(reference => reference.isWrite());
  }
  return false;
}

function fakesDate(options: Node | undefined): boolean {
  if (options === undefined) return true;
  const config = unwrapExpression(options);
  if (config.type !== "ObjectExpression") return false;
  const property = config.properties.findLast(item => {
    const name = getPropertyName(item);
    return name === null || name === "toFake";
  });
  if (property === undefined) return true;
  if (property.type !== "Property" || property.kind !== "init" || getPropertyName(property) !== "toFake") return false;
  const clocks = unwrapExpression(property.value);
  return clocks.type === "ArrayExpression" && clocks.elements.some(element => staticString(element) === "Date");
}

function fileFakesDate(source: SourceCode): boolean {
  return source.ast.body.some(statement => statement.type === "ImportDeclaration" && statement.source.value === "vitest" &&
    source.getDeclaredVariables(statement).some(binding => binding.references.some(({ identifier }) => {
      const receiver = outerExpression(identifier);
      const member = parentOf(receiver);
      if (member?.type !== "MemberExpression" || member.object !== receiver || member.optional ||
        getPropertyName(member) !== "useFakeTimers") return false;
      const callee = outerExpression(member);
      const call = parentOf(callee);
      return call?.type === "CallExpression" && call.callee === callee && !call.optional &&
        importedTestMockNamespace(source, identifier) === "vitest" && fakesDate(call.arguments[0]);
    })));
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: 'Measure elapsed time with a monotonic clock rather than wall-clock timestamps.', url: docsUrl(NAME) },
    schema: [],
    messages: { preferMonotonicForElapsedTime: 'Measure elapsed time with a monotonic clock rather than wall-clock timestamps.' },
  },
  createOnce(context) {
    let usesFakeDate: boolean | undefined;
    const reportHeldStart = (start: Node | null): void => {
      if (start === null || !nativeRuntimeUnchanged(context.sourceCode, "Date") ||
        (usesFakeDate ??= fileFakesDate(context.sourceCode))) return;
      context.report({ node: start, messageId: "preferMonotonicForElapsedTime" });
    };
    return {
      before() {
        usesFakeDate = undefined;
        if (isGeneratedFile({ filename: context.filename, cwd: context.cwd }, context.sourceCode.text)) return false;
        return undefined;
      },
      PropertyDefinition(node: ESTree.PropertyDefinition) {
        reportHeldStart(fieldClockStart(node, context.sourceCode, wallClock));
      },
      VariableDeclarator(node: ESTree.VariableDeclarator) {
        reportHeldStart(refClockStart(node, context.sourceCode, wallClock));
        const declaration = parentOf(node);
        if (node.id.type !== "Identifier" || node.init === null || declaration?.type !== "VariableDeclaration" ||
          declaration.kind !== "const" || parentOf(declaration)?.type === "ExportNamedDeclaration") return;
        const source = context.sourceCode;
        const isStart = wallClock(node.init, source);
        if (!isStart && !wallClockDeadline(node.init, source)) return;
        const binding = findVariable(source.getScope(node.id), node.id.name);
        if (binding === null || binding.defs.length !== 1 || !stableValueBinding(binding)) return;
        const reads = binding.references.filter(reference => reference.isRead() && !typeOnlyReference(reference));
        const elapsedOnly = isStart ? reads.length > 0 && reads.every(reference => {
          const value = outerExpression(reference.identifier);
          const parent = parentOf(value);
          return parent?.type === "BinaryExpression" && parent.operator === "-" && parent.right === value &&
            wallClock(parent.left, source);
        }) : deadlineReads(node, reads, source);
        if (!elapsedOnly || !nativeRuntimeUnchanged(source, "Date") ||
          isVitestTestCallback(node, source) && (usesFakeDate ??= fileFakesDate(source))) return;
        context.report({ node: node.init, messageId: "preferMonotonicForElapsedTime" });
      },
    };
  },
});
