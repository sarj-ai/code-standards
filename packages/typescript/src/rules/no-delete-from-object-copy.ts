/** @fileoverview no-delete-from-object-copy — Build an object copy without the property being omitted. */

import type { Comment, Fixer } from "@oxlint/plugins";

import { defineRule, type ESTree, type Node, type Scope, type SourceCode, type TsVariable } from "../types.js";
import { forEachOwnAstChild, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { hasCommentInSpan } from "../utils/comment-edits.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { findVariable, getPropertyName, isUnshadowedGlobal, staticPropertyName } from "../utils/static-string.js";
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
/** Calls that accept any object and return a type that does not depend on its properties. */
const TYPE_BLIND_CALLS: ReadonlySet<string> = new Set(["JSON.stringify", "Object.keys"]);
const FILE_HAS_WITH = new WeakMap<Node, boolean>();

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
    !everyUseIgnoresType(match, source) ||
    isInsideGenericDeclaration(match.previous) ||
    spreadsThis(match.value)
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

/** `Omit<T, "key">` hides what TypeScript knew about the properties of a type parameter `T`. */
function isInsideGenericDeclaration(node: Node): boolean {
  for (let current = parentOf(node); current !== null; current = parentOf(current)) {
    if ("typeParameters" in current && current.typeParameters != null) return true;
  }
  return false;
}

/** The type of a rest copy of `this` has no methods and no private members. */
function spreadsThis(value: ESTree.ObjectExpression): boolean {
  const [spread] = value.properties;
  return spread?.type === "SpreadElement" && unwrapExpression(spread.argument).type === "ThisExpression";
}

/** The rest copy lacks the property in its type, so code that takes the copy's type, or declares one, may stop compiling. */
function everyUseIgnoresType(match: MatchContext, source: SourceCode): boolean {
  return match.binding.references.every((reference) =>
    reference.identifier === match.copyId || reference.identifier === match.access.object ||
    (!reference.isWrite() && !reference.isTypeReference && readsOnlyOtherParts(reference.identifier, match.propName, source)));
}

function readsOnlyOtherParts(identifier: Node, propName: string, source: SourceCode): boolean {
  const expression = outerExpression(identifier);
  const parent = parentOf(expression);
  if (expression !== identifier) return false;
  if (parent?.type === "MemberExpression" && parent.object === expression) {
    const name = staticPropertyName(parent, source);
    return name !== null && name !== propName && !isCalled(outerExpression(parent));
  }
  if (parent?.type !== "CallExpression" || parent.arguments[0] !== expression) return false;
  const { callee } = parent;
  return callee.type === "MemberExpression" && callee.object.type === "Identifier" && isUnshadowedGlobal(source, callee.object) &&
    TYPE_BLIND_CALLS.has(`${callee.object.name}.${getPropertyName(callee) ?? ""}`);
}

function isCalled(member: Node): boolean {
  const use = parentOf(member);
  return (use?.type === "CallExpression" && use.callee === member) || (use?.type === "TaggedTemplateExpression" && use.tag === member);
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
