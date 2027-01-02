/**
 * @fileoverview no-unreleased-object-url-state — report Blob URLs stored in React state without an effect that
 * revokes them.
 *
 * A Blob URL keeps its Blob alive until `URL.revokeObjectURL` runs. When the URL lives in `useState`, replacing the
 * state, clearing it or unmounting the component drops the only reference without releasing the Blob. An effect
 * keyed on the state whose cleanup revokes it covers committed values, but cannot own an allocation that never commits.
 */

import { defineRule, type ESTree, type Node, type ObjectPropertyNode, type SourceCode, type TsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { GLOBAL_RECEIVERS } from "../utils/built-in-names.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { importsReactValue, reactHook } from "../utils/react-prop-bindings.js";
import { enclosingFunction, stableConstInitializer, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, staticPropertyName } from "../utils/static-string.js";

const NAME = "no-unreleased-object-url-state";
const EFFECT_HOOKS = ["useEffect", "useLayoutEffect"] as const;

/** The `useState` value that holds the URL, and the object property it sits under, if any. */
interface StoredUrl {
  readonly state: TsVariable;
  readonly property: string | null;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Release Blob URLs kept in React state when the state is replaced or unmounted",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      uncommittedObjectUrl:
        "This Blob URL is allocated after an await and passed to the `{{state}}` setter. The update can be discarded before its keyed effect runs. Store the Blob and allocate the URL in an effect that revokes the exact URL it creates.",
      noUnreleasedObjectUrlState:
        "This Blob URL is stored in `{{state}}`, but no effect keyed on `{{state}}` revokes it, so replacing the state or unmounting keeps the Blob alive. Store the Blob and create the URL in an effect that revokes it.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        return source.text.includes("createObjectURL") && !isTestFile(file) && !isGeneratedFile(file, source.text) &&
          importsReactValue(source);
      },
      CallExpression(node: Node) {
        const source = context.sourceCode;
        if (node.type !== "CallExpression" || !isUrlCall(source, node, "createObjectURL")) return;
        const stored = storedUrl(source, node);
        if (stored === null) return;
        if (!releasedByEffect(source, stored)) {
          context.report({ node, messageId: "noUnreleasedObjectUrlState", data: { state: stored.state.name } });
        } else if (inlinePublicationAfterAwait(node)) {
          context.report({ node, messageId: "uncommittedObjectUrl", data: { state: stored.state.name } });
        }
      },
    };
  },
});

/** Direct setter expression statement publishing the URL alone or as a plain object property. */
function inlinePublicationAfterAwait(allocation: ESTree.CallExpression): boolean {
  let argument = outerExpression(allocation);
  const property = parentOf(argument);
  if (property?.type === "Property") {
    const object = parentOf(property);
    if (object?.type !== "ObjectExpression" || plainKey(property as ObjectPropertyNode, argument) === null) return false;
    argument = outerExpression(object);
  }
  const setter = parentOf(argument);
  if (setter?.type !== "CallExpression" || setter.arguments[0] !== argument) return false;
  const statement = parentOf(outerExpression(setter));
  if (statement?.type !== "ExpressionStatement") return false;
  return precededByAwait(statement);
}

/** Inspect only the current statement list and enclosing guard branches, stopping at other control-flow boundaries. */
function precededByAwait(statement: ESTree.Statement): boolean {
  const parent = parentOf(statement);
  if (parent?.type === "IfStatement" && (parent.consequent === statement || parent.alternate === statement)) {
    return precededByAwait(parent);
  }
  const siblings = parent?.type === "BlockStatement" ? parent.body : parent?.type === "SwitchCase" ? parent.consequent : null;
  if (siblings === null) return false;
  const position = siblings.indexOf(statement);
  if (siblings.slice(0, position).some((previous) => {
    if (previous.type === "ExpressionStatement") return definitelyAwaits(previous.expression);
    return previous.type === "VariableDeclaration" && previous.declarations.some((declaration) =>
      declaration.init !== null && definitelyAwaits(declaration.init));
  })) return true;
  if (parent?.type !== "BlockStatement") return false;
  const guard = parentOf(parent);
  return guard?.type === "IfStatement" && (guard.consequent === parent || guard.alternate === parent) && precededByAwait(guard);
}

function definitelyAwaits(expression: Node): boolean {
  const value = unwrapExpression(expression);
  if (value.type === "AwaitExpression") return true;
  return value.type === "ConditionalExpression" && definitelyAwaits(value.consequent) && definitelyAwaits(value.alternate);
}

/** A one-argument `URL.<method>(...)` or `window/globalThis/self.URL.<method>(...)` call on the unshadowed global `URL`. */
function isUrlCall(source: SourceCode, node: ESTree.CallExpression, method: "createObjectURL" | "revokeObjectURL"): boolean {
  if (node.optional || node.arguments.length !== 1) return false;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression" || callee.optional || staticPropertyName(callee, source) !== method) return false;
  return isGlobalUrlReceiver(source, callee.object);
}

