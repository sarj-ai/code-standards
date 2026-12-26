import type { CreateRule } from "@oxlint/plugins";

import type { ESTree, Node, SourceCode } from "../../src/types.js";
import { unwrapExpression } from "../../src/utils/ast.js";
import { hasLocalValueBinding } from "../../src/utils/has-local-value-binding.js";
import { importSpecifierName } from "../../src/utils/import-specifier-name.js";
import { reactHook } from "../../src/utils/react-prop-bindings.js";
import { intercept } from "./local-parent-state.js";

/** Let upstream check renamed React imports too. Only defer a whole, empty built-in collection. */
export function localUseState(rule: CreateRule): CreateRule {
  return {
    ...rule,
    meta: { ...rule.meta, fixable: "code" },
    create(context) {
      const source = context.sourceCode;
      const visitor = rule.create(intercept(context, (descriptor) => {
        const { node, messageId } = descriptor;
        if (messageId !== "invalid-initialization" || !emptyCollectionState(source, node)) {
          context.report(descriptor);
          return;
        }
        context.report({ node, messageId, fix: (fixer) => fixer.insertTextBefore(node, "() => ") });
      }));
      const aliases = new Set<string>();
      for (const item of source.ast.body) {
        if (item.type !== "ImportDeclaration" || item.source.value !== "react") continue;
        for (const specifier of item.specifiers) {
          if (specifier.type === "ImportSpecifier" && specifier.local.name !== "useState" &&
            importSpecifierName(specifier) === "useState") aliases.add(specifier.local.name);
        }
      }
      if (aliases.size === 0) return visitor;
      return {
        ...visitor,
        CallExpression(call) {
          const callee = unwrapExpression(call.callee) as ESTree.Expression;
          // Normalize only the name upstream reads. The arguments keep their original parents and bindings.
          if (callee.type === "Identifier" && aliases.has(callee.name) && reactHook(source, callee, "useState")) {
            visitor.CallExpression?.({ ...call, parent: call.parent, callee: { ...callee, name: "useState" } });
          } else visitor.CallExpression?.(call);
        },
      };
    },
  };
}

function emptyCollectionState(source: SourceCode, node: Node): boolean {
  if (node.type !== "NewExpression" || node.arguments.length !== 0 || node.callee.type !== "Identifier" ||
    (node.callee.name !== "Map" && node.callee.name !== "Set")) return false;
  const call = node.parent;
  return call.type === "CallExpression" && call.arguments.length === 1 && call.arguments[0] === node &&
    reactHook(source, call.callee, "useState") && !hasLocalValueBinding(source, node.callee);
}
