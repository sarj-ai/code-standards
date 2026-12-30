/** @fileoverview no-delete-from-object-copy — Build an object copy without the property being omitted. */

import type { Comment, Fixer } from "@oxlint/plugins";

import { defineRule, type ESTree, type Node, type Scope, type SourceCode, type TsVariable } from "../types.js";
import { forEachOwnAstChild, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { isCommonJsExportReference } from "../utils/runtime-exports.js";
import { findVariable, getPropertyName, scopedStaticString, staticPropertyName } from "../utils/static-string.js";
import { hasIdentifierNamed } from "../utils/unused-private-binding.js";

const NAME = "no-delete-from-object-copy";
const SUMMARY = "Build an object copy without the property being omitted.";
const IDENTIFIER_NAME_RE = /^[A-Za-z_$][A-Za-z0-9_$]*$/u;
const FORBIDDEN_PROPERTIES: ReadonlySet<string> = new Set([
  "__proto__",
  "constructor",
  "prototype",
]);
const RESERVED_IDENTIFIERS: ReadonlySet<string> = new Set([
  "await",
  "break",
  "case",
  "catch",
  "class",
  "const",
  "continue",
  "debugger",
  "default",
  "delete",
  "do",
  "else",
  "enum",
  "export",
  "extends",
  "false",
  "finally",
  "for",
  "function",
  "if",
  "implements",
  "import",
  "in",
  "instanceof",
  "interface",
  "let",
  "new",
  "null",
  "package",
  "private",
  "protected",
  "public",
  "return",
  "static",
  "super",
  "switch",
  "this",
  "throw",
  "true",
  "try",
  "typeof",
  "var",
  "void",
  "while",
  "with",
  "yield",
]);
const ASI_HAZARD_STARTS: ReadonlySet<string> = new Set(["(", "[", "`", "/", "+", "-"]);
const FUNCTION_TYPES: ReadonlySet<string> = new Set([
  "ArrowFunctionExpression",
  "FunctionDeclaration",
  "FunctionExpression",
]);
const CONTAINER_EXPRESSION_TYPES: ReadonlySet<string> = new Set([
  "ArrayExpression",
  "ObjectExpression",
  "Property",
]);
const FILE_HAS_WITH = new WeakMap<Node, boolean>();
const EXPORTED_NAMES = new WeakMap<ESTree.Program, ReadonlySet<string>>();

interface MatchContext {
  readonly node: ESTree.UnaryExpression;
  readonly access: ESTree.MemberExpression;
  readonly propName: string;
  readonly statement: ESTree.ExpressionStatement;
  readonly previous: ESTree.VariableDeclaration;
  readonly copyId: ESTree.BindingIdentifier;
  readonly value: ESTree.ObjectExpression;
  readonly binding: TsVariable;
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: { omit: "Use rest destructuring to build the copy without this property." },
  },
  createOnce(context) {
    let comments: readonly Comment[] | null = null;
    let reservedByScope = new Map<Scope, Set<string>>();

    return {
      before() {
        comments = null;
        reservedByScope = new Map();
        const path = { filename: context.filename, cwd: context.cwd };
        if (isGeneratedFile(path, context.sourceCode.text)) return false;
        return undefined;
      },
      UnaryExpression(node) {
        if (node.operator !== "delete") return;
        const access = unwrapExpression(node.argument);
        if (access.type !== "MemberExpression" || access.optional || access.object.type !== "Identifier") return;
        const propName = getPropertyName(access);
        if (propName === null) return;
        const statement = parentOf(node);
        const block = statement === null ? null : parentOf(statement);
        if (statement?.type !== "ExpressionStatement" || block?.type !== "BlockStatement") return;
        const previous = block.body[block.body.indexOf(statement) - 1];
        if (previous?.type !== "VariableDeclaration" || previous.kind !== "const" || previous.declarations.length !== 1) return;
        const declaration = previous.declarations[0];
        const value = declaration?.init;
        if (declaration?.id.type !== "Identifier" || value?.type !== "ObjectExpression" ||
          value.properties.length !== 1 || value.properties[0]?.type !== "SpreadElement") return;
        const source = context.sourceCode;
        const binding = findVariable(source.getScope(access.object), access.object.name);
        if (binding?.defs.length !== 1 || binding.defs[0]?.node !== declaration) return;
        comments ??= source.getAllComments();
        const fix = buildSafeFix(
          { node, access, propName, statement, previous, copyId: declaration.id, value, binding },
          source,
          comments,
          reservedByScope,
        );
        context.report({ node, messageId: "omit", ...(fix !== null && { fix }) });
      },
    };
  },
});

