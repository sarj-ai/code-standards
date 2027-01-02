/** @fileoverview prefer-next-request-next-url — use `request.nextUrl` instead of reparsing `new URL(request.url)` on a `NextRequest`. */

import type { Fix, Fixer } from "@oxlint/plugins";

import { defineRule, type ESTree, type Node, type Scope, type SourceCode, type TsVariable, tsReference, tsVariable } from "../types.js";
import { isWrittenOrDeleted, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { getPropertyName } from "../utils/static-string.js";
import { typeBinding } from "../utils/type-binding.js";

const NAME = "prefer-next-request-next-url";
const NEXT_SERVER_MODULE = "next/server";
const MAX_TYPE_DEPTH = 8;
const MAX_ALIAS_DEPTH = 4;
const READONLY_SEARCH_PARAMS_MEMBERS: ReadonlySet<string> = new Set([
  "entries",
  "get",
  "getAll",
  "has",
  "keys",
  "size",
  "toString",
  "values",
]);

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: {
      description: "Read query parameters from `request.nextUrl` instead of reparsing `new URL(request.url)` on a `NextRequest`.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      preferNextUrl:
        "`NextRequest` already parses the incoming URL into `{{name}}.nextUrl`. Read `{{name}}.nextUrl.searchParams` instead of calling `new URL({{name}}.url)`.",
    },
  },
  createOnce(context) {
    let hasNextServerImport = false;

    return {
      before(): void {
        hasNextServerImport = false;
      },
      Program(program): void {
        hasNextServerImport = importsNextRequest(program);
      },
      NewExpression(node): void {
        if (!hasNextServerImport || node.arguments.length !== 1) return;
        const source = context.sourceCode;
        if (!isGlobalUrlCallee(node.callee, source)) return;
        const requestId = requestUrlIdentifier(node.arguments[0]);
        if (requestId === null || !isNextRequestBinding(requestId, source)) return;
        const match = inspectReadOnlySearchParamsUse(node, source);
        if (match === null) return;
        const canFix = match.fixable && source.getCommentsInside(node).length === 0;
        const fix: ((fixer: Fixer) => Fix) | null = canFix
          ? (fixer) => fixer.replaceText(node, `${requestId.name}.nextUrl`)
          : null;
        context.report({
          node,
          messageId: "preferNextUrl",
          data: { name: requestId.name },
          ...(fix !== null && { fix }),
        });
      },
    };
  },
});

function importsNextRequest(program: ESTree.Program): boolean {
  for (const statement of program.body) {
    if (statement.type !== "ImportDeclaration" || statement.source.value !== NEXT_SERVER_MODULE) continue;
    for (const specifier of statement.specifiers) {
      if (specifier.type === "ImportNamespaceSpecifier") return true;
      if (specifier.type !== "ImportSpecifier") continue;
      const imported = specifier.imported.type === "Identifier" ? specifier.imported.name : specifier.imported.value;
      if (imported === "NextRequest") return true;
    }
  }
  return false;
}

function isGlobalUrlCallee(callee: Node, source: SourceCode): boolean {
  if (callee.type === "Identifier") return isGlobalIdentifier(callee, "URL", source);
  if (callee.type !== "MemberExpression" || callee.optional) return false;
  return (
    callee.object.type === "Identifier" &&
    plainPropertyName(callee) === "URL" &&
    isGlobalIdentifier(callee.object, "globalThis", source)
  );
}

function isGlobalIdentifier(node: Node, name: string, source: SourceCode): boolean {
  if (node.type !== "Identifier" || node.name !== name) return false;
  const binding = findValueBinding(source.getScope(node), name);
  return binding === null || binding.defs.length === 0;
}

function plainPropertyName(member: ESTree.MemberExpression): string | null {
  if (!member.computed) return member.property.type === "Identifier" ? member.property.name : null;
  return member.property.type === "Literal" && typeof member.property.value === "string" ? member.property.value : null;
}

function requestUrlIdentifier(argument: Node | undefined): ESTree.IdentifierReference | null {
  if (
    argument?.type !== "MemberExpression" ||
    argument.optional ||
    argument.object.type !== "Identifier" ||
    plainPropertyName(argument) !== "url"
  ) {
    return null;
  }
  return argument.object;
}

