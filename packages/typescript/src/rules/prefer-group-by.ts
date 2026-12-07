/** @fileoverview prefer-group-by — Group an iterable with Map.groupBy. */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { hasLocalValueBinding } from "../utils/has-local-value-binding.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable } from "../utils/static-string.js";

const NAME = "prefer-group-by";
const SUMMARY = "Group an iterable with Map.groupBy.";

interface GroupingLoop {
  readonly map: TsVariable;
  readonly item: TsVariable;
  readonly body: readonly ESTree.Statement[];
  readonly end: number;
}

type Argument = ESTree.CallExpression["arguments"][number];

function isGroupingLoop(loop: ESTree.ForOfStatement, source: Readonly<SourceCode>): boolean {
  if (loop.await || loop.body.type !== "BlockStatement" || loop.left.type !== "VariableDeclaration" || loop.left.kind !== "const") return false;
  const item = bindingOf(loop.left.declarations[0]?.id, source);
  const map = freshMap(loop, source);
  if (item === null || map === null) return false;
  const grouping = { map, item, body: loop.body.body, end: loop.range[1] };
  return grouping.body.some((statement, index) => hasBucketUpdate(grouping, statement, index, source));
}

function freshMap(loop: ESTree.ForOfStatement, source: Readonly<SourceCode>): TsVariable | null {
  const block = parentOf(loop);
  if (block?.type !== "BlockStatement") return null;
  const accumulator = constLocal(block.body[block.body.indexOf(loop) - 1]);
  if (accumulator?.value.type !== "NewExpression" || accumulator.value.arguments.length !== 0 ||
    accumulator.value.callee.type !== "Identifier" || accumulator.value.callee.name !== "Map" ||
    hasLocalValueBinding(source, accumulator.value.callee)) return null;
  return bindingOf(accumulator.id, source);
}

function hasBucketUpdate(group: GroupingLoop, statement: ESTree.Statement, position: number, source: Readonly<SourceCode>): boolean {
  const bucket = constLocal(statement);
  if (bucket === null) return false;
  const update = bucketUpdate(group, bucket, position);
  if (update === null || !cleanPrelude(group.body.slice(0, position))) return false;
  const { lookup, push, store, usesDefault } = update;
  const [getKey] = lookup.call.arguments;
  const [setKey, stored] = store.call.arguments;
  const key = bindingOf(getKey, source);
  if (key?.defs.length !== 1 || bindingOf(setKey, source) !== key ||
    key.references.some(reference => reference.isWrite() && !reference.init) ||
    bindingOf(push.call.arguments[0], source) !== group.item ||
    !storesBucketOrItem(stored, usesDefault, bucket.id, group.item, source)) return false;
  return ownsMapUpdates(group, lookup.receiver, store.receiver, source);
}

function bucketUpdate(group: GroupingLoop, bucket: NonNullable<ReturnType<typeof constLocal>>, position: number) {
  const value = bucket.value;
  const usesDefault = value.type === "LogicalExpression" && value.operator === "??" &&
    value.right.type === "ArrayExpression" && value.right.elements.length === 0;
  const lookup = method(usesDefault ? value.left : value, group.map.name, "get");
  if (lookup?.call.arguments.length !== 1) return null;
  const pair = pushAndSet(group, bucket.id.name, position, usesDefault);
  if (pair?.push?.call.arguments.length !== 1 || pair.store?.call.arguments.length !== 2) return null;
  return { lookup, push: pair.push, store: pair.store, usesDefault };
}

function pushAndSet(group: GroupingLoop, bucket: string, position: number, usesDefault: boolean) {
  const after = group.body[position + 1];
  if (usesDefault && group.body.length === position + 3) {
    return { push: method(after, bucket, "push"), store: method(group.body[position + 2], group.map.name, "set") };
  }
  if (!usesDefault && group.body.length === position + 2 && after?.type === "IfStatement" &&
    after.test.type === "Identifier" && after.test.name === bucket) {
    return {
      push: method(singleStatement(after.consequent), bucket, "push"),
      store: method(singleStatement(after.alternate), group.map.name, "set"),
    };
  }
  return null;
}

function storesBucketOrItem(value: Argument | undefined, usesDefault: boolean, bucket: Node, item: TsVariable, source: Readonly<SourceCode>): boolean {
  if (usesDefault) {
    const binding = bindingOf(bucket, source);
    return binding !== null && bindingOf(value, source) === binding;
  }
  return value?.type === "ArrayExpression" && value.elements.length === 1 && bindingOf(value.elements[0], source) === item;
}

function cleanPrelude(statements: readonly ESTree.Statement[]): boolean {
  return statements.every((statement, position) => {
    if (constLocal(statement) !== null) return true;
    if (position !== 0 || statement.type !== "IfStatement" || statement.alternate !== null) return false;
    const guard = singleStatement(statement.consequent);
    return guard?.type === "ContinueStatement" && guard.label == null;
  });
}

function ownsMapUpdates(group: GroupingLoop, lookup: Node, store: Node, source: Readonly<SourceCode>): boolean {
  if (bindingOf(lookup, source) !== group.map || bindingOf(store, source) !== group.map) return false;
  const scope = group.map.scope.variableScope;
  return group.map.references.every(reference => reference.init === true || reference.identifier === lookup ||
    reference.identifier === store || reference.identifier.range[0] > group.end && reference.from.variableScope === scope);
}

function bindingOf(node: Node | null | undefined, source: Readonly<SourceCode>): TsVariable | null {
  return node?.type === "Identifier" ? findVariable(source.getScope(node), node.name) : null;
}

function constLocal(node: Node | undefined) {
  const candidate = node?.type === "VariableDeclaration" ? node.declarations[0] : undefined;
  return node?.type === "VariableDeclaration" && node.kind === "const" && node.declarations.length === 1 &&
    candidate?.id.type === "Identifier" && candidate.init !== null ? { id: candidate.id, value: candidate.init } : null;
}

function singleStatement(statement: ESTree.Statement | null) {
  return statement?.type === "BlockStatement" ? statement.body.length === 1 ? statement.body[0] : undefined : statement;
}

function method(input: Node | null | undefined, owner: string, name: string) {
  const call = input?.type === "ExpressionStatement" ? input.expression : input;
  if (call?.type !== "CallExpression" || call.optional || call.callee.type !== "MemberExpression" ||
    call.callee.optional || call.callee.computed || call.callee.object.type !== "Identifier" ||
    call.callee.object.name !== owner || call.callee.property.name !== name) return null;
  return { call, receiver: call.callee.object };
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: { group: "Group these items with Map.groupBy and a key selector." },
  },
  createOnce(context) {
    return {
      before() {
        const path = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(path) || isGeneratedFile(path, context.sourceCode.text)) return false;
        return undefined;
      },
      ForOfStatement(node) {
        if (isGroupingLoop(node, context.sourceCode)) context.report({ node, messageId: "group" });
      },
    };
  },
});
