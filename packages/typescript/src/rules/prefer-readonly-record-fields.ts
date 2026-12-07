/** @fileoverview prefer-readonly-record-fields — Preserve immutable bindings in private records with proven local producers. */

import { defineRule, type ESTree, type Node, type SourceCode, type TsReference, tsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isPresent } from "../utils/is-present.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { isConstDeclaration, stableValueBinding, writtenMember } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { hasIdentifierNamed } from "../utils/unused-private-binding.js";
import { typeBinding } from "../utils/type-binding.js";
import { objectContract } from "./_discriminated-union-returns.js";

const NAME = "prefer-readonly-record-fields";
const SUMMARY = "Make proven private record field bindings readonly.";

type RecordDeclaration = ESTree.TSInterfaceDeclaration | ESTree.TSTypeAliasDeclaration;

function recordMembers(node: RecordDeclaration): readonly ESTree.TSSignature[] | undefined {
  if (node.declare || isPresent(node.typeParameters) || parentOf(node)?.type !== "Program") return undefined;
  if (node.type === "TSInterfaceDeclaration") return node.extends.length === 0 ? node.body.body : undefined;
  return node.typeAnnotation.type === "TSTypeLiteral" ? node.typeAnnotation.members : undefined;
}

function plainRecord(node: Node): boolean {
  const value = unwrapExpression(node);
  if (value.type === "LogicalExpression" && value.operator === "&&") return plainRecord(value.right);
  if (value.type !== "ObjectExpression") return false;
  return value.properties.every(property => {
    if (property.type === "SpreadElement") return plainRecord(property.argument);
    const name = getPropertyName(property);
    return property.kind === "init" && !property.method && !property.computed &&
      name !== null && name !== "__proto__" && name !== "toJSON";
  });
}

function constProducer(reference: TsReference): ESTree.VariableDeclarator | undefined {
  if (!reference.isTypeReference || reference.isValueReference) return undefined;
  const type = parentOf(reference.identifier);
  if (type?.type !== "TSTypeReference" || type.typeName !== reference.identifier || isPresent(type.typeArguments))
    return undefined;
  const annotation = parentOf(type);
  if (annotation?.type !== "TSTypeAnnotation") return undefined;
  const binding = parentOf(annotation);
  if (binding?.type !== "Identifier") return undefined;
  const declarator = parentOf(binding);
  if (declarator?.type !== "VariableDeclarator" || declarator.id !== binding || declarator.init?.type !== "ObjectExpression" ||
    !plainRecord(declarator.init))
    return undefined;
  const statement = parentOf(declarator);
  if (!isConstDeclaration(statement) || (statement !== null && parentOf(statement)?.type === "ExportNamedDeclaration"))
    return undefined;
  return declarator;
}

function invokesMember(member: ESTree.MemberExpression): boolean {
  let value: Node = outerExpression(member);
  let parent = parentOf(value);
  if (parent?.type === "ChainExpression") {
    value = outerExpression(parent);
    parent = parentOf(value);
  }
  return (parent?.type === "CallExpression" && parent.callee === value) ||
    (parent?.type === "TaggedTemplateExpression" && parent.tag === value);
}

function serializesRecord(value: Node, parent: Node | null, source: SourceCode): boolean {
  if (parent?.type !== "CallExpression" || parent.optional || parent.arguments.length !== 1 ||
    parent.arguments[0] !== value || parent.callee.type !== "MemberExpression" || parent.callee.optional ||
    getPropertyName(parent.callee) !== "stringify") return false;
  const json = parent.callee.object;
  return json.type === "Identifier" && json.name === "JSON" &&
    (findVariable(source.getScope(json), json.name)?.defs.length ?? 0) === 0;
}

function readOnlyProducer(producer: ESTree.VariableDeclarator, source: SourceCode): boolean {
  const name = producer.id;
  if (name.type !== "Identifier") return false;
  const found = source.getDeclaredVariables(producer).find(binding => binding.identifiers.includes(name));
  if (found === undefined) return false;
  const binding = tsVariable(found);
  const reads = binding.references.filter(reference => reference.isRead());
  return reads.length > 0 && stableValueBinding(binding) && reads.every(reference => {
    const value = outerExpression(reference.identifier);
    const parent = parentOf(value);
    if (parent?.type === "MemberExpression" && parent.object === value)
      return !writtenMember(parent) && !invokesMember(parent);
    return serializesRecord(value, parent, source);
  });
}

function ownsReadOnlyProducers(node: RecordDeclaration, source: SourceCode): boolean {
  const binding = typeBinding(source, node.id);
  if (binding?.defs.length !== 1 || binding.scope.type !== "module" || binding.references.length === 0) return false;
  return binding.references.every(reference => {
    const producer = constProducer(reference);
    return producer !== undefined && readOnlyProducer(producer, source);
  });
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      readonlyField: "Declare this private record field readonly. Its local producers are only read.",
    },
  },
  createOnce(context) {
    function inspect(node: RecordDeclaration): void {
      if (hasIdentifierNamed(context.sourceCode, "eval")) return;
      const members = recordMembers(node);
      const contract = members === undefined ? undefined : objectContract(members);
      if (contract === undefined || contract.members.size === 0 ||
        !ownsReadOnlyProducers(node, context.sourceCode)) return;
      for (const field of contract.members.values()) {
        if (field.readonly || field.computed || field.typeAnnotation?.typeAnnotation.type === "TSFunctionType") continue;
        context.report({ node: field.key, messageId: "readonlyField", fix: fixer => fixer.insertTextBefore(field.key, "readonly ") });
      }
    }

    return {
      before() {
        return !isTestFile(context) && !isGeneratedFile(context, context.sourceCode.text);
      },
      TSTypeAliasDeclaration: inspect,
      TSInterfaceDeclaration: inspect,
    };
  },
});
