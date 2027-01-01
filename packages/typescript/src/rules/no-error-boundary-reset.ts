/** @fileoverview no-error-boundary-reset — report a retry button on a Next.js error page that never asks the server again. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { isFunction, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { declaresPackage } from "../utils/is-frontend-source.js";
import { scopedFilename } from "../utils/paths.js";
import { stableConstInitializer, stableFunctionDeclaration } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";

const NAME = "no-error-boundary-reset";
/** Next.js renders these files as error boundaries. It makes no routes from folders that start with an underscore. */
const ERROR_FILE = /(?:^|\/)app\/(?:[^_/][^/]*\/)*(?:global-)?error\.[jt]sx?$/u;
const NEXT: ReadonlySet<string> = new Set(["next"]);
const EVENT_PROP = /^on[A-Z]/u;

type FunctionNode = ESTree.Function | ESTree.ArrowFunctionExpression;

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Let the retry button of a Next.js error page fetch the page again.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      resetOnly:
        "`reset` shows the same server response again, so if the server failed, the error comes straight back. Use the `retry` prop (Next.js 16.3 and later), or call `router.refresh()` and `reset()` in one `startTransition`.",
    },
  },
  createOnce(context) {
    return {
      before(): boolean | void {
        if (!ERROR_FILE.test(scopedFilename(context)) || !declaresPackage(context.filename, NEXT)) return false;
      },
      ExportDefaultDeclaration(node): void {
        const source = context.sourceCode;
        const component = resolveFunction(node.declaration, source);
        if (component === null) return;
        for (const use of resetUses(component, source)) {
          if (isWholeEventHandler(use)) context.report({ node: use, messageId: "resetOnly" });
        }
      },
    };
  },
});

function resolveFunction(exported: Node, source: SourceCode): FunctionNode | null {
  const node = unwrapExpression(exported);
  if (isFunction(node)) return node;
  if (node.type !== "Identifier") return null;
  const value = stableConstInitializer(source, node)?.value;
  if (value === undefined) return stableFunctionDeclaration(source, node);
  const initializer = unwrapExpression(value);
  return isFunction(initializer) ? initializer : null;
}

/** Every read of the `reset` prop. A page that also takes `retry` offers both on purpose. */
function resetUses(component: FunctionNode, source: SourceCode): readonly Node[] {
  const [props] = component.params;
  if (props?.type === "Identifier") {
    const members = readsOf(props.name, component, source).map(parentOf).filter((node) => node?.type === "MemberExpression");
    return members.some((member) => getPropertyName(member) === "retry") ? [] : members.filter((member) => getPropertyName(member) === "reset");
  }
  if (props?.type !== "ObjectPattern" || propBinding(props, "retry") !== null) return [];
  const binding = propBinding(props, "reset");
  return binding === null ? [] : readsOf(binding, component, source);
}

function readsOf(name: string, component: FunctionNode, source: SourceCode): readonly Node[] {
  const variable = source.getDeclaredVariables(component).find((declared) => declared.name === name);
  return (variable?.references ?? []).filter((reference) => reference.isRead()).map(({ identifier }) => identifier);
}

/** The local name of a prop, with or without a default value. */
function propBinding(props: ESTree.ObjectPattern, name: string): string | null {
  for (const property of props.properties) {
    if (property.type !== "Property" || property.computed || property.key.type !== "Identifier" || property.key.name !== name) continue;
    const target = property.value.type === "AssignmentPattern" ? property.value.left : property.value;
    return target.type === "Identifier" ? target.name : null;
  }
  return null;
}

/** `onClick={reset}`, or a handler that does nothing but call it. Any other step could be the one that fetches the page. */
function isWholeEventHandler(use: Node): boolean {
  const value = outerValue(use);
  const parent = parentOf(value);
  if (parent?.type !== "CallExpression" || parent.callee !== value) return isEventProp(parent);
  let step: Node = outerValue(parent);
  let owner = parentOf(step);
  if (owner?.type === "UnaryExpression" && owner.operator === "void") {
    step = outerExpression(owner);
    owner = parentOf(step);
  }
  if (owner?.type === "ExpressionStatement" || owner?.type === "ReturnStatement") {
    const block = parentOf(owner);
    if (block?.type !== "BlockStatement" || block.body.length !== 1) return false;
    step = block;
    owner = parentOf(block);
  }
  if (owner === null || !isFunction(owner) || owner.body !== step) return false;
  return isEventProp(parentOf(outerExpression(owner)));
}

/** The expression around `reset?.()` or `props?.reset` that stands for the same value. */
function outerValue(node: Node): Node {
  const outer = outerExpression(node);
  const parent = parentOf(outer);
  return parent?.type === "ChainExpression" ? outerExpression(parent) : outer;
}

function isEventProp(container: Node | null): boolean {
  const attribute = container?.type === "JSXExpressionContainer" ? parentOf(container) : null;
  return attribute?.type === "JSXAttribute" && attribute.name.type === "JSXIdentifier" && EVENT_PROP.test(attribute.name.name);
}
