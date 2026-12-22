/**
 * @fileoverview no-nested-next-dynamic — detect direct lazy calls in functions and instance field initializers.
 */

import {
  defineRule,
  type ESTree,
  type Identifier,
  type Node,
  type SourceCode,
} from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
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
    } else if (specifier.type === "ImportSpecifier" && specifier.importKind !== "type") {
      const name = importedName(specifier.imported);
      if (name === "lazy") bindings.reactLazy.add(specifier.local.name);
      if (name === "default") bindings.reactNamespace.add(specifier.local.name);
    }
  }
}

function importedName(node: ESTree.ImportSpecifier["imported"]): string {
  return node.type === "Identifier" ? node.name : node.value;
}

function isLazyCallee(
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
    const object = unwrapExpression(callee.object);
    if (object.type !== "Identifier") return false;
    const fromNext = bindings.dynamicNamespace.has(object.name);
    const fromReact = bindings.reactNamespace.has(object.name);
    if (!fromNext && !fromReact) return false;
    const property = getPropertyName(callee);
    if ((fromNext && property === "default") || (fromReact && property === "lazy")) {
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

/** Computed keys run at class definition time. Instance field values run for each instance. */
function inInstanceFieldInitializer(node: Node): boolean {
  let child = node;
  let parent = parentOf(child);
  while (parent !== null) {
    if (parent.type === "PropertyDefinition" && !parent.static && parent.value === child) return true;
    child = parent;
    parent = parentOf(child);
  }
  return false;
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
        "Move direct calls to imported `next/dynamic(...)` and `React.lazy(...)` from functions or instance field initializers to module scope.",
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
    let instanceFieldDepth = 0;

    const enterFunction = () => {
      functionDepth += 1;
    };
    const exitFunction = () => {
      functionDepth -= 1;
    };

    return {
      before() {
        const text = context.sourceCode.text;
        // An escape can hide an import or property name from the literal checks.
        if (
          (!text.includes(NEXT_DYNAMIC_MODULE) && !text.includes("lazy") && !/\\[ux]/u.test(text)) ||
          context.filename.endsWith(".d.ts") ||
          isTestFile(context) ||
          isScriptFile(context) ||
          isGeneratedFile(context, text)
        ) {
          return false;
        }
        bindings = emptyBindings();
        functionDepth = 0;
        instanceFieldDepth = 0;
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
        if (!node.static) instanceFieldDepth += 1;
      },
      "PropertyDefinition:exit"(node: ESTree.PropertyDefinition) {
        if (!node.static) instanceFieldDepth -= 1;
      },
      CallExpression(node: ESTree.CallExpression) {
        if (
          (functionDepth === 0 && instanceFieldDepth === 0) ||
          !isLazyCallee(node.callee, context.sourceCode, bindings) ||
          (functionDepth === 0 && !inInstanceFieldInitializer(node))
        ) {
          return;
        }
        context.report({
          node,
          messageId: "noNestedNextDynamic",
        });
      },
    };
  },
});
