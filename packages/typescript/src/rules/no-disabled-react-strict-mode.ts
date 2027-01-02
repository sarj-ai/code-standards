/**
 * @fileoverview no-disabled-react-strict-mode — report `reactStrictMode: false` in Next.js config files.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { forEachAstChild, isFunction, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { findVariable, getPropertyName, isUnshadowedGlobal } from "../utils/static-string.js";

const NAME = "no-disabled-react-strict-mode";
const NEXT_CONFIG_FILE = /(?:^|[/\\])next\.config\.(?:[cm]?js|m?ts)$/u;

type ConfigProperty = ESTree.ObjectProperty | ESTree.ObjectMethodProperty;

interface ResolveContext {
  readonly source: SourceCode;
  readonly active: Set<Node>;
  readonly objectCache: Map<ESTree.ObjectExpression, ConfigProperty | null>;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Do not disable React Strict Mode in Next.js config.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noDisabledReactStrictMode:
        "Keep React Strict Mode enabled in Next.js config; remove `reactStrictMode: false` so development catches impure renders and missing effect cleanups.",
    },
  },
  createOnce(context) {
    let reported = new Set<Node>();

    function reportIfDisabled(expression: Node): void {
      const state: ResolveContext = {
        source: context.sourceCode,
        active: new Set(),
        objectCache: new Map(),
      };
      for (const property of disabledStrictModeProperties(expression, state)) {
        if (reported.has(property)) continue;
        reported.add(property);
        context.report({ node: property, messageId: "noDisabledReactStrictMode" });
      }
    }

    return {
      before(): boolean | void {
        reported = new Set();
        if (
          !NEXT_CONFIG_FILE.test(context.filename) ||
          !context.sourceCode.text.includes("reactStrictMode")
        ) {
          return false;
        }
      },
      ExportDefaultDeclaration(node): void {
        reportIfDisabled(node.declaration);
      },
      ExportNamedDeclaration(node): void {
        if (node.source !== null || node.exportKind === "type") return;
        for (const specifier of node.specifiers) {
          if (specifier.exportKind === "type" || specifier.local.type !== "Identifier") continue;
          const exported =
            specifier.exported.type === "Identifier"
              ? specifier.exported.name
              : specifier.exported.value;
          if (exported === "default") reportIfDisabled(specifier.local);
        }
      },
      AssignmentExpression(node): void {
        if (node.operator !== "=" || !isCommonJsDefaultExport(node.left)) return;
        reportIfDisabled(node.right);
      },
    };
  },
});

function isCommonJsDefaultExport(left: Node): boolean {
  const target = unwrapExpression(left);
  if (target.type !== "MemberExpression") return false;
  const object = unwrapExpression(target.object);
  if (object.type !== "Identifier") return false;
  const property = getPropertyName(target);
  return (
    (object.name === "module" && property === "exports") ||
    (object.name === "exports" && property === "default")
  );
}

function disabledStrictModeProperties(
  node: Node,
  state: ResolveContext,
): readonly ConfigProperty[] {
  const current = unwrapExpression(node);
  if (state.active.has(current)) return [];
  state.active.add(current);
  try {
    if (current.type === "ObjectExpression") {
      const property = effectiveStrictModeProperty(current, state);
      return property !== null && isFalseLiteral(property.value) ? [property] : [];
    }

    if (current.type === "Identifier") {
      const target = resolveIdentifierValue(current, state.source);
      return target === null ? [] : disabledStrictModeProperties(target, state);
    }

    if (current.type === "CallExpression") {
      if (isObjectAssignCall(current, state.source)) {
        const merged = mergeStrictModeAcrossObjects(current.arguments, state);
        return merged !== null && isFalseLiteral(merged.value) ? [merged] : [];
      }
      const fromCallee = disabledStrictModeProperties(current.callee, state);
      const fromArgs = current.arguments.flatMap((argument) =>
        argument.type === "SpreadElement" ? [] : disabledStrictModeProperties(argument, state),
      );
      return [...fromCallee, ...fromArgs];
    }

    if (current.type === "ConditionalExpression") {
      return [
        ...disabledStrictModeProperties(current.consequent, state),
        ...disabledStrictModeProperties(current.alternate, state),
      ];
    }

    if (isFunction(current)) {
      return functionReturnExpressions(current, state.source).flatMap((returned) =>
        disabledStrictModeProperties(returned, state),
      );
    }

    return [];
  } finally {
    state.active.delete(current);
  }
}

function isObjectAssignCall(call: ESTree.CallExpression, source: SourceCode): boolean {
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "assign") return false;
  const object = unwrapExpression(callee.object);
  return (
    object.type === "Identifier" && object.name === "Object" && isUnshadowedGlobal(source, object)
  );
}

function mergeStrictModeAcrossObjects(
  items: readonly (ESTree.Expression | ESTree.SpreadElement)[],
  state: ResolveContext,
): ConfigProperty | null {
  let effective: ConfigProperty | null = null;
  for (const item of items) {
    if (item.type === "SpreadElement") continue;
    const resolved = resolveObjectExpression(item, state);
    if (resolved !== null) {
      const property = effectiveStrictModeProperty(resolved, state);
      if (property !== null) effective = property;
    }
  }
  return effective;
}

function effectiveStrictModeProperty(
  object: ESTree.ObjectExpression,
  state: ResolveContext,
): ConfigProperty | null {
  const cached = state.objectCache.get(object);
  if (cached !== undefined) return cached;
  let effective: ConfigProperty | null = null;
  for (const entry of object.properties) {
    if (entry.type === "SpreadElement") {
      const spreadObject = resolveObjectExpression(entry.argument, state);
      if (spreadObject !== null && !state.active.has(spreadObject)) {
        state.active.add(spreadObject);
        try {
          const inherited = effectiveStrictModeProperty(spreadObject, state);
          if (inherited !== null) effective = inherited;
        } finally {
          state.active.delete(spreadObject);
        }
      }
      continue;
    }
    if (entry.kind === "init" && !entry.method && getPropertyName(entry) === "reactStrictMode") {
      effective = entry;
    }
  }
  state.objectCache.set(object, effective);
  return effective;
}

function resolveObjectExpression(
  node: Node,
  state: ResolveContext,
): ESTree.ObjectExpression | null {
  const current = unwrapExpression(node);
  if (current.type === "ObjectExpression") return current;
  if (current.type !== "Identifier" || state.active.has(current)) return null;
  state.active.add(current);
  try {
    const target = resolveIdentifierValue(current, state.source);
    return target === null ? null : resolveObjectExpression(target, state);
  } finally {
    state.active.delete(current);
  }
}

function resolveIdentifierValue(identifier: Identifier, source: SourceCode): Node | null {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable === null || variable.defs.length !== 1) return null;
  const [definition] = variable.defs;
  if (definition === undefined) return null;
  if (definition.type === "FunctionName" && definition.node.type === "FunctionDeclaration") {
    return definition.node;
  }
  if (
    definition.type !== "Variable" ||
    definition.node.type !== "VariableDeclarator" ||
    definition.node.id.type !== "Identifier" ||
    definition.node.init === null
  ) {
    return null;
  }
  const isReassigned = variable.references.some(
    (reference) => reference.isWrite() && reference.identifier !== definition.name,
  );
  return isReassigned ? null : definition.node.init;
}

function functionReturnExpressions(
  fn: ESTree.Function | ESTree.ArrowFunctionExpression,
  source: SourceCode,
): readonly Node[] {
  if (fn.body === null) return [];
  if (fn.body.type !== "BlockStatement") return [fn.body];
  const returns: Node[] = [];
  const visit = (child: Node): void => {
    if (isFunction(child) || child.type === "ClassDeclaration" || child.type === "ClassExpression")
      return;
    if (child.type === "ReturnStatement") {
      if (child.argument !== null) returns.push(child.argument);
      return;
    }
    forEachAstChild(child, source.visitorKeys, visit);
  };
  forEachAstChild(fn.body, source.visitorKeys, visit);
  return returns;
}

function isFalseLiteral(node: Node): boolean {
  const value = unwrapExpression(node);
  return value.type === "Literal" && value.value === false;
}
