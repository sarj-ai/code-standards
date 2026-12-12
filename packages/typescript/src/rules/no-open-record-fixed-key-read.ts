/** @fileoverview no-open-record-fixed-key-read — Declare a record contract for the fixed fields a consumer reads. */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { enclosingFunction, stableFunctionDeclaration, stableValueBinding, writtenMember } from "../utils/stable-value-binding.js";
import { findVariable, staticString } from "../utils/static-string.js";
import { findTypeBinding } from "../utils/type-binding.js";

const NAME = "no-open-record-fixed-key-read";
const SUMMARY = "Declare named contracts for fixed fields read from open records.";

interface KeyRead {
  readonly key: string;
  readonly site: Node;
  readonly receiver: Identifier;
}

function openRecord(node: ESTree.TSType | undefined, source: SourceCode): boolean {
  if (node?.type === "TSObjectKeyword") return true;
  if (node?.type === "TSTypeLiteral") {
    const [member] = node.members;
    return node.members.length === 1 && member?.type === "TSIndexSignature" &&
      member.parameters[0]?.typeAnnotation?.typeAnnotation.type === "TSStringKeyword" &&
      member.typeAnnotation?.typeAnnotation.type === "TSUnknownKeyword";
  }
  if (node?.type !== "TSTypeReference" || node.typeName.type !== "Identifier") return false;
  const name = node.typeName.name;
  if (findTypeBinding(source.getScope(node), name) !== null) return false;
  const args = node.typeArguments?.params;
  if (name === "Readonly" && args?.length === 1) return openRecord(args[0], source);
  return name === "Record" && args?.length === 2 && args[0]?.type === "TSStringKeyword" && args[1]?.type === "TSUnknownKeyword";
}

function annotatedRecord(variable: TsVariable, source: SourceCode): boolean {
  const definition = variable.defs[0];
  if (definition?.type !== "Parameter" && definition?.type !== "Variable") return false;
  const name = definition.name;
  return name.type === "Identifier" && openRecord(name.typeAnnotation?.typeAnnotation, source);
}

function dominatedByGuard(read: KeyRead, variable: TsVariable, source: SourceCode, owner: Node): boolean {
  let inside = read.site;
  for (let parent = parentOf(inside); parent !== null && parent !== owner; parent = parentOf(parent)) {
    if (
      (parent.type === "IfStatement" && parent.consequent === inside && recordGuard(parent.test, variable, source)) ||
      (parent.type === "LogicalExpression" && parent.operator === "&&" && parent.right === inside &&
        recordGuard(parent.left, variable, source))
    ) return true;
    inside = parent;
  }
  return false;
}

function recordGuard(node: Node, variable: TsVariable, source: SourceCode): boolean {
  const condition = unwrapExpression(node);
  if (condition.type === "LogicalExpression" && condition.operator === "&&")
    return recordGuard(condition.left, variable, source) || recordGuard(condition.right, variable, source);
  if (condition.type !== "CallExpression" || condition.callee.type !== "Identifier" ||
    condition.arguments.length !== 1 || condition.arguments[0] === undefined ||
    !bindsTo(condition.arguments[0], variable, source)) return false;
  const guard = stableFunctionDeclaration(source, condition.callee);
  const parameter = guard?.params[0];
  const predicate = guard?.returnType?.typeAnnotation;
  return guard?.params.length === 1 && parameter?.type === "Identifier" && predicate?.type === "TSTypePredicate" &&
    !predicate.asserts && predicate.parameterName.type === "Identifier" &&
    predicate.parameterName.name === parameter.name && openRecord(predicate.typeAnnotation?.typeAnnotation, source);
}

function bindsTo(node: Node, variable: TsVariable, source: SourceCode): boolean {
  return node.type === "Identifier" && findVariable(source.getScope(node), node.name) === variable;
}

function reflectiveUse(reference: Node, source: SourceCode, owner: Node): boolean {
  if (enclosingFunction(reference) !== owner) return false;
  const value = outerExpression(reference);
  const parent = parentOf(value);
  if (parent?.type === "MemberExpression" && parent.object === value)
    return parent.computed && staticString(parent.property) === null;
  if (parent?.type !== "CallExpression" || !parent.arguments.includes(value as ESTree.Expression) ||
    parent.callee.type !== "MemberExpression" || parent.callee.computed) return false;
  const target = parent.callee.object;
  const method = parent.callee.property;
  return target.type === "Identifier" && target.name === "Object" &&
    (findVariable(source.getScope(target), target.name)?.defs.length ?? 0) === 0 &&
    method.type === "Identifier" && ["entries", "keys", "values"].includes(method.name);
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      openRecord: "Declare the fixed fields read from {{binding}} with a named TypeScript record or a Zod object schema.",
    },
  },
  createOnce(context) {
    const byFunction = new Map<Node, Map<TsVariable, KeyRead[]>>();

    function addKey(receiverNode: Node, key: string, site: Node): void {
      const receiver = unwrapExpression(receiverNode);
      if (receiver.type !== "Identifier") return;
      const source = context.sourceCode;
      const variable = findVariable(source.getScope(receiver), receiver.name);
      const owner = enclosingFunction(site);
      if (owner === null || variable === null || variable.defs.length !== 1) return;
      const groups = byFunction.get(owner) ?? new Map<TsVariable, KeyRead[]>();
      const reads = groups.get(variable) ?? [];
      reads.push({ key, site, receiver });
      groups.set(variable, reads);
      byFunction.set(owner, groups);
    }

    return {
      before() {
        byFunction.clear();
        return !isTestFile(context) && !isGeneratedFile(context, context.sourceCode.text);
      },
      MemberExpression(node) {
        if (writtenMember(node)) return;
        const key = node.computed ? staticString(node.property) :
          node.property.type === "Identifier" ? node.property.name : null;
        if (key !== null) addKey(node.object, key, node);
      },
      BinaryExpression(node) {
        if (node.operator === "in") {
          const key = staticString(node.left);
          if (key !== null) addKey(node.right, key, node);
        }
      },
      "Program:exit"() {
        const source = context.sourceCode;
        for (const [owner, groups] of byFunction) {
          for (const [variable, reads] of groups) {
            if (new Set(reads.map(({ key }) => key)).size < 2 || !stableValueBinding(variable) ||
              variable.references.some(reference => reflectiveUse(reference.identifier, source, owner))) continue;
            const relevant = annotatedRecord(variable, source) ? reads :
              reads.filter(read => dominatedByGuard(read, variable, source, owner));
            const first = relevant[0];
            if (first === undefined || new Set(relevant.map(({ key }) => key)).size < 2) continue;
            context.report({ node: first.receiver, messageId: "openRecord", data: { binding: first.receiver.name } });
          }
        }
      },
    };
  },
});