function isNextRequestBinding(identifier: ESTree.IdentifierReference, source: SourceCode): boolean {
  const binding = findValueBinding(source.getScope(identifier), identifier.name);
  if (binding === null || binding.defs.length !== 1) return false;
  const [definition] = binding.defs;
  if (
    definition === undefined ||
    isReassigned(binding, definition.name) ||
    hasPotentiallyMutatedNextUrl(binding, definition.name, source) ||
    (definition.type !== "Parameter" && definition.type !== "Variable")
  ) {
    return false;
  }
  const declaredType = definition.name.type === "Identifier" ? definition.name.typeAnnotation?.typeAnnotation : undefined;
  if (declaredType !== undefined) return isNextRequestType(declaredType, source, new Set());
  return (
    definition.type === "Variable" &&
    definition.node.type === "VariableDeclarator" &&
    definition.node.id === definition.name &&
    definition.node.init?.type === "NewExpression" &&
    isNextRequestValueCallee(definition.node.init.callee, source)
  );
}

function hasPotentiallyMutatedNextUrl(binding: TsVariable, declarationId: Node, source: SourceCode): boolean {
  for (const identifier of readReferences(binding, declarationId)) {
    const parent = parentOf(identifier);
    if (parent === null) continue;
    if (parent.type === "MemberExpression" && parent.object === identifier) {
      if (getPropertyName(parent) === "nextUrl" && !isReadOnlyNextUrlUse(parent, source)) return true;
      continue;
    }
    const properties = destructuringPropertiesFor(parent, identifier);
    if (properties !== null && destructuresNextUrl(properties)) return true;
  }
  return false;
}

function destructuringPropertiesFor(parent: Node, value: Node): readonly Node[] | null {
  if (parent.type === "VariableDeclarator" && parent.init === value && parent.id.type === "ObjectPattern") return parent.id.properties;
  if (parent.type === "AssignmentExpression" && parent.right === value && parent.left.type === "ObjectPattern") return parent.left.properties;
  return null;
}

function destructuresNextUrl(properties: readonly Node[]): boolean {
  return properties.some((property) => {
    if (property.type === "RestElement") return true;
    if (property.type !== "Property") return false;
    const name = getPropertyName(property);
    return name === null || name === "nextUrl";
  });
}

function isReadOnlyNextUrlUse(nextUrlMember: ESTree.MemberExpression, source: SourceCode): boolean {
  if (isWrittenOrDeleted(nextUrlMember)) return false;
  const parent = parentOf(nextUrlMember);
  if (parent === null) return false;
  if (parent.type === "VariableDeclarator" && parent.init === nextUrlMember && parent.id.type === "ObjectPattern") {
    return isReadOnlySearchParamsDestructure(parent, source, 0);
  }
  if (parent.type !== "MemberExpression" || parent.object !== nextUrlMember || isWrittenOrDeleted(parent)) return false;
  const prop = getPropertyName(parent);
  if (prop === null) return false;
  if (prop === "clone") {
    const call = parentOf(parent);
    return call?.type === "CallExpression" && call.callee === parent;
  }
  if (prop === "searchParams") return isReadOnlySearchParamsExpr(parent, source, 0);
  return true;
}

function isNextRequestType(typeNode: Node, source: SourceCode, seen: Set<string>): boolean {
  if (seen.size >= MAX_TYPE_DEPTH) return false;
  let current = typeNode;
  while (current.type === "TSParenthesizedType") current = current.typeAnnotation;
  if (current.type !== "TSTypeReference") return false;
  if (current.typeName.type === "TSQualifiedName") {
    return isQualifiedNextRequestType(current.typeName, source);
  }
  if (current.typeName.type !== "Identifier") return false;
  const { name } = current.typeName;
  if (name === "Readonly" && current.typeArguments?.params.length === 1) {
    const builtinCheck = typeBinding(source, current.typeName);
    if (builtinCheck !== null && builtinCheck.defs.length > 0) return false;
    const [inner] = current.typeArguments.params;
    return inner !== undefined && isNextRequestType(inner, source, seen);
  }
  if (current.typeArguments !== null && current.typeArguments !== undefined) return false;
  const resolved = typeBinding(source, current.typeName);
  if (resolved === null) return false;
  if (isImportedNextRequestType(resolved)) return true;
  if (seen.has(name) || resolved.defs.length !== 1) return false;
  const [definition] = resolved.defs;
  if (definition?.node.type !== "TSTypeAliasDeclaration" || definition.node.typeParameters !== null) return false;
  seen.add(name);
  const matched = isNextRequestType(definition.node.typeAnnotation, source, seen);
  seen.delete(name);
  return matched;
}

function isQualifiedNextRequestType(qualified: ESTree.TSQualifiedName, source: SourceCode): boolean {
  if (qualified.left.type !== "Identifier" || qualified.right.type !== "Identifier" || qualified.right.name !== "NextRequest") {
    return false;
  }
  const resolved = typeBinding(source, qualified.left);
  return resolved !== null && isNextServerNamespaceVariable(resolved);
}

