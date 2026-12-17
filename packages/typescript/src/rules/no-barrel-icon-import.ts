/**
 * @fileoverview no-barrel-icon-import — disallow namespace wildcard imports from icon libraries.
 *
 * In a `"use client"` module, enumerating a dynamically imported icon library still compiles it
 * into the server bundle unless a `typeof window` guard lets the server build drop the import.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { hasLocalValueBinding } from "../utils/has-local-value-binding.js";
import { isGeneratedFile } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { staticString } from "../utils/static-string.js";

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

function isIconLibrary(source: string): boolean {
  return EXACT_ICON_PACKAGES.has(source) || ICON_PACKAGE_PREFIXES.some((prefix) => source.startsWith(prefix));
}

function isClientModule(program: ESTree.Program): boolean {
  const directives = program.body.map((statement) => statement.type === "ExpressionStatement" ? statement.directive : null);
  return directives.includes("use client") && !directives.includes("use server");
}

/** `Object.entries(await import(icons))`, directly or through one stable const binding. */
function enumeratedIconImport(node: ESTree.CallExpression, sourceCode: SourceCode): ESTree.ImportExpression | null {
  const { callee } = node;
  if (callee.type !== "MemberExpression" || callee.computed || callee.object.type !== "Identifier" ||
    callee.object.name !== "Object" || callee.property.name !== "entries" ||
    hasLocalValueBinding(sourceCode, callee.object)) return null;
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

export default defineRule({
  meta: {
    type: "problem",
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
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isGeneratedFile(file, context.sourceCode.text)) return false;
        clientModule = isClientModule(context.sourceCode.ast);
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
            context.report({
              node: specifier,
              messageId: "noBarrelIconImport",
              data: { source: node.source.value },
            });
          }
        }
      },
    };
  },
});