function buildSafeFix(
  match: MatchContext,
  source: SourceCode,
  comments: readonly Comment[],
  reservedByScope: Map<Scope, Set<string>>,
): ((fixer: Fixer) => ReturnType<Fixer["replaceTextRange"]>) | null {
  if (
    match.node.argument !== match.access ||
    match.copyId.typeAnnotation != null ||
    match.access.computed ||
    !isSafePropertyName(match.access, match.propName, source) ||
    source.getText(match.copyId) !== match.copyId.name ||
    hasCommentInSpan(comments, match.previous.range[0], match.statement.range[1]) ||
    hasIdentifierNamed(source, "eval") ||
    hasWithStatement(source)
  ) {
    return null;
  }
  const aliasName = `_${match.propName}`;
  const declScope = source.getScope(match.previous);
  if (
    aliasName === match.copyId.name ||
    hasScopeCollision(declScope, aliasName, reservedByScope) ||
    hasUnsafeCopyReference(match, source) ||
    isInsideGenericDeclaration(match.previous)
  ) {
    return null;
  }
  let reserved = reservedByScope.get(declScope);
  if (reserved === undefined) {
    reserved = new Set<string>();
    reservedByScope.set(declScope, reserved);
  }
  reserved.add(aliasName);
  const semicolon = needsSemicolon(match.previous, match.statement, source) ? ";" : "";
  const replacement = `const { ${match.propName}: ${aliasName}, ...${match.copyId.name} } = ${source.getText(match.value)}${semicolon}`;
  return (fixer: Fixer) => fixer.replaceTextRange([match.previous.range[0], match.statement.range[1]], replacement);
}

function isSafePropertyName(
  access: ESTree.MemberExpression,
  propName: string,
  source: SourceCode,
): boolean {
  return (
    IDENTIFIER_NAME_RE.test(propName) &&
    !FORBIDDEN_PROPERTIES.has(propName) &&
    !RESERVED_IDENTIFIERS.has(propName) &&
    source.getText(access.property) === propName
  );
}

function hasCommentInSpan(comments: readonly Comment[], start: number, end: number): boolean {
  return comments.some((comment) => comment.range[0] < end && comment.range[1] > start);
}

function hasWithStatement(source: SourceCode): boolean {
  if (!source.text.includes("with")) return false;
  const root = source.ast;
  const cached = FILE_HAS_WITH.get(root);
  if (cached !== undefined) return cached;
  let found = false;
  const pending: Node[] = [root];
  const seen = new WeakSet<Node>();
  while (pending.length > 0 && !found) {
    const current = pending.pop();
    if (current === undefined || seen.has(current)) continue;
    seen.add(current);
    if (current.type === "WithStatement") {
      found = true;
      break;
    }
    forEachOwnAstChild(current, (child) => { pending.push(child); }, (key) => key !== "tokens" && key !== "comments");
  }
  FILE_HAS_WITH.set(root, found);
  return found;
}

function hasScopeCollision(
  declScope: Scope,
  aliasName: string,
  reservedByScope: ReadonlyMap<Scope, ReadonlySet<string>>,
): boolean {
  for (let scope: Scope | null = declScope; scope !== null; scope = scope.upper) {
    if (scope.type === "with" || scope.set.has(aliasName) || reservedByScope.get(scope)?.has(aliasName) === true) {
      return true;
    }
  }
  const pending: Scope[] = [declScope];
  while (pending.length > 0) {
    const current = pending.pop();
    if (current === undefined) continue;
    if (
      current.type === "with" ||
      current.set.has(aliasName) ||
      reservedByScope.get(current)?.has(aliasName) === true ||
      current.references.some((reference) => reference.identifier.name === aliasName) ||
      current.through.some((reference) => reference.identifier.name === aliasName)
    ) {
      return true;
    }
    for (const child of current.childScopes) pending.push(child);
  }
  return false;
}

/** `Omit<T, "key">` is not assignable to a type parameter `T`, although the spread copy was. */
function isInsideGenericDeclaration(node: Node): boolean {
  for (let current = parentOf(node); current !== null; current = parentOf(current)) {
    if ("typeParameters" in current && current.typeParameters != null) return true;
  }
  return false;
}

