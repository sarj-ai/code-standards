/** @fileoverview no-renamed-default-import — import a named default export under the name it declares. */

import type { Fixer, FixFn } from "@oxlint/plugins";

import {
  defineRule,
  tsReference,
  tsVariable,
  type ESTree,
  type Node,
  type Scope,
  type SourceCode,
  type TsVariable,
} from "../types.js";
import { forEachOwnAstChild, outerExpression, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { findVariable } from "../utils/static-string.js";
import { findTypeBinding } from "../utils/type-binding.js";
import { hasIdentifierNamed } from "../utils/unused-private-binding.js";
import { isFrameworkEntrypoint } from "./_is-framework-entrypoint.js";
import { relativeModuleDefaultName, relativeModulePath } from "./_relative-module.js";

const NAME = "no-renamed-default-import";
const VALID_IDENTIFIER_RE = /^[$_\p{ID_Start}][$\u200c\u200d\p{ID_Continue}]*$/u;
const LOWERCASE_START_RE = /^[a-z]/u;
const RESERVED_NAMES: ReadonlySet<string> = new Set([
  "arguments",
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
  "eval",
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

interface FileHazards {
  readonly hasDynamicScopeHazard: boolean;
}

function collectFileHazards(sourceCode: Readonly<SourceCode>): FileHazards {
  return {
    hasDynamicScopeHazard: hasIdentifierNamed(sourceCode, "eval") || hasWithStatement(sourceCode),
  };
}

function buildSafeFix(
  specifier: ESTree.ImportDefaultSpecifier,
  declaration: ESTree.ImportDeclaration,
  declared: string,
  sourceCode: Readonly<SourceCode>,
  hazards: FileHazards,
  claimedTargets: Set<string>,
): FixFn | null {
  const targets = planRenameTargets(specifier, declaration, declared, sourceCode, hazards, claimedTargets);
  if (targets === null) return null;
  claimedTargets.add(declared);
  return (fixer: Fixer) => targets.map((target) => fixer.replaceText(target, declared));
}

function planRenameTargets(
  specifier: ESTree.ImportDefaultSpecifier,
  declaration: ESTree.ImportDeclaration,
  declared: string,
  sourceCode: Readonly<SourceCode>,
  hazards: FileHazards,
  claimedTargets: ReadonlySet<string>,
): readonly Node[] | null {
  const local = specifier.local.name;
  if (
    hazards.hasDynamicScopeHazard ||
    !isValidDeclaredName(declared) ||
    claimedTargets.has(declared) ||
    sourceCode.getCommentsInside(specifier).length > 0 ||
    hasTokenOrCommentHazard(specifier.local, local, sourceCode) ||
    isReExported(sourceCode.ast, local)
  ) {
    return null;
  }

  const variable = findImportedVariable(specifier, declaration, sourceCode);
  if (variable === null) return null;

  const moduleScope = variable.scope;
  if (
    hasModuleOrGlobalCollision(moduleScope, declared, sourceCode) ||
    hasLocalTypePositionUse(sourceCode, local, moduleScope)
  ) {
    return null;
  }

  const targets = collectSafeReferenceTargets(variable, specifier.local, local, declared, moduleScope, sourceCode);
  if (targets === null) return null;

  return hasOverlappingRanges(targets) ? null : targets;
}

function isValidDeclaredName(name: string): boolean {
  return VALID_IDENTIFIER_RE.test(name) && !RESERVED_NAMES.has(name);
}

function findImportedVariable(
  specifier: ESTree.ImportDefaultSpecifier,
  declaration: ESTree.ImportDeclaration,
  sourceCode: Readonly<SourceCode>,
): TsVariable | null {
  const local = specifier.local.name;
  const matches = sourceCode
    .getDeclaredVariables(declaration)
    .map(tsVariable)
    .filter((item) => item.name === local && item.defs.some((def) => def.node === specifier));
  const [variable, extra] = matches;
  if (
    variable === undefined ||
    extra !== undefined ||
    variable.defs.length !== 1 ||
    variable.eslintUsed ||
    variable.scope.type !== "module"
  ) {
    return null;
  }
  return variable;
}

function isReExported(program: ESTree.Program, local: string): boolean {
  for (const statement of program.body) {
    if (statement.type === "ExportDefaultDeclaration") {
      const exported = outerExpression(statement.declaration);
      if (exported.type === "Identifier" && exported.name === local) return true;
    } else if (statement.type === "TSExportAssignment") {
      const exported = outerExpression(statement.expression);
      if (exported.type === "Identifier" && exported.name === local) return true;
    } else if (statement.type === "ExportNamedDeclaration" && statement.source === null) {
      if (statement.specifiers.some((spec) => spec.local.type === "Identifier" && spec.local.name === local)) {
        return true;
      }
    }
  }
  return false;
}

function hasModuleOrGlobalCollision(
  moduleScope: Scope,
  declared: string,
  sourceCode: Readonly<SourceCode>,
): boolean {
  if (moduleScope.set.has(declared) || findTypeBinding(moduleScope, declared) !== null) return true;

  const existing = findVariable(moduleScope, declared);
  if (existing !== null && (existing.scope === moduleScope || existing.defs.length > 0 || existing.references.length > 0)) {
    return true;
  }

  return (
    hasTopLevelDeclarationNamed(sourceCode.ast, declared) ||
    hasGlobalOrModuleReferenceNamed(sourceCode, moduleScope, declared) ||
    hasUnshadowedTypeOrJsxNamed(sourceCode, declared, moduleScope)
  );
}

function hasTopLevelDeclarationNamed(program: ESTree.Program, name: string): boolean {
  for (const statement of program.body) {
    if (statementDeclaresName(statement, name)) return true;
  }
  return false;
}

function statementDeclaresName(statement: ESTree.Statement, name: string): boolean {
  const inner =
    statement.type === "ExportNamedDeclaration" && statement.declaration !== null
      ? statement.declaration
      : statement;
  switch (inner.type) {
    case "FunctionDeclaration":
    case "ClassDeclaration":
    case "TSTypeAliasDeclaration":
    case "TSInterfaceDeclaration":
    case "TSEnumDeclaration":
    case "TSImportEqualsDeclaration":
      return inner.id?.type === "Identifier" && inner.id.name === name;
    case "TSModuleDeclaration":
      return inner.id.type === "Identifier" && inner.id.name === name;
    case "ImportDeclaration":
      return inner.specifiers.some((spec) => spec.local.name === name);
    default:
      return false;
  }
}

function hasGlobalOrModuleReferenceNamed(
  sourceCode: Readonly<SourceCode>,
  moduleScope: Scope,
  declared: string,
): boolean {
  for (const scope of sourceCode.scopeManager.scopes) {
    for (const rawRef of scope.references) {
      const ref = tsReference(rawRef);
      if (ref.identifier.name !== declared) continue;
      if (ref.resolved === null || ref.resolved.scope.type === "global" || ref.resolved.scope === moduleScope) {
        return true;
      }
    }
  }
  return false;
}

function hasUnshadowedTypeOrJsxNamed(
  sourceCode: Readonly<SourceCode>,
  name: string,
  moduleScope: Scope,
): boolean {
  if (!sourceCode.text.includes(name) && !sourceCode.text.includes("\\u")) return false;
  const pending: Node[] = [sourceCode.ast];
  const seen = new WeakSet<Node>();
  while (pending.length > 0) {
    const current = pending.pop();
    if (current === undefined || seen.has(current)) continue;
    seen.add(current);
    const root = typeOrJsxRootIdentifier(current);
    if (root !== null && root.name === name && !isShadowedBelowModule(sourceCode, root, name, moduleScope)) {
      return true;
    }
    forEachOwnAstChild(current, (child) => { pending.push(child); }, (key) => key !== "tokens" && key !== "comments");
  }
  return false;
}

function hasLocalTypePositionUse(
  sourceCode: Readonly<SourceCode>,
  local: string,
  moduleScope: Scope,
): boolean {
  const pending: Node[] = [sourceCode.ast];
  const seen = new WeakSet<Node>();
  while (pending.length > 0) {
    const current = pending.pop();
    if (current === undefined || seen.has(current)) continue;
    seen.add(current);
    const root = typePositionRootIdentifier(current);
    if (root !== null && root.name === local && !isShadowedBelowModule(sourceCode, root, local, moduleScope)) {
      return true;
    }
    forEachOwnAstChild(current, (child) => { pending.push(child); }, (key) => key !== "tokens" && key !== "comments");
  }
  return false;
}

function collectSafeReferenceTargets(
  variable: TsVariable,
  bindingIdentifier: ESTree.BindingIdentifier,
  local: string,
  declared: string,
  moduleScope: Scope,
  sourceCode: Readonly<SourceCode>,
): readonly Node[] | null {
  const byStart = new Map<number, Node>([[bindingIdentifier.range[0], bindingIdentifier]]);
  const jsxNodes = collectUnshadowedJsxReferences(sourceCode, local, moduleScope);
  const candidates: Node[] = [...jsxNodes];

  for (const reference of variable.references) {
    if (reference.isWrite() || reference.isTypeReference || !reference.isValueReference) return null;
    candidates.push(reference.identifier);
  }

  for (const identifier of candidates) {
    if (
      !isSafeReferencePosition(identifier, local, declared) ||
      hasTokenOrCommentHazard(identifier, local, sourceCode) ||
      isShadowedBelowModule(sourceCode, identifier, declared, moduleScope)
    ) {
      return null;
    }
    byStart.set(identifier.range[0], identifier);

    const closing = jsxClosingCounterpart(identifier, local);
    if (closing === "invalid") return null;
    if (closing !== null) {
      if (
        hasTokenOrCommentHazard(closing, local, sourceCode) ||
        isShadowedBelowModule(sourceCode, closing, declared, moduleScope)
      ) {
        return null;
      }
      byStart.set(closing.range[0], closing);
    }
  }

  return [...byStart.values()].toSorted((left, right) => left.range[0] - right.range[0]);
}

function collectUnshadowedJsxReferences(
  sourceCode: Readonly<SourceCode>,
  local: string,
  moduleScope: Scope,
): readonly Node[] {
  if (!sourceCode.text.includes("<")) return [];
  const results: Node[] = [];
  const pending: Node[] = [sourceCode.ast];
  const seen = new WeakSet<Node>();
  while (pending.length > 0) {
    const current = pending.pop();
    if (current === undefined || seen.has(current)) continue;
    seen.add(current);
    const root = jsxValueRootIdentifier(current);
    if (root !== null && root.name === local && !isShadowedBelowModule(sourceCode, root, local, moduleScope)) {
      results.push(root);
    }
    forEachOwnAstChild(current, (child) => { pending.push(child); }, (key) => key !== "tokens" && key !== "comments");
  }
  return results;
}

function isSafeReferencePosition(identifier: Node, local: string, declared: string): boolean {
  const parent = parentOf(identifier);
  if (
    parent === null ||
    (parent.type === "Property" && parent.shorthand) ||
    parent.type === "ExportSpecifier" ||
    ((parent.type === "JSXOpeningElement" || parent.type === "JSXClosingElement") &&
      parent.name === identifier &&
      isLowercaseStart(local) !== isLowercaseStart(declared))
  ) {
    return false;
  }
  const outerParent = parentOf(outerExpression(identifier));
  return outerParent?.type !== "ExportDefaultDeclaration" && outerParent?.type !== "TSExportAssignment";
}

function jsxClosingCounterpart(identifier: Node, local: string): Node | "invalid" | null {
  let current: Node = identifier;
  let parent = parentOf(current);
  while (parent?.type === "JSXMemberExpression" && parent.object === current) {
    current = parent;
    parent = parentOf(current);
  }
  if (parent?.type !== "JSXOpeningElement" || parent.name !== current) return null;
  const element = parentOf(parent);
  if (element?.type !== "JSXElement" || element.closingElement === null) return null;
  const closingRoot = leftmostJsxIdentifier(element.closingElement.name);
  if (closingRoot === null || closingRoot.name !== local) return "invalid";
  return closingRoot;
}

function typeOrJsxRootIdentifier(node: Node): (Node & { readonly name: string }) | null {
  const typeRoot = typePositionRootIdentifier(node);
  if (typeRoot !== null) return typeRoot;
  return jsxValueRootIdentifier(node);
}

function jsxValueRootIdentifier(node: Node): (Node & { readonly name: string }) | null {
  if (node.type !== "JSXOpeningElement" && node.type !== "JSXClosingElement") return null;
  const name = node.name;
  switch (name.type) {
    case "JSXIdentifier":
      return isLowercaseStart(name.name) ? null : name;
    case "JSXMemberExpression":
      return leftmostJsxIdentifier(name);
    case "JSXNamespacedName":
      return null;
    default:
      void (name satisfies never);
      return null;
  }
}

function typePositionRootIdentifier(node: Node): (Node & { readonly name: string }) | null {
  switch (node.type) {
    case "TSTypeReference":
      return leftmostEntityIdentifier(node.typeName);
    case "TSTypeQuery":
      return leftmostEntityIdentifier(node.exprName);
    case "TSClassImplements":
    case "TSInterfaceHeritage":
      return leftmostExpressionIdentifier(node.expression);
    default:
      return null;
  }
}

function leftmostEntityIdentifier(node: Node): (Node & { readonly name: string }) | null {
  let current: Node = node;
  while (current.type === "TSQualifiedName") current = current.left;
  return current.type === "Identifier" ? current : null;
}

function leftmostExpressionIdentifier(node: Node): (Node & { readonly name: string }) | null {
  let current: Node = node;
  while (current.type === "MemberExpression") current = current.object;
  return current.type === "Identifier" ? current : null;
}

function leftmostJsxIdentifier(node: Node): (Node & { readonly name: string }) | null {
  let current: Node = node;
  while (current.type === "JSXMemberExpression") current = current.object;
  return current.type === "JSXIdentifier" ? current : null;
}

function isShadowedBelowModule(
  sourceCode: Readonly<SourceCode>,
  node: Node,
  name: string,
  moduleScope: Scope,
): boolean {
  let scope: Scope | null = sourceCode.getScope(node);
  while (scope !== null && scope !== moduleScope) {
    if (scope.set.has(name)) return true;
    scope = scope.upper;
  }
  return false;
}

function isLowercaseStart(name: string): boolean {
  return LOWERCASE_START_RE.test(name);
}

function hasTokenOrCommentHazard(target: Node, expectedText: string, sourceCode: Readonly<SourceCode>): boolean {
  const [start, end] = target.range;
  return (
    sourceCode.getText(target) !== expectedText ||
    sourceCode.getCommentsInside(target).length > 0 ||
    sourceCode.getAllComments().some((comment) => comment.range[0] < end && comment.range[1] > start)
  );
}

function hasOverlappingRanges(nodes: readonly Node[]): boolean {
  for (let index = 1; index < nodes.length; index += 1) {
    const previous = nodes[index - 1];
    const current = nodes[index];
    if (previous !== undefined && current !== undefined && current.range[0] < previous.range[1]) {
      return true;
    }
  }
  return false;
}

function hasWithStatement(sourceCode: Readonly<SourceCode>): boolean {
  if (!sourceCode.text.includes("with")) return false;
  const pending: Node[] = [sourceCode.ast];
  const seen = new WeakSet<Node>();
  while (pending.length > 0) {
    const current = pending.pop();
    if (current === undefined || seen.has(current)) continue;
    seen.add(current);
    if (current.type === "WithStatement") return true;
    forEachOwnAstChild(current, (child) => { pending.push(child); }, (key) => key !== "tokens" && key !== "comments");
  }
  return false;
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: { description: "Import a named default export under the name its module declares.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      renamedDefault: "This default import names `{{declared}}` as `{{local}}`. Export it by name (`export function {{declared}}`) and import `{ {{declared}} }`.",
    },
  },
  createOnce(context) {
    let hazards: FileHazards | null = null;
    const claimedTargets = new Set<string>();

    return {
      before() {
        hazards = null;
        claimedTargets.clear();
        const text = context.sourceCode.text;
        return text.includes("import") && !isGeneratedFile(context, text);
      },
      ImportDefaultSpecifier(node) {
        const declaration = node.parent;
        if (declaration.type !== "ImportDeclaration" || declaration.importKind === "type") return;
        const path = relativeModulePath(context.filename, declaration.source.value);
        if (path === null || isFrameworkEntrypoint(path, "default")) return;
        const declared = relativeModuleDefaultName(path);
        if (declared === null || declared === node.local.name) return;

        hazards ??= collectFileHazards(context.sourceCode);
        const fix = buildSafeFix(node, declaration, declared, context.sourceCode, hazards, claimedTargets);
        context.report({
          node,
          messageId: "renamedDefault",
          data: { declared, local: node.local.name },
          ...(fix !== null && { fix }),
        });
      },
    };
  },
});
