/**
 * @fileoverview prefer-effect-event-over-latest-ref — read the latest render value with useEffectEvent instead of
 * mirroring it into a ref from an effect.
 *
 * `useEffect(() => { latest.current = value; })` keeps a ref one commit behind the render so that another effect can
 * read the newest value without re-subscribing. React 19.2's `useEffectEvent` does exactly this without the extra
 * effect, the ref and the window in which the ref is stale. The rule fires only when every write to the ref is in
 * the mirroring effect and every other use is a `.current` read inside an effect callback of the same component.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable } from "../utils/static-string.js";
import { isImportedCall } from "./_import-binding.js";

const NAME = "prefer-effect-event-over-latest-ref";
const EFFECT_HOOKS: ReadonlySet<string> = new Set(["useEffect", "useLayoutEffect", "useInsertionEffect"]);
const REF_HOOKS: ReadonlySet<string> = new Set(["useRef"]);
const REACT_MODULES: ReadonlySet<string> = new Set(["react"]);

type Callback = ESTree.ArrowFunctionExpression | ESTree.Function;

/** The `X` of each `X.current = value;` statement or concise arrow body, or null when the body does anything else. */
function mirroredRefs(callback: Callback): ESTree.IdentifierReference[] | null {
  const { body } = callback;
  if (body == null) return null;
  if (body.type !== "BlockStatement") {
    const target = assignedCurrentTarget(body);
    return target === null ? null : [target];
  }
  if (body.body.length === 0) return null;
  const refs: ESTree.IdentifierReference[] = [];
  for (const statement of body.body) {
    if (statement.type !== "ExpressionStatement") return null;
    const target = assignedCurrentTarget(statement.expression);
    if (target === null) return null;
    refs.push(target);
  }
  return refs;
}

function assignedCurrentTarget(node: Node): ESTree.IdentifierReference | null {
  let expression = unwrapExpression(node);
  if (expression.type === "UnaryExpression" && expression.operator === "void") {
    expression = unwrapExpression(expression.argument);
  }
  if (expression.type !== "AssignmentExpression" || expression.operator !== "=") return null;
  return currentMember(expression.left);
}

function currentMember(node: Node): ESTree.IdentifierReference | null {
  if (node.type !== "MemberExpression" || node.computed || node.property.type !== "Identifier" || node.property.name !== "current" || node.object.type !== "Identifier") return null;
  return node.object;
}

function isWithin(node: Node, ancestor: Node): boolean {
  for (let current: Node | null = node; current !== null; current = parentOf(current)) {
    if (current === ancestor) return true;
  }
  return false;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Read the latest render value with useEffectEvent instead of mirroring it into a ref from an effect.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      preferEffectEvent:
        "This effect only copies render values into `{{refs}}` for other effects to read. Wrap the read in `useEffectEvent` and call it from those effects instead.",
    },
  },
  createOnce(context) {
    function isEffectCall(node: ESTree.CallExpression): boolean {
      return isImportedCall(context.sourceCode, node, EFFECT_HOOKS, REACT_MODULES);
    }

    /** Whether the ref is a `useRef` whose only writes are in `sync` and whose only reads are `.current` in other effects. */
    function onlyReadByEffects(ref: ESTree.IdentifierReference, sync: Callback): boolean {
      const variable = findVariable(context.sourceCode.getScope(ref), ref.name);
      const definition = variable?.defs[0];
      if (variable === null || variable.defs.length !== 1 || definition?.node.type !== "VariableDeclarator") return false;
      const init = definition.node.init;
      if (init === null || init === undefined) return false;
      const call = unwrapExpression(init);
      if (call.type !== "CallExpression" || !isImportedCall(context.sourceCode, call, REF_HOOKS, REACT_MODULES)) return false;
      const declared = definition.node.id;
      const uses = variable.references
        .filter(({ identifier }) => identifier !== declared)
        .map(({ identifier }) => referenceUse(identifier, sync));
      return !uses.includes("other") && uses.includes("read");
    }

    /** How one reference to the ref is used: written in `sync`, read in another effect, or anything else. */
    function referenceUse(identifier: Node, sync: Callback): "other" | "read" | "write" {
      const member = parentOf(identifier);
      if (member === null || currentMember(member) !== identifier) return "other";
      const holder = parentOf(member);
      const written = (holder?.type === "AssignmentExpression" && holder.left === member) || holder?.type === "UpdateExpression";
      if (written) return isWithin(member, sync) ? "write" : "other";
      return insideEffect(member, sync) ? "read" : "other";
    }

    /** The effect callback that lexically contains the node, other than `excluded`. */
    function insideEffect(node: Node, excluded: Callback): boolean {
      for (let current = parentOf(node); current !== null; current = parentOf(current)) {
        if (current === excluded) return false;
        const call = parentOf(current);
        const callback = current.type === "ArrowFunctionExpression" || current.type === "FunctionExpression";
        if (callback && call?.type === "CallExpression" && call.arguments[0] === current && isEffectCall(call)) return true;
      }
      return false;
    }

    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return !(isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) && context.sourceCode.text.includes(".current");
      },
      CallExpression(node: ESTree.CallExpression) {
        if (!isEffectCall(node)) return;
        const [first] = node.arguments;
        const callback = first === undefined ? undefined : unwrapExpression(first);
        if (callback?.type !== "ArrowFunctionExpression" && callback?.type !== "FunctionExpression") return;
        const refs = mirroredRefs(callback);
        if (refs === null || !refs.every((ref) => onlyReadByEffects(ref, callback))) return;
        context.report({ node, messageId: "preferEffectEvent", data: { refs: [...new Set(refs.map((ref) => ref.name))].join("`, `") } });
      },
    };
  },
});
