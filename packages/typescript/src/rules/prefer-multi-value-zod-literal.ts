/**
 * @fileoverview prefer-multi-value-zod-literal — use the Zod 4 multi-value literal API instead of a union of literal schemas.
 *
 * Port of the 18.x `prefer-multi-value-zod-literal` rule. Same
 * algorithm; test and generated files are skipped and per-file bindings are
 * reset in `before()`.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { isZodModule } from "../utils/zod.js";

const NAME = "prefer-multi-value-zod-literal";

type Identifier = Extract<Node, { type: "Identifier" }>;

function isStaticPrimitive(
  node: Node,
  sourceCode: SourceCode,
): boolean {
  node = unwrapExpression(node);
  if (node.type === "Literal") {
    return (
      node.value === null ||
      ["bigint", "boolean", "number", "string"].includes(typeof node.value)
    );
  }
  if (
    node.type === "TemplateLiteral" &&
    node.expressions.length === 0
  )
    return true;
  if (node.type === "Identifier" && node.name === "undefined") {
    const binding = findVariable(
      sourceCode.getScope(node),
      node.name,
    );
    return binding === null || binding.defs.length === 0;
  }
  return (
    node.type === "UnaryExpression" &&
    node.operator === "-" &&
    node.argument.type === "Literal" &&
    ["bigint", "number"].includes(typeof node.argument.value)
  );
}

function isStaticString(node: Node): boolean {
  node = unwrapExpression(node);
  return (
    (node.type === "Literal" && typeof node.value === "string") ||
    (node.type === "TemplateLiteral" &&
      node.expressions.length === 0)
  );
}

export default defineRule({
  meta: {
    defaultOptions: [{}],
    type: "suggestion",
    docs: {
      description:
        "Use the Zod 4 multi-value literal API instead of a union of literal schemas.",
      url: docsUrl(NAME),
    },
    schema: [
      {
        type: "object",
        additionalProperties: false,
        properties: {
          zodMajorVersion: { description: "Installed Zod major version used to validate multi-value literal support.", type: "integer", minimum: 4, maximum: 4 },
        },
      },
    ],
    messages: {
      useMultiValueLiteral:
        "Replace this literal-schema union with {{zod}}.literal([…]).",
    },
  },
  createOnce(context) {
    let sourceCode: SourceCode;
    let options: { zodMajorVersion?: 4 } | undefined;
    const zodBindings = new Set<TsVariable>();
    const zod4Bindings = new Set<TsVariable>();
    const namedBindings = new Map<TsVariable, "literal" | "union" | "xor">();

    function resolvedBinding(
      identifier: Identifier,
    ): TsVariable | null {
      return findVariable(
        sourceCode.getScope(identifier),
        identifier.name,
      );
    }

    function isZod4Binding(binding: TsVariable): boolean {
      return options?.zodMajorVersion === 4 || zod4Bindings.has(binding);
    }

    function literalCallValues(
      element: Node,
      unionBinding: TsVariable | null,
    ): { readonly values: Node[]; readonly zodName: string; readonly binding: TsVariable | null } | null {
      if (element.type !== "CallExpression" || element.optional || element.arguments.length !== 1) return null;
      const calleeInfo = literalCalleeInfo(element, unionBinding);
      if (calleeInfo === null) return null;
      const [rawArg] = element.arguments;
      if (rawArg === undefined || rawArg.type === "SpreadElement") return null;
      const arg = unwrapExpression(rawArg);
      if (isStaticPrimitive(arg, sourceCode)) return { values: [arg], ...calleeInfo };
      if (arg.type !== "ArrayExpression" || arg.elements.length === 0) return null;
      const values: Node[] = [];
      for (const item of arg.elements) {
        if (item === null || item.type === "SpreadElement") return null;
        const unwrapped = unwrapExpression(item);
        if (!isStaticPrimitive(unwrapped, sourceCode)) return null;
        values.push(unwrapped);
      }
      return { values, ...calleeInfo };
    }

    function primitiveLiteralValues(
      argument: ESTree.ArrayExpression,
      unionBinding: TsVariable | null,
    ): Node[] | null {
      const values: Node[] = [];
      for (const writtenElement of argument.elements) {
        const element =
          writtenElement === null ? null : unwrapExpression(writtenElement);
        const extracted = element === null ? null : literalCallValues(element, unionBinding);
        if (extracted === null) return null;
        values.push(...extracted.values);
      }
      return values;
    }

    function literalCalleeInfo(
      node: ESTree.CallExpression,
      unionBinding: TsVariable | null,
    ): { readonly zodName: string; readonly binding: TsVariable | null } | null {
      const callee = unwrapExpression(node.callee);
      if (callee.type === "Identifier") {
        const binding = resolvedBinding(callee);
        return binding !== null && isZod4Binding(binding) && namedBindings.get(binding) === "literal"
          ? { zodName: "z", binding: null }
          : null;
      }
      if (callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== "literal") return null;
      const receiver = unwrapExpression(callee.object);
      if (receiver.type !== "Identifier") return null;
      const binding = resolvedBinding(receiver);
      if (unionBinding !== null) return binding === unionBinding ? { zodName: receiver.name, binding } : null;
      return binding !== null && isZod4Binding(binding) && zodBindings.has(binding)
        ? { zodName: receiver.name, binding }
        : null;
    }

    function checkOrChain(node: ESTree.CallExpression): void {
      if (!isOuterOrChain(node)) return;
      const arms: Node[] = [];
      let current: Node = node;
      while (current.type === "CallExpression" && !current.optional && current.arguments.length === 1) {
        const callee = unwrapExpression(current.callee);
        if (callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== "or") break;
        const [right] = current.arguments;
        if (right === undefined || right.type === "SpreadElement") return;
        arms.push(unwrapExpression(right));
        current = unwrapExpression(callee.object);
      }
      arms.push(current);
      if (arms.length < 2) return;
      const values: Node[] = [];
      let sharedBinding: TsVariable | null | undefined;
      let zodName = "z";
      for (const arm of arms.reverse()) {
        const extracted = literalCallValues(arm, sharedBinding ?? null);
        if (extracted === null) return;
        if (sharedBinding === undefined) {
          sharedBinding = extracted.binding;
          zodName = extracted.zodName;
        } else if (sharedBinding !== extracted.binding) {
          return;
        }
        values.push(...extracted.values);
      }
      if (values.every(isStaticString)) return;
      context.report({
        node,
        messageId: "useMultiValueLiteral",
        data: { zod: zodName },
      });
    }

    function isOuterOrChain(node: ESTree.CallExpression): boolean {
      const parent = parentOf(node);
      if (parent?.type !== "MemberExpression" || parent.object !== node || getPropertyName(parent) !== "or") return true;
      const grandParent = parentOf(parent);
      return grandParent?.type !== "CallExpression" || grandParent.callee !== parent;
    }

    function unionCalleeInfo(callee: Node): { readonly unionBinding: TsVariable | null; readonly zodName: string } | null {
      if (callee.type === "Identifier") {
        const binding = resolvedBinding(callee);
        const named = binding === null ? undefined : namedBindings.get(binding);
        return binding !== null && isZod4Binding(binding) && (named === "union" || named === "xor")
          ? { unionBinding: null, zodName: "z" }
          : null;
      }
      if (callee.type !== "MemberExpression" || callee.optional) return null;
      const method = getPropertyName(callee);
      if (method !== "union" && method !== "xor") return null;
      const receiver = unwrapExpression(callee.object);
      if (receiver.type !== "Identifier") return null;
      const unionBinding = zod4Binding(receiver);
      return unionBinding === null ? null : { unionBinding, zodName: receiver.name };
    }

    /** The Zod namespace binding `receiver` names, when that Zod has the multi-value literal API. */
    function zod4Binding(receiver: Identifier): TsVariable | null {
      const binding = resolvedBinding(receiver);
      return binding !== null && isZod4Binding(binding) && zodBindings.has(binding) ? binding : null;
    }

    function recordZodSpecifier(
      specifier: ESTree.ImportDeclaration["specifiers"][number],
      isExplicitV4: boolean,
    ): void {
      const binding = resolvedBinding(specifier.local);
      if (binding === null) return;
      const imported = specifier.type === "ImportSpecifier" ? importSpecifierName(specifier) : "z";
      if (imported === "z") zodBindings.add(binding);
      else if (imported === "union" || imported === "xor" || imported === "literal") namedBindings.set(binding, imported);
      else return;
      if (isExplicitV4) zod4Bindings.add(binding);
    }

    return {
      before(): boolean | void {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        sourceCode = context.sourceCode;
        [options] = context.options as unknown as readonly [{ zodMajorVersion?: 4 }?];
        zodBindings.clear();
        zod4Bindings.clear();
        namedBindings.clear();
      },
      ImportDeclaration(node: ESTree.ImportDeclaration): void {
        if (!isZodModule(node.source.value)) return;
        const isExplicitV4 = /^zod\/v4(?:$|[-/])/.test(node.source.value);
        for (const specifier of node.specifiers) recordZodSpecifier(specifier, isExplicitV4);
      },
      CallExpression(node: ESTree.CallExpression): void {
        if (node.optional || node.arguments.length !== 1) return;
        const callee = unwrapExpression(node.callee);
        if (callee.type === "MemberExpression" && !callee.optional && getPropertyName(callee) === "or") {
          checkOrChain(node);
          return;
        }
        const [written] = node.arguments;
        const argument = written === undefined ? undefined : unwrapExpression(written);
        if (argument?.type !== "ArrayExpression" || argument.elements.length < 2) return;
        const union = unionCalleeInfo(callee);
        if (union === null) return;
        const values = primitiveLiteralValues(argument, union.unionBinding);
        if (values === null || values.every(isStaticString)) return;
        context.report({
          node,
          messageId: "useMultiValueLiteral",
          data: { zod: union.zodName },
        });
      },
    };
  },
});
