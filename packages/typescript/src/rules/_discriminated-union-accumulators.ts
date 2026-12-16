/** @fileoverview _discriminated-union-accumulators — detect tag-specific rows in a returned local accumulator. */

import type { ESTree, Identifier, Node, SourceCode } from "../types.js";
import { forEachOwnAstChild, isErasedExpression, parentOf } from "../utils/ast.js";
import { findVariable } from "../utils/static-string.js";
import { enclosingFunction, stableValueBinding, writtenMember } from "../utils/stable-value-binding.js";
import { objectContract, objectProperties, payloadTag, resolveObjectContract, returnedProperties } from "./_discriminated-union-returns.js";

const MAX_REFERENCES = 256;
const MAX_RESULT_PROPERTIES = 64;
const MAX_ELEMENT_FIELDS = 64;
const MAX_BLOCK_DEPTH = 32;
const MAX_COMPARATOR_NODES = 128;

type Producer = ESTree.ArrowFunctionExpression | ESTree.Function;
type AccumulatorEvidence = { readonly reportNode: Node; readonly tag: string };

/** The caller supplies the only own return and excludes dynamic eval. */
export function discriminatedUnionAccumulators(
  producer: Producer,
  returned: ESTree.ReturnStatement,
  source: SourceCode,
): readonly AccumulatorEvidence[] {
  const body = producer.body;
  const result = returned.argument;
  if (producer.async || producer.generator || body?.type !== "BlockStatement" ||
    body.body.at(-1) !== returned || result === null) return [];
  const expressions = result.type === "ObjectExpression" && result.properties.length <= MAX_RESULT_PROPERTIES
    ? [...(objectProperties(result)?.values() ?? [])]
    : [result];
  const evidence: AccumulatorEvidence[] = [];
  for (const expression of expressions) {
    const identifier = returnIdentifier(expression);
    if (identifier === undefined) continue;
    const candidate = accumulatorEvidence(identifier, producer, body, source);
    if (candidate !== undefined) evidence.push(candidate);
  }
  return evidence;
}

function accumulatorEvidence(
  identifier: Identifier,
  producer: Producer,
  body: ESTree.BlockStatement,
  source: SourceCode,
): AccumulatorEvidence | undefined {
  const binding = findVariable(source.getScope(identifier), identifier.name);
  const declaration = binding?.defs[0]?.node;
  if (binding?.defs.length !== 1 || binding.eslintUsed || binding.references.length > MAX_REFERENCES ||
    declaration?.type !== "VariableDeclarator" || declaration.id.type !== "Identifier" ||
    declaration.parent.type !== "VariableDeclaration" || declaration.parent.kind !== "const" ||
    declaration.parent.parent !== body || declaration.init?.type !== "ArrayExpression" ||
    declaration.init.elements.length !== 0) return undefined;
  const annotation = declaration.id.typeAnnotation?.typeAnnotation;
  if (annotation?.type !== "TSArrayType") return undefined;
  const contract = resolveObjectContract(annotation.elementType, annotation.elementType, source);
  if (contract === undefined || contract.members.length > MAX_ELEMENT_FIELDS) return undefined;

  const rows: ESTree.ObjectExpression[] = [];
  if (!stableValueBinding(binding, ({ identifier: read }) => {
    if (read === identifier) return true;
    if (enclosingFunction(read) !== producer) return false;
    const member = read.parent;
    if (member.type !== "MemberExpression" || member.object !== read || member.computed ||
      member.optional || member.property.type !== "Identifier") return false;
    if (member.property.name === "length") return !writtenMember(member);
    if (member.property.name !== "push") return false;
    const row = pushedRow(member, body);
    if (row === undefined) return false;
    rows.push(row);
    return true;
  }) || rows.length < 2) return undefined;

  const shape = objectContract(contract.members);
  if (shape === undefined) return undefined;
  const properties = returnedProperties(rows, shape);
  const tag = properties === undefined ? undefined : payloadTag(shape, properties, source);
  return tag === undefined ? undefined : { reportNode: contract.reportNode, tag };
}

/** A write must be one fresh row in a standalone statement, within simple control flow. */
function pushedRow(member: ESTree.MemberExpression, body: ESTree.BlockStatement): ESTree.ObjectExpression | undefined {
  const call = member.parent;
  if (call.type !== "CallExpression" || call.optional || call.callee !== member || call.arguments.length !== 1 ||
    call.parent.type !== "ExpressionStatement") return undefined;
  const [row] = call.arguments;
  if (row?.type !== "ObjectExpression" || row.properties.length > MAX_ELEMENT_FIELDS ||
    row.properties.some(property => property.type === "Property" && isErasedExpression(property.value)) ||
    !simpleStatementPath(call.parent, body)) return undefined;
  return row;
}

function simpleStatementPath(statement: ESTree.ExpressionStatement, body: ESTree.BlockStatement): boolean {
  let child: Node = statement;
  for (let depth = 0; depth < MAX_BLOCK_DEPTH; depth += 1) {
    const parent = parentOf(child);
    if (parent === body) return true;
    if (parent?.type === "BlockStatement" ||
      parent?.type === "IfStatement" && parent.test.type !== "Literal" &&
        (parent.consequent === child || parent.alternate === child) ||
      parent?.type === "ForOfStatement" && !parent.await && parent.body === child) {
      child = parent;
    } else {
      return false;
    }
  }
  return false;
}

/** Return the accumulator directly or a shallow sorted copy made by a read-only inline comparator. */
function returnIdentifier(expression: Node): Identifier | undefined {
  if (expression.type === "Identifier") return expression;
  if (expression.type !== "CallExpression" || expression.optional || expression.arguments.length !== 1) return undefined;
  const member = expression.callee;
  const [comparator] = expression.arguments;
  if (member.type !== "MemberExpression" || member.optional || member.computed || member.object.type !== "Identifier" ||
    member.property.type !== "Identifier" || member.property.name !== "toSorted" ||
    comparator?.type !== "ArrowFunctionExpression" || comparator.async ||
    comparator.params.length !== 2 || comparator.params.some(parameter => parameter.type !== "Identifier") ||
    !readOnlyComparator(comparator.body)) return undefined;
  return member.object;
}

/** Reject any comparator that can store or pass a row to another function. */
function readOnlyComparator(body: ESTree.ArrowFunctionExpression["body"]): boolean {
  if (body.type !== "BlockStatement" && !numericComparison(body)) return false;
  const pending: Node[] = [body];
  let visited = 0;
  for (let node = pending.pop(); node !== undefined; node = pending.pop()) {
    visited += 1;
    if (visited > MAX_COMPARATOR_NODES || !comparisonNode(node) ||
      forEachOwnAstChild(node, child => {
        if (visited + pending.length >= MAX_COMPARATOR_NODES) return true;
        pending.push(child);
        return false;
      })) return false;
  }
  return true;
}

function numericComparison(node: Node): boolean {
  return node.type === "BinaryExpression" && node.operator === "-" ||
    node.type === "Literal" && typeof node.value === "number";
}

function comparisonNode(node: Node): boolean {
  switch (node.type) {
    case "BlockStatement":
    case "ChainExpression":
    case "Identifier":
    case "IfStatement":
    case "Literal":
    case "MemberExpression":
    case "LogicalExpression": return true;
    case "BinaryExpression": return node.operator === "-" || node.operator === "===" || node.operator === "!==";
    case "ReturnStatement": return node.argument !== null && numericComparison(node.argument);
    case "VariableDeclaration": return node.kind === "const";
    case "VariableDeclarator": return node.id.type === "Identifier" && node.init !== null;
    default: return false;
  }
}