function hasUnsafeCopyReference(match: MatchContext, source: SourceCode): boolean {
  for (const reference of match.binding.references) {
    if (reference.identifier === match.copyId || reference.identifier === match.access.object) continue;
    if (
      (reference.isWrite() && reference.init !== true) ||
      reference.isTypeReference ||
      isInsideTypeQuery(reference.identifier) ||
      accessesDeletedProperty(reference.identifier, match.propName, source) ||
      escapesUnannotatedExportedReturn(reference.identifier, source)
    ) {
      return true;
    }
  }
  return false;
}

function isInsideTypeQuery(identifier: Node): boolean {
  let current: Node | null = parentOf(identifier);
  while (current !== null && current.type === "TSQualifiedName") {
    current = parentOf(current);
  }
  return current?.type === "TSTypeQuery";
}

function accessesDeletedProperty(identifier: Node, propName: string, source: SourceCode): boolean {
  const expression = outerExpression(identifier);
  const parent = parentOf(expression);
  if (parent === null) return false;
  if (parent.type === "MemberExpression" && parent.object === expression) {
    const name = staticPropertyName(parent, source);
    return name === propName || (parent.computed && name === null);
  }
  if (parent.type === "VariableDeclarator" && parent.init === expression && parent.id.type === "ObjectPattern") {
    return patternReadsProperty(parent.id, propName, source);
  }
  if (parent.type === "AssignmentExpression" && parent.right === expression && parent.left.type === "ObjectPattern") {
    return patternReadsProperty(parent.left, propName, source);
  }
  return false;
}

function patternReadsProperty(
  pattern: ESTree.ObjectPattern | ESTree.ObjectAssignmentTarget,
  propName: string,
  source: SourceCode,
): boolean {
  return pattern.properties.some((property) => {
    if (property.type !== "Property") return false;
    const direct = getPropertyName(property);
    if (direct !== null) return direct === propName;
    const computed = property.computed ? scopedStaticString(property.key, source) : null;
    return computed === null || computed === propName;
  });
}

function escapesUnannotatedExportedReturn(
  identifier: Node,
  source: SourceCode,
  visited: Set<TsVariable> = new Set(),
): boolean {
  if (isReturnedFromUnannotatedExport(identifier, source)) return true;
  const expression = outerExpression(identifier);
  const parent = parentOf(expression);
  if (
    parent?.type !== "VariableDeclarator" ||
    parent.init !== expression ||
    parent.id.type !== "Identifier" ||
    parent.id.typeAnnotation != null
  ) {
    return false;
  }
  const alias = findVariable(source.getScope(parent.id), parent.id.name);
  if (alias === null || visited.has(alias)) return false;
  visited.add(alias);
  return alias.references.some(
    (reference) => reference.identifier !== parent.id && escapesUnannotatedExportedReturn(reference.identifier, source, visited),
  );
}

function isReturnedFromUnannotatedExport(node: Node, source: SourceCode): boolean {
  let current: Node = node;
  let returned = false;
  for (let parent = parentOf(current); parent !== null; current = parent, parent = parentOf(current)) {
    if (parent.type === "ReturnStatement") {
      returned = true;
      continue;
    }
    if (!FUNCTION_TYPES.has(parent.type)) continue;
    const fn = parent as ESTree.Function | ESTree.ArrowFunctionExpression;
    const escapesFunction =
      returned || (fn.type === "ArrowFunctionExpression" && fn.body === current && current.type !== "BlockStatement");
    if (!escapesFunction || fn.returnType != null) return false;
    if (isExportedFunction(fn, source)) return true;
    returned = false;
  }
  return false;
}

function isExportedFunction(
  fn: ESTree.Function | ESTree.ArrowFunctionExpression,
  source: SourceCode,
): boolean {
  if (fn.type === "FunctionDeclaration") {
    const parent = parentOf(fn);
    if (parent?.type === "ExportNamedDeclaration" || parent?.type === "ExportDefaultDeclaration") return true;
    return fn.id !== null && parent?.type === "Program" && exportedBindingNames(source).has(fn.id.name);
  }
  return isExportedExpression(outerExpression(fn), source);
}