function isImportedNextRequestType(binding: TsVariable): boolean {
  let matched = false;
  for (const definition of binding.defs) {
    if (definition.type !== "ImportBinding") return false;
    const declaration = definition.parent;
    if (
      declaration?.type !== "ImportDeclaration" ||
      declaration.source.value !== NEXT_SERVER_MODULE ||
      definition.node.type !== "ImportSpecifier"
    ) {
      return false;
    }
    const imported =
      definition.node.imported.type === "Identifier" ? definition.node.imported.name : definition.node.imported.value;
    if (imported !== "NextRequest") return false;
    matched = true;
  }
  return matched;
}

function isNextRequestValueCallee(callee: Node, source: SourceCode): boolean {
  if (callee.type === "Identifier") {
    const binding = findValueBinding(source.getScope(callee), callee.name);
    return binding !== null && isImportedNextRequestValue(binding);
  }
  if (
    callee.type !== "MemberExpression" ||
    callee.optional ||
    callee.object.type !== "Identifier" ||
    plainPropertyName(callee) !== "NextRequest"
  ) {
    return false;
  }
  const binding = findValueBinding(source.getScope(callee.object), callee.object.name);
  return binding !== null && isNextServerNamespaceVariable(binding);
}

function isImportedNextRequestValue(binding: TsVariable): boolean {
  let matched = false;
  for (const definition of binding.defs) {
    if (definition.type !== "ImportBinding") {
      if (definition.isVariableDefinition) return false;
      continue;
    }
    const declaration = definition.parent;
    if (declaration?.type !== "ImportDeclaration" || declaration.importKind === "type" || declaration.source.value !== NEXT_SERVER_MODULE) {
      if (definition.isVariableDefinition) return false;
      continue;
    }
    if (definition.node.type !== "ImportSpecifier" || definition.node.importKind === "type") continue;
    const imported =
      definition.node.imported.type === "Identifier" ? definition.node.imported.name : definition.node.imported.value;
    if (imported !== "NextRequest") return false;
    matched = true;
  }
  return matched;
}

function isNextServerNamespaceVariable(binding: TsVariable): boolean {
  let matched = false;
  for (const definition of binding.defs) {
    if (definition.type !== "ImportBinding") return false;
    const declaration = definition.parent;
    if (
      declaration?.type !== "ImportDeclaration" ||
      declaration.source.value !== NEXT_SERVER_MODULE ||
      definition.node.type !== "ImportNamespaceSpecifier"
    ) {
      return false;
    }
    matched = true;
  }
  return matched;
}

interface SearchParamsMatch {
  readonly fixable: boolean;
}

function inspectReadOnlySearchParamsUse(node: ESTree.NewExpression, source: SourceCode): SearchParamsMatch | null {
  const parent = parentOf(node);
  if (parent === null) return null;
  if (isSearchParamsMember(parent, node)) {
    return isReadOnlySearchParamsExpr(parent, source, 0) ? { fixable: true } : null;
  }
  if (parent.type !== "VariableDeclarator" || parent.init !== node || isExportedDeclarator(parent)) return null;
  if (parent.id.type === "ObjectPattern") {
    return isReadOnlySearchParamsDestructure(parent, source, 0)
      ? { fixable: parent.id.typeAnnotation == null }
      : null;
  }
  if (parent.id.type !== "Identifier") return null;
  const declared = declaredVariable(source, parent, parent.id.name);
  if (declared === null || declared.defs.length !== 1 || isReassigned(declared, parent.id)) return null;
  const reads = readReferences(declared, parent.id);
  if (reads.length === 0) return null;
  let fixable = parent.id.typeAnnotation == null;
  for (const identifier of reads) {
    const use = inspectReadOnlyUrlVariableUse(identifier, source);
    if (use === null) return null;
    if (!use.fixable) fixable = false;
  }
  return { fixable };
}

function inspectReadOnlyUrlVariableUse(identifier: Node, source: SourceCode): SearchParamsMatch | null {
  const parent = parentOf(identifier);
  if (parent === null) return null;
  if (isSearchParamsMember(parent, identifier)) {
    return isReadOnlySearchParamsExpr(parent, source, 1) ? { fixable: true } : null;
  }
  if (
    parent.type === "VariableDeclarator" &&
    parent.init === identifier &&
    parent.id.type === "ObjectPattern" &&
    !isExportedDeclarator(parent) &&
    isReadOnlySearchParamsDestructure(parent, source, 1)
  ) {
    return { fixable: parent.id.typeAnnotation == null };
  }
  return null;
}