function isGlobalUrlReceiver(source: SourceCode, node: Node): boolean {
  const receiver = unwrapExpression(node);
  if (receiver.type === "Identifier" && receiver.name === "URL") {
    return !findVariable(source.getScope(receiver), "URL")?.defs.length;
  }
  if (
    receiver.type === "MemberExpression" &&
    !receiver.optional &&
    staticPropertyName(receiver, source) === "URL"
  ) {
    const root = unwrapExpression(receiver.object);
    return root.type === "Identifier" && GLOBAL_RECEIVERS.has(root.name) &&
      !findVariable(source.getScope(root), root.name)?.defs.length;
  }
  return false;
}

/** The URL passed to a `useState` setter (inline or via one unrevoked stable `const` binding), alone or as a plain property of an object literal. */
function storedUrl(source: SourceCode, call: ESTree.CallExpression): StoredUrl | null {
  const direct = storedExpression(source, call);
  if (direct !== null) return direct;
  const outer = outerExpression(call);
  const declarator = parentOf(outer);
  if (declarator?.type !== "VariableDeclarator" || declarator.init !== outer || declarator.id.type !== "Identifier") {
    return null;
  }
  const variable = (source.getDeclaredVariables(declarator) as TsVariable[])[0];
  if (variable === undefined || !stableValueBinding(variable) || isRevokedDirectly(source, variable) ||
    ownedByRef(source, variable)) return null;
  for (const reference of variable.references) {
    if (reference.identifier === declarator.id || !reference.isRead()) continue;
    const stored = storedExpression(source, reference.identifier);
    if (stored !== null) return stored;
  }
  return null;
}

function isRevokedDirectly(source: SourceCode, variable: TsVariable): boolean {
  return variable.references.some((reference) => {
    const outer = outerExpression(reference.identifier);
    const parent = parentOf(outer);
    return parent?.type === "CallExpression" && parent.arguments[0] === outer && isUrlCall(source, parent, "revokeObjectURL");
  });
}

/** The URL is also assigned to a `useRef` value that is revoked both outside effects and from an effect. */
function ownedByRef(source: SourceCode, variable: TsVariable): boolean {
  return variable.references.some((reference) => {
    const value = outerExpression(reference.identifier);
    const assignment = parentOf(value);
    if (assignment?.type !== "AssignmentExpression" || assignment.operator !== "=" || assignment.right !== value ||
      assignment.left.type !== "MemberExpression" || staticPropertyName(assignment.left, source) !== "current" ||
      assignment.left.object.type !== "Identifier") return false;
    const owner = stableConstInitializer(source, assignment.left.object);
    if (owner?.value.type !== "CallExpression" || !reactHook(source, owner.value.callee, "useRef")) return false;
    const revocations = owner.variable.references.flatMap((held) => revocationOf(source, held.identifier, "current") ?? []);
    return revocations.some((revoke) => enclosingEffect(source, revoke) === null) &&
      revocations.some((revoke) => enclosingEffect(source, revoke) !== null || helperRunsInEffect(source, revoke));
  });
}

/** The nearest function holding `node` is a named helper, optionally in `useCallback`, that an effect mentions. */
function helperRunsInEffect(source: SourceCode, node: Node): boolean {
  const helper = enclosingFunction(node);
  if (helper === null) return false;
  const callback = outerExpression(helper);
  const memo = parentOf(callback);
  const value = memo?.type === "CallExpression" && memo.arguments[0] === callback && reactHook(source, memo.callee, "useCallback")
    ? outerExpression(memo) : callback;
  const declaration = helper.type === "FunctionDeclaration" ? helper : parentOf(value);
  if (declaration?.type !== "FunctionDeclaration" && declaration?.type !== "VariableDeclarator") return false;
  const variable = (source.getDeclaredVariables(declaration) as TsVariable[]).find((item) => item.identifiers.some((name) => name === declaration.id));
  return variable?.references.some((reference) => enclosingEffect(source, reference.identifier) !== null) === true;
}

function storedExpression(source: SourceCode, expr: Node): StoredUrl | null {
  let value = outerExpression(expr);
  let parent = parentOf(value);
  let property: string | null = null;
  if (parent?.type === "Property") {
    const object = parentOf(parent);
    if (object?.type !== "ObjectExpression") return null;
    property = plainKey(parent as ObjectPropertyNode, value);
    if (property === null) return null;
    value = outerExpression(object);
    parent = parentOf(value);
  }
  const callback = enclosingSingleReturnCallback(value, parent);
  if (callback !== null) {
    value = outerExpression(callback);
    parent = parentOf(value);
  }
  if (parent?.type !== "CallExpression" || parent.optional || parent.arguments.length !== 1 || parent.arguments[0] !== value) {
    return null;
  }
  if (reactHook(source, parent.callee, "useState")) {
    const state = stateOfUseStateCall(source, parent);
    return state === null ? null : { state, property };
  }
  const setter = unwrapExpression(parent.callee);
  if (setter.type !== "Identifier") return null;
  const variable = findVariable(source.getScope(setter), setter.name);
  const state = variable === null ? null : stateOfSetter(source, variable);
  return state === null ? null : { state, property };
}