function isExportedExpression(node: Node, source: SourceCode): boolean {
  let current: Node = node;
  for (let parent = parentOf(current); parent !== null; current = outerExpression(parent), parent = parentOf(current)) {
    if (parent.type === "ExportDefaultDeclaration" || parent.type === "ExportNamedDeclaration") return true;
    if (parent.type === "MethodDefinition" || parent.type === "PropertyDefinition" || parent.type === "AccessorProperty") {
      return isExportedClassMember(parent, source);
    }
    if (parent.type === "VariableDeclarator") return parent.init === current && isExportedDeclarator(parent, source);
    if (parent.type === "AssignmentExpression") return parent.right === current && isCommonJsExportTarget(parent.left, source);
    if (!CONTAINER_EXPRESSION_TYPES.has(parent.type)) return false;
  }
  return false;
}

function isExportedClassMember(
  member: ESTree.MethodDefinition | ESTree.PropertyDefinition | ESTree.AccessorProperty,
  source: SourceCode,
): boolean {
  if (member.accessibility === "private" || member.key.type === "PrivateIdentifier") return false;
  const classBody = parentOf(member);
  const classNode = classBody === null ? null : parentOf(classBody);
  return classNode !== null && isExportedContainer(classNode, source);
}

function isExportedContainer(node: Node, source: SourceCode): boolean {
  const parent = parentOf(node);
  if (parent?.type === "ExportNamedDeclaration" || parent?.type === "ExportDefaultDeclaration") return true;
  if (node.type === "ClassDeclaration" && node.id !== null && parent?.type === "Program") {
    return exportedBindingNames(source).has(node.id.name);
  }
  if (parent?.type === "VariableDeclarator" && parent.init === node) {
    return isExportedDeclarator(parent, source);
  }
  return false;
}

function isExportedDeclarator(declarator: ESTree.VariableDeclarator, source: SourceCode): boolean {
  const declaration = parentOf(declarator);
  if (declaration?.type !== "VariableDeclaration") return false;
  const container = parentOf(declaration);
  if (container?.type === "ExportNamedDeclaration") return true;
  return (
    container?.type === "Program" &&
    declarator.id.type === "Identifier" &&
    exportedBindingNames(source).has(declarator.id.name)
  );
}

function isCommonJsExportTarget(left: Node, source: SourceCode): boolean {
  let current: Node = left;
  while (current.type === "MemberExpression") {
    if (isCommonJsExportReference(current, source)) return true;
    current = current.object;
  }
  return false;
}

function exportedBindingNames(source: SourceCode): ReadonlySet<string> {
  const program = source.ast;
  const cached = EXPORTED_NAMES.get(program);
  if (cached !== undefined) return cached;
  const names = new Set<string>();
  for (const statement of program.body) {
    if (statement.type === "ExportNamedDeclaration" && statement.source === null && statement.exportKind !== "type") {
      for (const specifier of statement.specifiers) {
        if (specifier.exportKind !== "type" && specifier.local.type === "Identifier") {
          names.add(specifier.local.name);
        }
      }
    } else if (statement.type === "ExportDefaultDeclaration" && statement.declaration.type === "Identifier") {
      names.add(statement.declaration.name);
    } else if (
      statement.type === "ExpressionStatement" &&
      statement.expression.type === "AssignmentExpression" &&
      isCommonJsExportTarget(statement.expression.left, source)
    ) {
      collectExportedIdentifiers(statement.expression.right, names);
    }
  }
  EXPORTED_NAMES.set(program, names);
  return names;
}

function collectExportedIdentifiers(node: Node, names: Set<string>): void {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "Identifier") {
    names.add(unwrapped.name);
    return;
  }
  if (unwrapped.type !== "ObjectExpression") return;
  for (const property of unwrapped.properties) {
    if (property.type === "Property") {
      const value = unwrapExpression(property.value);
      if (value.type === "Identifier") names.add(value.name);
    }
  }
}

function needsSemicolon(
  previous: ESTree.VariableDeclaration,
  statement: ESTree.ExpressionStatement,
  source: SourceCode,
): boolean {
  if (source.getText(previous).endsWith(";") || source.getText(statement).endsWith(";")) return true;
  const nextToken = source.getTokenAfter(statement);
  if (nextToken === null || nextToken.value === "}" || nextToken.value === ";") return false;
  const firstChar = nextToken.value[0];
  return (
    nextToken.loc.start.line === statement.loc.end.line ||
    (firstChar !== undefined && ASI_HAZARD_STARTS.has(firstChar))
  );
}
