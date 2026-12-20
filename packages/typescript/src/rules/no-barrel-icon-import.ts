/**
 * @fileoverview no-barrel-icon-import — disallow namespace wildcard imports from icon libraries.
 *
 * In a `"use client"` module, enumerating a dynamically imported icon library still compiles it
 * into the server bundle unless a `typeof window` guard lets the server build drop the import.
 */

import type { Fixer, FixFn } from "@oxlint/plugins";

import {
  defineRule,
  tsVariable,
  type ESTree,
  type Node,
  type Scope,
  type SourceCode,
  type TsReference,
  type TsVariable,
} from "../types.js";
import { forEachOwnAstChild, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { hasLocalValueBinding } from "../utils/has-local-value-binding.js";
import { isGeneratedFile } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";
import { findTypeBinding } from "../utils/type-binding.js";
import { hasIdentifierNamed } from "../utils/unused-private-binding.js";

const NAME = "no-barrel-icon-import";
const EXACT_ICON_PACKAGES: ReadonlySet<string> = new Set([
  "lucide-react",
  "@tabler/icons-react",
  "@radix-ui/react-icons",
  "react-icons",
  "phosphor-react",
  "@phosphor-icons/react",
]);
const ICON_PACKAGE_PREFIXES: readonly string[] = [
  "lucide-react/",
  "@hugeicons/",
  "@heroicons/",
  "react-icons/",
  "@fortawesome/",
];
const ICON_PACKAGE_HINT_RE = /lucide-react|@tabler\/icons-react|@radix-ui\/react-icons|react-icons|phosphor-react|@phosphor-icons\/react|@hugeicons\/|@heroicons\/|@fortawesome\//u;
const ICON_ENUMERATION_METHODS: ReadonlySet<string> = new Set(["entries", "keys", "values"]);
const FORBIDDEN_MEMBER_NAMES: ReadonlySet<string> = new Set([
  "default",
  "__esModule",
  "arguments",
  "await",
  "break",
  "case",
  "catch",
  "class",
  "const",
  "continue",
  "debugger",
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

interface MemberReplacement {
  readonly node: ESTree.MemberExpression | ESTree.JSXMemberExpression;
  readonly name: string;
  readonly scope: Scope;
}

function isIconLibrary(source: string): boolean {
  return EXACT_ICON_PACKAGES.has(source) || ICON_PACKAGE_PREFIXES.some((prefix) => source.startsWith(prefix));
}

function isClientModule(program: ESTree.Program): boolean {
  const directives = program.body.map((statement) => statement.type === "ExpressionStatement" ? statement.directive : null);
  return directives.includes("use client") && !directives.includes("use server");
}

/** `Object.entries|keys|values(await import(icons))`, directly or through one stable const binding. */
function enumeratedIconImport(node: ESTree.CallExpression, sourceCode: SourceCode): ESTree.ImportExpression | null {
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression") return null;
  const object = unwrapExpression(callee.object);
  const method = getPropertyName(callee);
  if (
    object.type !== "Identifier" ||
    object.name !== "Object" ||
    method === null ||
    !ICON_ENUMERATION_METHODS.has(method) ||
    hasLocalValueBinding(sourceCode, object)
  ) {
    return null;
  }
  const first = node.arguments[0];
  let argument = first === undefined ? null : unwrapExpression(first);
  if (argument?.type === "Identifier") {
    const initializer = stableConstInitializer(sourceCode, argument);
    argument = initializer === null ? null : unwrapExpression(initializer.value);
  }
  if (argument?.type !== "AwaitExpression") return null;
  const imported = unwrapExpression(argument.argument);
  return imported.type === "ImportExpression" && isIconLibrary(staticString(imported.source) ?? "") ? imported : null;
}

/**
 * True unless the import is provably reachable in the server build. Any branch or earlier exit
 * gating the import that is not a recognized `typeof window` check is treated as uncertain.
 */
function mayBeServerExcluded(node: ESTree.ImportExpression, sourceCode: SourceCode): boolean {
  let child: Node = node;
  for (let parent = parentOf(child); parent !== null; child = parent, parent = parentOf(parent)) {
    if (branchMayExcludeServer(parent, child, sourceCode) || earlierExitMayExcludeServer(parent, child, sourceCode)) {
      return true;
    }
  }
  return false;
}

function branchMayExcludeServer(parent: Node, child: Node, sourceCode: SourceCode): boolean {
  if ((parent.type === "IfStatement" || parent.type === "ConditionalExpression") && child !== parent.test) {
    const guard = windowGuard(parent.test, sourceCode);
    return guard === null || (guard === "browser") === (child === parent.consequent);
  }
  if (parent.type !== "LogicalExpression" || child !== parent.right) return false;
  const guard = windowGuard(parent.left, sourceCode);
  return guard === null || parent.operator === "??" || (guard === "browser") === (parent.operator === "&&");
}

function earlierExitMayExcludeServer(parent: Node, child: Node, sourceCode: SourceCode): boolean {
  if (parent.type !== "BlockStatement" && parent.type !== "Program") return false;
  const statements: readonly Node[] = parent.body;
  return statements.slice(0, statements.indexOf(child)).some((statement) =>
    statement.type === "IfStatement" && statement.alternate === null && alwaysExits(statement.consequent) &&
    windowGuard(statement.test, sourceCode) !== "browser");
}

/** Whether `test` is true on the server (`"server"`) or in the browser, via an unshadowed `typeof window` check. */
function windowGuard(test: Node, sourceCode: SourceCode): "server" | "browser" | null {
  const node = unwrapExpression(test);
  if (node.type !== "BinaryExpression" || !["===", "==", "!==", "!="].includes(node.operator)) return null;
  const typeofWindow = [node.left, node.right].find((side) => {
    const operand = unwrapExpression(side);
    return operand.type === "UnaryExpression" && operand.operator === "typeof" &&
      operand.argument.type === "Identifier" && operand.argument.name === "window" &&
      !hasLocalValueBinding(sourceCode, operand.argument);
  });
  const other = typeofWindow === node.left ? node.right : node.left;
  if (typeofWindow === undefined || staticString(other) !== "undefined") return null;
  return node.operator.startsWith("=") ? "server" : "browser";
}

function alwaysExits(statement: Node): boolean {
  const last = statement.type === "BlockStatement" ? statement.body.at(-1) : statement;
  return last?.type === "ReturnStatement" || last?.type === "ThrowStatement";
}

function buildNamespaceFix(
  node: ESTree.ImportDeclaration,
  specifier: ESTree.ImportNamespaceSpecifier,
  sourceCode: SourceCode,
  claimedImportNames: Set<string>,
): FixFn | null {
  if (
    parentOf(node)?.type !== "Program" ||
    node.specifiers.length !== 1 ||
    node.specifiers[0] !== specifier ||
    node.phase !== null ||
    node.attributes.length > 0 ||
    sourceCode.getCommentsInside(node).length > 0 ||
    hasIdentifierNamed(sourceCode, "eval") ||
    hasWithStatement(sourceCode)
  ) {
    return null;
  }

  const variables = sourceCode.getDeclaredVariables(specifier).map(tsVariable);
  const variable = variables.length === 1 ? variables[0] : undefined;
  if (variable === undefined || variable.defs.length !== 1 || variable.references.length === 0) return null;

  const replacements: MemberReplacement[] = [];
  const memberNames = new Set<string>();
  for (const reference of variable.references) {
    const replacement = extractMemberReplacement(reference, sourceCode);
    if (
      replacement === null ||
      FORBIDDEN_MEMBER_NAMES.has(replacement.name) ||
      claimedImportNames.has(replacement.name)
    ) {
      return null;
    }
    replacements.push(replacement);
    memberNames.add(replacement.name);
  }

  const moduleScope = variable.scope;
  const globalScope = sourceCode.scopeManager.globalScope;
  for (const name of memberNames) {
    if (hasScopeBinding(moduleScope, name) || hasFreeGlobalReference(globalScope, name)) return null;
  }
  for (const { name, scope } of replacements) {
    if (hasScopeBinding(scope, name)) return null;
  }

  for (const name of memberNames) claimedImportNames.add(name);
  const sortedNames = [...memberNames].sort();
  return (fixer: Fixer) => [
    fixer.replaceText(specifier, `{ ${sortedNames.join(", ")} }`),
    ...replacements.map(({ node: target, name }) => fixer.replaceText(target, name)),
  ];
}

function hasWithStatement(sourceCode: SourceCode): boolean {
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

function extractMemberReplacement(reference: TsReference, sourceCode: SourceCode): MemberReplacement | null {
  if (reference.isWrite() || reference.isTypeReference || !reference.isValueReference) return null;
  const identifier = reference.identifier as Node;
  const parent = parentOf(identifier);
  if (parent === null) return null;

  if (parent.type === "MemberExpression") {
    if (
      parent.object !== identifier ||
      parent.computed ||
      parent.optional ||
      parent.property.type !== "Identifier" ||
      parent.range[0] !== identifier.range[0] ||
      sourceCode.getText(parent.property) !== parent.property.name ||
      sourceCode.getCommentsInside(parent).length > 0 ||
      isWrittenOrDeleted(parent) ||
      isCallOrTaggedCallee(parent)
    ) {
      return null;
    }
    return { node: parent, name: parent.property.name, scope: sourceCode.getScope(identifier) };
  }

  if (parent.type === "JSXMemberExpression") {
    const container = parentOf(parent);
    if (
      parent.object !== identifier ||
      parent.property.type !== "JSXIdentifier" ||
      parent.range[0] !== identifier.range[0] ||
      (container?.type !== "JSXOpeningElement" && container?.type !== "JSXClosingElement") ||
      container.name !== parent ||
      !/^[A-Z_$]/u.test(parent.property.name) ||
      sourceCode.getText(parent.property) !== parent.property.name ||
      sourceCode.getCommentsInside(parent).length > 0
    ) {
      return null;
    }
    return { node: parent, name: parent.property.name, scope: sourceCode.getScope(identifier) };
  }

  return null;
}

function isWrittenOrDeleted(member: ESTree.MemberExpression): boolean {
  let current: Node = outerExpression(member);
  for (let parent = parentOf(current); parent !== null; parent = parentOf(current)) {
    const target = enclosingWriteTarget(current, parent);
    if (target === null) return isDirectWriteOrDelete(parent, current);
    current = target;
  }
  return false;
}

function enclosingWriteTarget(current: Node, parent: Node): Node | null {
  if (parent.type === "ChainExpression" && parent.expression === current) return outerExpression(parent);
  if (
    parent.type === "ArrayPattern" ||
    parent.type === "RestElement" ||
    (parent.type === "AssignmentPattern" && parent.left === current)
  ) {
    return parent;
  }
  const pattern = parent.type === "Property" && parent.value === current ? parentOf(parent) : null;
  return pattern?.type === "ObjectPattern" ? pattern : null;
}

function isDirectWriteOrDelete(parent: Node, target: Node): boolean {
  return (
    (parent.type === "AssignmentExpression" && parent.left === target) ||
    ((parent.type === "ForOfStatement" || parent.type === "ForInStatement") && parent.left === target) ||
    (parent.type === "UpdateExpression" && parent.argument === target) ||
    (parent.type === "UnaryExpression" && parent.operator === "delete" && parent.argument === target)
  );
}

function isCallOrTaggedCallee(member: ESTree.MemberExpression): boolean {
  const outer = outerExpression(member);
  const parent = parentOf(outer);
  if (parent === null) return false;
  return (
    (parent.type === "CallExpression" && parent.callee === outer) ||
    (parent.type === "TaggedTemplateExpression" && parent.tag === outer)
  );
}

function hasScopeBinding(scope: Scope, name: string): boolean {
  return isBlockingVariable(findVariable(scope, name)) || isBlockingVariable(findTypeBinding(scope, name));
}

function isBlockingVariable(variable: TsVariable | null): boolean {
  return variable !== null && (
    variable.scope.type !== "global" ||
    variable.defs.length > 0 ||
    variable.references.length > 0
  );
}

function hasFreeGlobalReference(globalScope: Scope | null, name: string): boolean {
  return globalScope !== null && globalScope.through.some((reference) => reference.identifier.name === name);
}

export default defineRule({
  meta: {
    type: "problem",
    fixable: "code",
    docs: {
      description: "Disallow wildcard namespace imports from icon libraries.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noBarrelIconImport:
        "Avoid namespace wildcard import from '{{source}}'. It defeats icon tree-shaking and bloats client bundles; import only the specific icons you render.",
      noUnguardedIconEnumeration:
        "Enumerating every export of '{{source}}' in a 'use client' module also compiles the whole library into the server bundle. Guard the import with `typeof window === \"undefined\"` so the server build drops it, or import only the icons you render.",
    },
  },
  createOnce(context) {
    let clientModule = false;
    const reported = new WeakSet<ESTree.ImportExpression>();
    const claimedImportNames = new Set<string>();
    return {
      before() {
        const text = context.sourceCode.text;
        if (!ICON_PACKAGE_HINT_RE.test(text)) return false;
        const file = { filename: context.filename, cwd: context.cwd };
        if (isGeneratedFile(file, text)) return false;
        clientModule = isClientModule(context.sourceCode.ast);
        claimedImportNames.clear();
        return true;
      },
      CallExpression(node: ESTree.CallExpression) {
        if (!clientModule) return;
        const imported = enumeratedIconImport(node, context.sourceCode);
        if (imported === null || reported.has(imported) || mayBeServerExcluded(imported, context.sourceCode)) return;
        reported.add(imported);
        context.report({
          node: imported,
          messageId: "noUnguardedIconEnumeration",
          data: { source: staticString(imported.source) ?? "" },
        });
      },
      ImportDeclaration(node: ESTree.ImportDeclaration) {
        if (node.importKind === "type" || !isIconLibrary(node.source.value)) return;
        for (const specifier of node.specifiers) {
          if (specifier.type === "ImportNamespaceSpecifier") {
            const fix = buildNamespaceFix(node, specifier, context.sourceCode, claimedImportNames);
            context.report({
              node: specifier,
              messageId: "noBarrelIconImport",
              data: { source: node.source.value },
              ...(fix !== null && { fix }),
            });
          }
        }
      },
      ExportAllDeclaration(node: ESTree.ExportAllDeclaration) {
        if (node.exportKind === "type" || !isIconLibrary(node.source.value)) return;
        context.report({
          node,
          messageId: "noBarrelIconImport",
          data: { source: node.source.value },
        });
      },
    };
  },
});
