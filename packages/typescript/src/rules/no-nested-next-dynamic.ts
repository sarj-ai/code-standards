/**
 * @fileoverview no-nested-next-dynamic — require `next/dynamic(...)` and `React.lazy(...)` calls at module scope rather than inside functions or components.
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
import { findVariable, getPropertyName } from "../utils/static-string.js";

const NAME = "no-nested-next-dynamic";
const NEXT_DYNAMIC_MODULE = "next/dynamic";
const REACT_MODULE = "react";

interface LazyBindings {
  readonly dynamicDefault: Set<string>;
  readonly dynamicNamespace: Set<string>;
  readonly reactLazy: Set<string>;
  readonly reactNamespace: Set<string>;
}

function collectLazyBindings(program: ESTree.Program, bindings: LazyBindings): void {
  for (const statement of program.body) {
    if (statement.type !== "ImportDeclaration" || statement.importKind === "type") {
      continue;
    }
    if (statement.source.value === NEXT_DYNAMIC_MODULE) {
      collectNextDynamicSpecifiers(statement.specifiers, bindings);
    } else if (statement.source.value === REACT_MODULE) {
      collectReactLazySpecifiers(statement.specifiers, bindings);
    }
  }
}

function collectNextDynamicSpecifiers(
  specifiers: readonly ESTree.ImportDeclarationSpecifier[],
  bindings: LazyBindings,
): void {
  for (const specifier of specifiers) {
    if (specifier.type === "ImportDefaultSpecifier") {
      bindings.dynamicDefault.add(specifier.local.name);
    } else if (specifier.type === "ImportNamespaceSpecifier") {
      bindings.dynamicNamespace.add(specifier.local.name);
    } else if (
      specifier.type === "ImportSpecifier" &&
      specifier.importKind !== "type" &&
      importedName(specifier.imported) === "default"
    ) {
      bindings.dynamicDefault.add(specifier.local.name);
    }
  }
}

function collectReactLazySpecifiers(
  specifiers: readonly ESTree.ImportDeclarationSpecifier[],
  bindings: LazyBindings,
): void {
  for (const specifier of specifiers) {
    if (specifier.type === "ImportDefaultSpecifier" || specifier.type === "ImportNamespaceSpecifier") {
      bindings.reactNamespace.add(specifier.local.name);
    } else if (
      specifier.type === "ImportSpecifier" &&
      specifier.importKind !== "type" &&
      importedName(specifier.imported) === "lazy"
    ) {
      bindings.reactLazy.add(specifier.local.name);
    }
  }
}

function importedName(node: ESTree.ImportSpecifier["imported"]): string {
  return node.type === "Identifier" ? node.name : node.value;
}

function isNestedLazyCallee(
  calleeNode: Node,
  sourceCode: SourceCode,
  bindings: LazyBindings,
): boolean {
  const callee = unwrapExpression(calleeNode);
  if (callee.type === "Identifier") {
    if (bindings.dynamicDefault.has(callee.name) || bindings.reactLazy.has(callee.name)) {
      return resolvesToImportBinding(sourceCode, callee);
    }
    return false;
  }
  if (callee.type === "MemberExpression") {
    const property = getPropertyName(callee);
    const object = unwrapExpression(callee.object);
    if (object.type !== "Identifier" || property === null) return false;
    if (
      (property === "default" && bindings.dynamicNamespace.has(object.name)) ||
      (property === "lazy" && bindings.reactNamespace.has(object.name))
    ) {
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

function emptyBindings(): LazyBindings {
  return {
    dynamicDefault: new Set(),
    dynamicNamespace: new Set(),
    reactLazy: new Set(),
    reactNamespace: new Set(),
  };
}

function hasAnyBindings(bindings: LazyBindings): boolean {
  return (
    bindings.dynamicDefault.size > 0 ||
    bindings.dynamicNamespace.size > 0 ||
    bindings.reactLazy.size > 0 ||
    bindings.reactNamespace.size > 0
  );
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
        "Move `next/dynamic(...)` or `React.lazy(...)` to module top-level. Declaring a lazy component inside a component or function creates a new component identity on every call, remounting the lazy subtree and discarding state.",
    },
  },
  createOnce(context) {
    let bindings = emptyBindings();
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
        const text = context.sourceCode.text;
        if (
          context.filename.endsWith(".d.ts") ||
          isTestFile(file) ||
          isScriptFile(file) ||
          isGeneratedFile(file, text) ||
          (!text.includes(NEXT_DYNAMIC_MODULE) && !text.includes("lazy"))
        ) {
          return false;
        }
        bindings = emptyBindings();
        functionDepth = 0;
        collectLazyBindings(context.sourceCode.ast, bindings);
        return hasAnyBindings(bindings);
      },
      FunctionDeclaration: enterFunction,
      "FunctionDeclaration:exit": exitFunction,
      FunctionExpression: enterFunction,
      "FunctionExpression:exit": exitFunction,
      ArrowFunctionExpression: enterFunction,
      "ArrowFunctionExpression:exit": exitFunction,
      PropertyDefinition(node: ESTree.PropertyDefinition) {
        if (!node.static) functionDepth += 1;
      },
      "PropertyDefinition:exit"(node: ESTree.PropertyDefinition) {
        if (!node.static) functionDepth -= 1;
      },
      CallExpression(node: ESTree.CallExpression) {
        if (functionDepth === 0) return;
        if (isNestedLazyCallee(node.callee, context.sourceCode, bindings)) {
          context.report({
            node,
            messageId: "noNestedNextDynamic",
          });
        }
      },
    };
  },
});
