/**
 * @fileoverview no-nested-next-dynamic — require `next/dynamic(...)` calls at module scope rather than inside functions or components.
 */

import {
  defineRule,
  type ESTree,
  type Identifier,
  type Node,
  type SourceCode,
} from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isScriptFile, isTestFile } from "../utils/paths.js";
import { findVariable } from "../utils/static-string.js";

const NAME = "no-nested-next-dynamic";
const NEXT_DYNAMIC_MODULE = "next/dynamic";

function collectNextDynamicBindings(
  program: ESTree.Program,
  defaultBindings: Set<string>,
  namespaceBindings: Set<string>,
): void {
  for (const statement of program.body) {
    if (
      statement.type !== "ImportDeclaration" ||
      statement.importKind === "type" ||
      statement.source.value !== NEXT_DYNAMIC_MODULE
    ) {
      continue;
    }
    for (const specifier of statement.specifiers) {
      if (specifier.type === "ImportDefaultSpecifier") {
        defaultBindings.add(specifier.local.name);
      } else if (specifier.type === "ImportNamespaceSpecifier") {
        namespaceBindings.add(specifier.local.name);
      } else if (
        specifier.type === "ImportSpecifier" &&
        specifier.importKind !== "type" &&
        ((specifier.imported.type === "Identifier" && specifier.imported.name === "default") ||
          (specifier.imported.type === "Literal" && specifier.imported.value === "default"))
      ) {
        defaultBindings.add(specifier.local.name);
      }
    }
  }
}

function isNextDynamicCallee(
  calleeNode: Node,
  sourceCode: SourceCode,
  defaultBindings: ReadonlySet<string>,
  namespaceBindings: ReadonlySet<string>,
): boolean {
  const callee = unwrapExpression(calleeNode);
  if (callee.type === "Identifier" && defaultBindings.has(callee.name)) {
    return resolvesToImportBinding(sourceCode, callee);
  }
  if (
    callee.type === "MemberExpression" &&
    !callee.computed &&
    callee.property.type === "Identifier" &&
    callee.property.name === "default"
  ) {
    const object = unwrapExpression(callee.object);
    if (object.type === "Identifier" && namespaceBindings.has(object.name)) {
      return resolvesToImportBinding(sourceCode, object);
    }
  }
  return false;
}

function resolvesToImportBinding(sourceCode: SourceCode, identifier: Identifier): boolean {
  const variable = findVariable(sourceCode.getScope(identifier), identifier.name);
  if (variable === null || variable.defs.length === 0) return false;
  return variable.defs.every((def) => def.type === "ImportBinding");
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description:
        "Declare `next/dynamic(...)` lazy components at module top-level instead of inside functions or components.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noNestedNextDynamic:
        "Move `next/dynamic(...)` to module top-level. Calling `dynamic(...)` inside a component or function creates a new component identity on every call, remounting the lazy subtree and discarding state.",
    },
  },
  createOnce(context) {
    let defaultBindings = new Set<string>();
    let namespaceBindings = new Set<string>();
    let functionDepth = 0;

    const enterFunction = () => {
      functionDepth += 1;
    };
    const exitFunction = () => {
      functionDepth -= 1;
    };

    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (
          context.filename.endsWith(".d.ts") ||
          isTestFile(file) ||
          isScriptFile(file) ||
          isGeneratedFile(file, context.sourceCode.text) ||
          !context.sourceCode.text.includes(NEXT_DYNAMIC_MODULE)
        ) {
          return false;
        }
        defaultBindings = new Set();
        namespaceBindings = new Set();
        functionDepth = 0;
        collectNextDynamicBindings(
          context.sourceCode.ast,
          defaultBindings,
          namespaceBindings,
        );
        return defaultBindings.size > 0 || namespaceBindings.size > 0;
      },
      FunctionDeclaration: enterFunction,
      "FunctionDeclaration:exit": exitFunction,
      FunctionExpression: enterFunction,
      "FunctionExpression:exit": exitFunction,
      ArrowFunctionExpression: enterFunction,
      "ArrowFunctionExpression:exit": exitFunction,
      CallExpression(node: ESTree.CallExpression) {
        if (functionDepth === 0) return;
        if (
          isNextDynamicCallee(
            node.callee,
            context.sourceCode,
            defaultBindings,
            namespaceBindings,
          )
        ) {
          context.report({
            node,
            messageId: "noNestedNextDynamic",
          });
        }
      },
    };
  },
});