function enclosingSingleReturnCallback(value: Node, parent: Node | null): Node | null {
  if (parent?.type === "ArrowFunctionExpression" && parent.body === value) return parent;
  if (parent?.type !== "ReturnStatement" || parent.argument !== value) return null;
  const block = parentOf(parent);
  if (block?.type !== "BlockStatement" || block.body.length !== 1) return null;
  const fn = parentOf(block);
  return fn?.type === "ArrowFunctionExpression" || fn?.type === "FunctionExpression" ? fn : null;
}

function stateOfUseStateCall(source: SourceCode, call: ESTree.CallExpression): TsVariable | null {
  const declarator = parentOf(outerExpression(call));
  if (declarator?.type !== "VariableDeclarator" || declarator.id.type !== "ArrayPattern") return null;
  const [value] = declarator.id.elements;
  if (value?.type !== "Identifier") return null;
  const state = (source.getDeclaredVariables(declarator) as TsVariable[]).find((item) => item.identifiers.includes(value));
  return state !== undefined && stableValueBinding(state) ? state : null;
}

function plainKey(property: ObjectPropertyNode, value: Node): string | null {
  if (property.value !== value || property.computed || property.kind !== "init" || property.method) return null;
  const key = property.key;
  if (key.type === "Identifier") return key.name;
  return key.type === "Literal" && typeof key.value === "string" ? key.value : null;
}

/** The value binding of `const [value, setter] = useState(...)` for a stable setter binding. */
function stateOfSetter(source: SourceCode, setter: TsVariable): TsVariable | null {
  const definition = setter.defs[0];
  if (setter.defs.length !== 1 || definition?.type !== "Variable" || !stableValueBinding(setter)) return null;
  const declarator = definition.node;
  if (declarator.type !== "VariableDeclarator" || declarator.id.type !== "ArrayPattern") return null;
  const init = declarator.init === null ? null : unwrapExpression(declarator.init);
  const [value, update] = declarator.id.elements;
  if (init?.type !== "CallExpression" || init.optional || !reactHook(source, init.callee, "useState") ||
    update !== setter.identifiers[0] || value?.type !== "Identifier") return null;
  const state = (source.getDeclaredVariables(declarator) as TsVariable[]).find((item) => item.identifiers.includes(value));
  return state !== undefined && stableValueBinding(state) ? state : null;
}

/** Some `URL.revokeObjectURL(state)` or `URL.revokeObjectURL(state.property)` inside an effect keyed on `state`. */
function releasedByEffect(source: SourceCode, { state, property }: StoredUrl): boolean {
  return state.references.some((reference) => {
    const revoke = revocationOf(source, reference.identifier, property);
    return revoke !== null && insideKeyedEffect(source, revoke, state);
  });
}

/** The `URL.revokeObjectURL(read)` or `URL.revokeObjectURL(read.property)` call that releases this read. */
function revocationOf(source: SourceCode, read: Node, property: string | null): ESTree.CallExpression | null {
  const released = revokedExpression(read, property);
  const revoke = released === null ? null : parentOf(released);
  return revoke?.type === "CallExpression" && isUrlCall(source, revoke, "revokeObjectURL") && revoke.arguments[0] === released
    ? revoke : null;
}

function revokedExpression(read: Node, property: string | null): Node | null {
  const value = outerExpression(read);
  if (property === null) return value;
  const member = parentOf(value);
  if (member?.type !== "MemberExpression" || member.object !== value || member.computed ||
    member.property.type !== "Identifier" || member.property.name !== property) return null;
  const outer = outerExpression(member);
  const chain = parentOf(outer);
  return chain?.type === "ChainExpression" ? outerExpression(chain) : outer;
}

/** The nearest enclosing effect callback must list `state` in its dependency array. */
function insideKeyedEffect(source: SourceCode, node: Node, state: TsVariable): boolean {
  const dependencies = enclosingEffect(source, node)?.arguments[1];
  return dependencies?.type === "ArrayExpression" && dependencies.elements.some((element) =>
    element?.type === "Identifier" &&
    findVariable(source.getScope(element), element.name)?.identifiers[0] === state.identifiers[0]);
}

/** The nearest effect call whose callback contains `node`. */
function enclosingEffect(source: SourceCode, node: Node): ESTree.CallExpression | null {
  for (let current = parentOf(node); current !== null; current = parentOf(current)) {
    if (current.type !== "ArrowFunctionExpression" && current.type !== "FunctionExpression") continue;
    const callback = outerExpression(current);
    const call = parentOf(callback);
    if (call?.type === "CallExpression" && call.arguments[0] === callback &&
      EFFECT_HOOKS.some((hook) => reactHook(source, call.callee, hook))) return call;
  }
  return null;
}
