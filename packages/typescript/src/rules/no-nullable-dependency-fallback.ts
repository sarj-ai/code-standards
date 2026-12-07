/** @fileoverview no-nullable-dependency-fallback — pass the callable or collaborator the function should use. */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { enclosingFunction } from "../utils/stable-value-binding.js";

const NAME = "no-nullable-dependency-fallback";
const COLLABORATOR_CAPABILITY = /(?:Client|Service|Store|Repository|Provider|Gateway|Logger|Notifier|Publisher)$/u;

type FunctionNode = ESTree.Function | ESTree.ArrowFunctionExpression;

function nullableType(type: ESTree.TSType | undefined, optional: boolean): boolean {
  return optional || (type?.type === "TSUnionType" &&
    type.types.some(member => member.type === "TSNullKeyword" || member.type === "TSUndefinedKeyword"));
}

function missingDependency(node: Node, owner: FunctionNode, source: SourceCode): boolean {
  if (node.type === "Identifier") {
    const parameter = formalParameter(node, owner, source);
    return parameter !== undefined && nullableType(parameter.typeAnnotation?.typeAnnotation, Boolean(parameter.optional));
  }
  if (node.type !== "MemberExpression" || node.object.type !== "Identifier") return false;
  const parameter = formalParameter(node.object, owner, source);
  const memberName = getPropertyName(node);
  if (parameter === undefined || memberName === null) return false;
  return membersOf(parameter.typeAnnotation?.typeAnnotation, source).some(member =>
    member.type === "TSPropertySignature" && !member.computed && member.key.type === "Identifier" &&
    member.key.name === memberName && nullableType(member.typeAnnotation?.typeAnnotation, member.optional === true));
}

function formalParameter(identifier: Identifier, owner: FunctionNode, source: SourceCode): Identifier | undefined {
  const binding = findVariable(source.getScope(identifier), identifier.name);
  const definition = binding?.defs.length === 1 ? binding.defs[0] : undefined;
  if (definition?.type !== "Parameter" || definition.node !== owner || definition.name.type !== "Identifier" ||
    binding?.references.some(reference => reference.isWrite() && reference.init !== true)) return undefined;
  return definition.name;
}

function membersOf(type: ESTree.TSType | undefined, source: SourceCode): readonly ESTree.TSSignature[] {
  if (type?.type === "TSTypeLiteral") return type.members;
  if (type?.type !== "TSTypeReference" || type.typeName.type !== "Identifier") return [];
  const definition = findVariable(source.getScope(type.typeName), type.typeName.name)?.defs[0]?.node;
  if (definition?.type === "TSInterfaceDeclaration") return definition.body.body;
  if (definition?.type === "TSTypeAliasDeclaration" && definition.typeAnnotation.type === "TSTypeLiteral") {
    return definition.typeAnnotation.members;
  }
  return [];
}

function invoked(node: Node, object: boolean): boolean {
  const value = outerExpression(node);
  const parent = parentOf(value);
  if (!object && parent?.type === "CallExpression") return parent.callee === value;
  if (parent?.type !== "MemberExpression" || parent.object !== value) return false;
  const call = parentOf(parent);
  return call?.type === "CallExpression" && call.callee === parent;
}

function usedAsDependency(node: ESTree.LogicalExpression, owner: FunctionNode, source: SourceCode): boolean {
  const object = node.right.type === "NewExpression";
  if (invoked(node, object)) return true;
  const value = outerExpression(node);
  const declarator = parentOf(value);
  if (declarator?.type !== "VariableDeclarator" || declarator.id.type !== "Identifier" || declarator.init !== value) return false;
  const declaration = parentOf(declarator);
  if (declaration?.type !== "VariableDeclaration" || declaration.kind !== "const") return false;
  const binding = source.getDeclaredVariables(declarator)[0];
  return binding?.references.some(reference => reference.isRead() && reference.identifier.range[0] >= declarator.range[1] &&
    enclosingFunction(reference.identifier) === owner && invoked(reference.identifier, object)) === true;
}

function knownFallback(node: Node, source: SourceCode): boolean {
  if (node.type === "NewExpression") {
    if (node.callee.type !== "Identifier" || !COLLABORATOR_CAPABILITY.test(node.callee.name)) return false;
    const binding = findVariable(source.getScope(node.callee), node.callee.name);
    const definition = binding?.defs.length === 1 ? binding.defs[0] : undefined;
    return definition?.type === "ImportBinding" || definition?.node.type === "ClassDeclaration";
  }
  if (node.type === "Identifier") return true;
  return node.type === "MemberExpression" && node.object.type === "Identifier" && node.object.name === "globalThis" &&
    getPropertyName(node) === "fetch" && (findVariable(source.getScope(node.object), "globalThis")?.defs.length ?? 0) === 0;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Choose a nullable dependency's callable fallback at the composition boundary.", url: docsUrl(NAME) },
    schema: [],
    messages: { fallback: "Pass the concrete dependency from the caller instead of resolving its callable fallback here." },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text);
      },
      LogicalExpression(node) {
        if (node.operator !== "??") return;
        const owner = enclosingFunction(node);
        if (owner === null) return;
        const parent = parentOf(owner);
        if (parent?.type === "MethodDefinition" && parent.kind === "constructor") return;
        const source = context.sourceCode;
        if (knownFallback(node.right, source) && missingDependency(node.left, owner, source) && usedAsDependency(node, owner, source)) {
          context.report({ node, messageId: "fallback" });
        }
      },
    };
  },
});
