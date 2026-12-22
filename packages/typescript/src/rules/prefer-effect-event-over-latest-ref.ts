/**
 * @fileoverview prefer-effect-event-over-latest-ref — read the latest render value with useEffectEvent instead of
 * mirroring it into a ref from an effect.
 *
 * React 19.2's `useEffectEvent` can read the latest committed value without re-subscribing or waiting for a mirroring
 * effect to update a ref. The rule checks that the mirror owns every write and that the reads can stay in effects
 * or their callbacks within the same component or custom Hook.
 */

import { defineRule, type ESTree, type Node, type Scope, type SourceCode } from "../types.js";
import { isWrittenOrDeleted, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { hasSideEffect } from "../utils/has-side-effect.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { isImportedCall } from "./_import-binding.js";

const NAME = "prefer-effect-event-over-latest-ref";
const EFFECT_HOOKS: ReadonlySet<string> = new Set(["useEffect", "useLayoutEffect", "useInsertionEffect"]);
/** Effect hooks in the order React runs them within one commit. */
const EFFECT_PHASES: readonly ReadonlySet<string>[] = [new Set(["useInsertionEffect"]), new Set(["useLayoutEffect"]), new Set(["useEffect"])];
const REF_HOOKS: ReadonlySet<string> = new Set(["useRef"]);
const REACT_MODULES: ReadonlySet<string> = new Set(["react"]);

type Callback = ESTree.ArrowFunctionExpression | ESTree.Function;

interface MirrorEffect {
  readonly call: ESTree.CallExpression;
  readonly callback: Callback;
  readonly owner: Scope;
  readonly writes: ReadonlySet<Node>;
}

function effectParametersAreInert(callback: Callback, sourceCode: SourceCode): boolean {
  return callback.params.every((parameter) => {
    let binding: Node = parameter;
    if (parameter.type === "RestElement") binding = parameter.argument;
    if (parameter.type === "AssignmentPattern" && unwrapExpression(parameter.right).type === "Literal") {
      binding = parameter.left;
    }
    if (binding.type !== "Identifier") return false;
    const variable = findVariable(sourceCode.getScope(binding), binding.name);
    return variable !== null && variable.references.every(({ identifier }) => identifier === binding);
  });
}

/** The refs assigned by a mirror that returns no value. */
function mirroredRefs(callback: Callback, sourceCode: SourceCode): ESTree.IdentifierReference[] | null {
  const { body } = callback;
  if (body == null) return null;
  if (body.type !== "BlockStatement") {
    const expression = unwrapExpression(body);
    if (expression.type !== "UnaryExpression" || expression.operator !== "void") return null;
    const ref = assignedCurrentTarget(expression, sourceCode);
    return ref === null ? null : [ref];
  }
  if (body.body.length === 0) return null;
  const refs: ESTree.IdentifierReference[] = [];
  for (const statement of body.body) {
    if (statement.type !== "ExpressionStatement") return null;
    const ref = assignedCurrentTarget(statement.expression, sourceCode);
    if (ref === null) return null;
    refs.push(ref);
  }
  return refs;
}

function assignedCurrentTarget(node: Node, sourceCode: SourceCode): ESTree.IdentifierReference | null {
  let expression = unwrapExpression(node);
  if (expression.type === "UnaryExpression" && expression.operator === "void") {
    expression = unwrapExpression(expression.argument);
  }
  if (expression.type !== "AssignmentExpression" || expression.operator !== "=") return null;
  const ref = currentMember(expression.left);
  // A literal marks progress such as "mounted"; it is not a render value.
  return ref === null || unwrapExpression(expression.right).type === "Literal" || hasSideEffect(expression.right, sourceCode) ? null : ref;
}

function currentMember(node: Node): ESTree.IdentifierReference | null {
  if (node.type !== "MemberExpression" || getPropertyName(node) !== "current" || node.object.type !== "Identifier") return null;
  return node.object;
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
        "Declare a `useEffectEvent` that reads the latest render values mirrored in `{{refs}}`. Call it where the other effects read the refs, including inside their callbacks.",
    },
  },
  createOnce(context) {
    function isEffectCall(node: ESTree.CallExpression): boolean {
      return isImportedCall(context.sourceCode, node, EFFECT_HOOKS, REACT_MODULES);
    }

    /** Every access outside the recognized mirror assignments must be a latest-value read in another effect. */
    function onlyReadByEffects(ref: ESTree.IdentifierReference, mirror: MirrorEffect): boolean {
      const { sourceCode } = context;
      const variable = findVariable(sourceCode.getScope(ref), ref.name);
      const definition = variable?.defs[0];
      if (variable === null || variable.defs.length !== 1 || definition?.node.type !== "VariableDeclarator" || sourceCode.getScope(definition.node).variableScope !== mirror.owner) return false;
      const init = definition.node.init;
      if (init === null || init === undefined) return false;
      const call = unwrapExpression(init);
      if (call.type !== "CallExpression" || !isImportedCall(sourceCode, call, REF_HOOKS, REACT_MODULES)) return false;
      const declared = definition.node.id;
      const reads = variable.references.filter(({ identifier }) => identifier !== declared && !mirror.writes.has(identifier));
      return reads.length > 0 && reads.every(({ identifier }) => {
        const member = parentOf(identifier);
        return member?.type === "MemberExpression" && currentMember(member) === identifier &&
          !isWrittenOrDeleted(member) && insideEffect(member, mirror);
      });
    }

    function insideEffect(node: Node, mirror: MirrorEffect): boolean {
      const { sourceCode } = context;
      let direct = true;
      for (let current = parentOf(node); current !== null; current = parentOf(current)) {
        if (current === mirror.callback) return false;
        if (current.type === "FunctionDeclaration") direct = false;
        if (current.type !== "ArrowFunctionExpression" && current.type !== "FunctionExpression") continue;
        const call = parentOf(current);
        if (call?.type === "CallExpression" && call.arguments[0] === current && isEffectCall(call)) {
          return sourceCode.getScope(call).variableScope === mirror.owner && !(direct && runsBefore(call, mirror.call));
        }
        direct = false;
      }
      return false;
    }

    /** Whether `call` runs before `mirror` in a commit, so a direct read there sees the previous render's value. */
    function runsBefore(call: ESTree.CallExpression, mirror: ESTree.CallExpression): boolean {
      const phase = (effect: ESTree.CallExpression): number =>
        EFFECT_PHASES.findIndex((names) => isImportedCall(context.sourceCode, effect, names, REACT_MODULES));
      const order = phase(call) - phase(mirror);
      return order < 0 || order === 0 && call.range[0] < mirror.range[0];
    }

    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        const { sourceCode } = context;
        return !(isTestFile(file) || isGeneratedFile(file, sourceCode.text)) && sourceCode.text.includes("current");
      },
      CallExpression(node: ESTree.CallExpression) {
        if (!isEffectCall(node)) return;
        const { sourceCode } = context;
        const [first] = node.arguments;
        const callback = first === undefined ? undefined : unwrapExpression(first);
        if ((callback?.type !== "ArrowFunctionExpression" && callback?.type !== "FunctionExpression") ||
          callback.async || callback.type === "FunctionExpression" && callback.generator ||
          !effectParametersAreInert(callback, sourceCode)) return;
        const refs = mirroredRefs(callback, sourceCode);
        if (refs === null) return;
        const mirror = {
          call: node,
          callback,
          owner: sourceCode.getScope(node).variableScope,
          writes: new Set<Node>(refs),
        };
        if (!refs.every((ref) => onlyReadByEffects(ref, mirror))) return;
        context.report({ node, messageId: "preferEffectEvent", data: { refs: [...new Set(refs.map((ref) => ref.name))].join("`, `") } });
      },
    };
  },
});
