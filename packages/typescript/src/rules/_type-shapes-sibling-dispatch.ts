/** @fileoverview _type-shapes-sibling-dispatch — Find terminal sibling ifs that use one stable discriminant. */

import type { ESTree, Node, SourceCode, TsVariable } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, staticString } from "../utils/static-string.js";

interface DispatchArm {
  readonly binding: TsVariable;
  readonly subject: string;
  readonly value: string;
}

interface Match {
  readonly first: ESTree.IfStatement;
  readonly subject: string;
}

export function typeShapesSiblingDispatch(node: ESTree.BlockStatement, source: SourceCode): readonly Match[] {
  const found: Match[] = [];
  const values = new Set<string>();
  let first: ESTree.IfStatement | undefined;
  let subject: DispatchArm | undefined;

  function flush(): void {
    if (first !== undefined && subject !== undefined && values.size >= 3)
      found.push({ first, subject: subject.subject });
    first = undefined;
    subject = undefined;
    values.clear();
  }

  for (const statement of node.body) {
    if (statement.type !== "IfStatement" || statement.alternate !== null) { flush(); continue; }
    const next = arm(statement, source);
    if (next === null) { flush(); continue; }
    if (subject?.binding !== next.binding) {
      flush();
      first = statement;
      subject = next;
    }
    values.add(next.value);
  }
  flush();
  return found;
}

function arm(node: ESTree.IfStatement, source: SourceCode): DispatchArm | null {
  if (!terminalBranch(node.consequent)) return null;
  const test = unwrapExpression(node.test);
  if (test.type !== "BinaryExpression" || test.operator !== "===") return null;
  const right = staticString(test.right);
  const value = right ?? staticString(test.left);
  const selector = stableSubject(right === null ? test.right : test.left, source);
  return value === null || selector === null ? null : { ...selector, value };
}

function terminalBranch(node: ESTree.Statement): boolean {
  let current: ESTree.Statement | undefined = node;
  while (current?.type === "BlockStatement" && current.body.length === 1) current = current.body[0];
  return current?.type === "ReturnStatement" || current?.type === "ThrowStatement";
}

function stableSubject(node: Node, source: SourceCode): Omit<DispatchArm, "value"> | null {
  const current = unwrapExpression(node);
  if (current.type !== "Identifier") return null;
  const binding = findVariable(source.getScope(current), current.name);
  const definition = binding?.defs[0];
  if (binding?.defs.length !== 1 || binding.scope.type === "global" ||
    (definition?.type !== "Parameter" && definition?.type !== "Variable") || !stableValueBinding(binding)) return null;
  return { binding, subject: current.name };
}