function isReadOnlySearchParamsDestructure(
  declarator: ESTree.VariableDeclarator,
  source: SourceCode,
  depth: number,
): boolean {
  if (isExportedDeclarator(declarator) || declarator.id.type !== "ObjectPattern" || declarator.id.properties.length !== 1) {
    return false;
  }
  const [property] = declarator.id.properties;
  if (
    property?.type !== "Property" ||
    getPropertyName(property) !== "searchParams" ||
    property.value.type !== "Identifier"
  ) {
    return false;
  }
  return isReadOnlySearchParamsBinding(declarator, property.value, source, depth + 1);
}

function isReadOnlySearchParamsExpr(expression: Node, source: SourceCode, depth: number): boolean {
  if (depth > MAX_ALIAS_DEPTH) return false;
  const parent = parentOf(expression);
  if (parent === null) return false;
  if (parent.type === "MemberExpression" && parent.object === expression) {
    const member = getPropertyName(parent);
    return member !== null && READONLY_SEARCH_PARAMS_MEMBERS.has(member) && !isWrittenOrDeleted(parent);
  }
  if (
    (parent.type === "ForOfStatement" && parent.right === expression) ||
    (parent.type === "SpreadElement" && parent.argument === expression)
  ) {
    return true;
  }
  if (parent.type === "CallExpression" && parent.arguments[0] === expression) {
    return isReadOnlyCollectionCall(parent, source);
  }
  if (parent.type === "NewExpression" && parent.arguments.length === 1 && parent.arguments[0] === expression) {
    return isGlobalIdentifier(parent.callee, "URLSearchParams", source);
  }
  if (parent.type === "VariableDeclarator" && parent.init === expression && parent.id.type === "Identifier") {
    return !isExportedDeclarator(parent) && isReadOnlySearchParamsBinding(parent, parent.id, source, depth + 1);
  }
  return false;
}

function isReadOnlySearchParamsBinding(
  declarator: ESTree.VariableDeclarator,
  bindingId: ESTree.BindingIdentifier,
  source: SourceCode,
  depth: number,
): boolean {
  const variable = declaredVariable(source, declarator, bindingId.name);
  if (variable === null || variable.defs.length !== 1 || isReassigned(variable, bindingId)) return false;
  const reads = readReferences(variable, bindingId);
  return reads.length > 0 && reads.every((identifier) => isReadOnlySearchParamsExpr(identifier, source, depth));
}

function isReadOnlyCollectionCall(call: ESTree.CallExpression, source: SourceCode): boolean {
  const { callee } = call;
  if (callee.type !== "MemberExpression" || callee.optional || callee.object.type !== "Identifier") return false;
  const method = getPropertyName(callee);
  if (method === "fromEntries" && call.arguments.length === 1) {
    return isGlobalIdentifier(callee.object, "Object", source);
  }
  if (method === "from" && (call.arguments.length === 1 || call.arguments.length === 2)) {
    return isGlobalIdentifier(callee.object, "Array", source);
  }
  return false;
}

function isSearchParamsMember(node: Node, target: Node): boolean {
  return node.type === "MemberExpression" && node.object === target && !node.optional && getPropertyName(node) === "searchParams";
}

function isExportedDeclarator(declarator: ESTree.VariableDeclarator): boolean {
  const declaration = parentOf(declarator);
  return declaration?.type === "VariableDeclaration" && parentOf(declaration)?.type === "ExportNamedDeclaration";
}

function findValueBinding(initialScope: Scope, name: string): TsVariable | null {
  let scope: Scope | null = initialScope;
  while (scope !== null) {
    const found = scope.set.get(name);
    if (found !== undefined) {
      const variable = tsVariable(found);
      if (variable.isValueVariable) return variable;
    }
    scope = scope.upper;
  }
  return null;
}

function declaredVariable(source: SourceCode, declarator: ESTree.VariableDeclarator, name: string): TsVariable | null {
  for (const raw of source.getDeclaredVariables(declarator)) {
    if (raw.name === name) return tsVariable(raw);
  }
  return null;
}

function isReassigned(variable: TsVariable, declarationId: Node): boolean {
  for (const raw of variable.references) {
    const reference = tsReference(raw);
    if (reference.isWrite() && reference.identifier !== declarationId) return true;
  }
  return false;
}

function readReferences(variable: TsVariable, declarationId: Node): readonly Node[] {
  const result: Node[] = [];
  for (const raw of variable.references) {
    const reference = tsReference(raw);
    if (reference.isRead() && reference.identifier !== declarationId) result.push(reference.identifier);
  }
  return result;
}
