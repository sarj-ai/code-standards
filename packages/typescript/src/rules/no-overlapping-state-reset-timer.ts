/** @fileoverview no-overlapping-state-reset-timer — detect overlapping discarded timers resetting React state or DOM class membership. */

import { defineRule, type ESTree, type Identifier, type Node, type Scope, type SourceCode, type TsVariable } from "../types.js";
import { directArgumentCall, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { importsReactValue, reactHook } from "../utils/react-prop-bindings.js";
import { stateForSetter } from "../utils/state-for-setter.js";
import { enclosingFunction, isConstDeclaration, stableConstInitializer, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticValue } from "../utils/static-string.js";

const NAME = "no-overlapping-state-reset-timer";
const GLOBAL_RECEIVERS: ReadonlySet<string> = new Set(["window", "globalThis", "self"]);
const EFFECT_HOOKS = ["useEffect", "useLayoutEffect", "useInsertionEffect"] as const;

function isGlobal(source: SourceCode, identifier: Identifier): boolean {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  return variable === null || variable.defs.length === 0;
}

function isDiscardedTimeout(source: SourceCode, node: ESTree.CallExpression): boolean {
  if (parentOf(outerExpression(node))?.type !== "ExpressionStatement" || node.optional) return false;
  const callee = unwrapExpression(node.callee);
  if (callee.type === "Identifier") return callee.name === "setTimeout" && isGlobal(source, callee);
  if (callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== "setTimeout") return false;
  const receiver = unwrapExpression(callee.object);
  return receiver.type === "Identifier" && GLOBAL_RECEIVERS.has(receiver.name) && isGlobal(source, receiver);
}

function callbackCall(argument: Node): { call: ESTree.CallExpression; guard: Node | null } | null {
  const callback = unwrapExpression(argument);
  if (callback.type !== "ArrowFunctionExpression" && callback.type !== "FunctionExpression") return null;
  const body = callback.body;
  if (body === null || (callback.type === "FunctionExpression" && callback.generator)) return null;
  const [statement] = body.type === "BlockStatement" ? body.body : [];
  const conditional = body.type === "BlockStatement" && body.body.length === 1 &&
    statement?.type === "IfStatement" && statement.alternate === null ? statement : null;
  const expression = conditional !== null ? soleExpression(conditional.consequent) :
    body.type === "BlockStatement" ? soleExpression(body) : body;
  if (expression === null) return null;
  const call = unwrapExpression(expression);
  return call.type === "CallExpression" && !call.optional ? { call, guard: conditional?.test ?? null } : null;
}

function soleExpression(node: Node): Node | null {
  if (node.type === "ExpressionStatement") return node.expression;
  if (node.type !== "BlockStatement") return null;
  const [statement] = node.body;
  return node.body.length === 1 && statement?.type === "ExpressionStatement" ? statement.expression : null;
}

function constantArgument(source: SourceCode, call: ESTree.CallExpression): { readonly value: unknown } | null {
  const [argument] = call.arguments;
  if (call.arguments.length !== 1 || argument === undefined || argument.type === "SpreadElement") return null;
  const direct = unwrapExpression(argument);
  if (direct.type === "Identifier" && direct.name === "undefined" && isGlobal(source, direct)) return { value: undefined };
  const named = direct.type === "Identifier" ? stableConstInitializer(source, direct) : null;
  const value = named === null ? direct : unwrapExpression(named.value);
  if ((value.type === "Literal" && !("regex" in value)) || (value.type === "TemplateLiteral" && value.expressions.length === 0)) {
    return staticValue(value);
  }
  return null;
}

function insideEffect(source: SourceCode, node: Node): boolean {
  for (let owner = enclosingFunction(node); owner !== null; owner = enclosingFunction(owner)) {
    const call = directArgumentCall(owner);
    if (call !== null && call.arguments[0] === outerExpression(owner) && EFFECT_HOOKS.some((hook) => reactHook(source, call.callee, hook))) return true;
  }
  return false;
}

function earlierDifferentUpdate(source: SourceCode, timer: ESTree.CallExpression, setter: TsVariable, reset: unknown): boolean {
  const owner = enclosingFunction(timer);
  if (owner === null) return false;
  return setter.references.some(({ identifier }) => {
    const callee = outerExpression(identifier);
    const call = parentOf(callee);
    if (call?.type !== "CallExpression" || call.callee !== callee || call.optional || call.range[1] > timer.range[0] ||
      enclosingFunction(call) !== owner) return false;
    const initial = constantArgument(source, call);
    return initial !== null && !Object.is(initial.value, reset);
  });
}

function classMutation(source: SourceCode, call: ESTree.CallExpression, method: string): { element: Identifier; token: string } | null {
  const callee = unwrapExpression(call.callee);
  if (call.optional || callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== method) return null;
  const list = unwrapExpression(callee.object);
  if (list.type !== "MemberExpression" || list.optional || getPropertyName(list) !== "classList") return null;
  const element = unwrapExpression(list.object);
  const token = constantArgument(source, call)?.value;
  return element.type === "Identifier" && typeof token === "string" ? { element, token } : null;
}

function overlappingClassReset(source: SourceCode, timer: ESTree.CallExpression, reset: ESTree.CallExpression, guard: Node | null): boolean {
  const removal = classMutation(source, reset, "remove");
  if (removal === null) return false;
  const owner = enclosingFunction(timer);
  if (owner === null) return false;
  const statement = parentOf(outerExpression(timer));
  const block = statement === null ? null : parentOf(statement);
  if (statement?.type !== "ExpressionStatement" || block?.type !== "BlockStatement" || block !== owner.body) return false;
  const previous = block.body[block.body.indexOf(statement) - 1];
  if (previous?.type !== "ExpressionStatement") return false;
  const expression = unwrapExpression(previous.expression);
  if (expression.type !== "CallExpression") return false;
  const addition = classMutation(source, expression, "add");
  if (addition === null || addition.token !== removal.token || addition.element.name !== removal.element.name) return false;

  const lookup = stableConstInitializer(source, removal.element);
  const element = lookup?.variable ?? findVariable(source.getScope(removal.element), removal.element.name);
  if (element === null ||
    (lookup !== null && (enclosingFunction(lookup.declaration) !== owner || !isDocumentLookup(source, lookup.value, "getElementById"))) ||
    (guard !== null && !connectivityGuard(source, guard, element)) ||
    findVariable(source.getScope(addition.element), addition.element.name) !== element) return false;
  return !keepsFirstExpiry(source, block.body, previous, element, removal.token) &&
    !insideEffect(source, timer) && (lookup !== null || assignedDocumentElement(source, element, expression, owner));
}

function assignedDocumentElement(
  source: SourceCode,
  element: TsVariable,
  addition: ESTree.CallExpression,
  owner: ESTree.Function | ESTree.ArrowFunctionExpression,
): boolean {
  const declaration = element.defs[0]?.node;
  if (element.defs.length !== 1 || declaration?.type !== "VariableDeclarator" ||
    declaration.id.type !== "Identifier" || declaration.init === null || enclosingFunction(declaration) !== owner) return false;
  const parent = parentOf(declaration);
  const initial = unwrapExpression(declaration.init);
  if (parent?.type !== "VariableDeclaration" || parent.kind !== "let" ||
    initial.type !== "Literal" || initial.raw !== "null") return false;

  // The timer closes over this invocation's local. Each write must select an
  // existing element before the unconditional addition in this function body.
  let selected = false;
  for (const reference of element.references) {
    if (reference.init === true || !reference.isWrite()) continue;
    const target = outerExpression(reference.identifier);
    const assignment = parentOf(target);
    if (assignment?.type !== "AssignmentExpression" || assignment.operator !== "=" || assignment.left !== target ||
      assignment.range[0] < declaration.range[1] || assignment.range[1] >= addition.range[0] ||
      reference.from.variableScope.block !== owner ||
      (!isDocumentLookup(source, assignment.right, "getElementById") && !isDocumentQueryMatch(source, assignment.right))) return false;
    selected = true;
  }
  return selected && !hasLexicalEval(element.scope);
}

function hasLexicalEval(scope: Scope): boolean {
  if (scope.through.some(({ identifier }) => isDirectEval(identifier))) return true;
  // In a non-strict scope, a local binding named eval can also hold the intrinsic.
  const scopes = [scope];
  for (let current = scopes.pop(); current !== undefined; current = scopes.pop()) {
    if (current.isStrict) continue;
    if (current.set.get("eval")?.references.some(({ identifier }) => isDirectEval(identifier))) return true;
    for (const child of current.childScopes) scopes.push(child);
  }
  return false;
}

function isDirectEval(identifier: Identifier): boolean {
  if (identifier.name !== "eval") return false;
  const callee = outerExpression(identifier);
  const call = parentOf(callee);
  return call?.type === "CallExpression" && !call.optional && call.callee === callee;
}

function isDocumentQueryMatch(source: SourceCode, value: Node): boolean {
  const match = unwrapExpression(value);
  if (match.type !== "Identifier") return false;
  const binding = findVariable(source.getScope(match), match.name);
  const declaration = binding?.defs[0]?.node;
  if (binding === null || binding.defs.length !== 1 || declaration?.type !== "VariableDeclarator" ||
    declaration.id.type !== "Identifier") return false;
  const parent = parentOf(declaration);
  if (parent?.type !== "VariableDeclaration" || parent.kind !== "const") return false;
  const loop = parentOf(parent);
  if (loop?.type !== "ForOfStatement" || loop.left !== parent || loop.await || !stableValueBinding(binding)) return false;
  const iterable = unwrapExpression(loop.right);
  if (iterable.type !== "Identifier") return isDocumentLookup(source, iterable, "querySelectorAll");
  const selection = stableConstInitializer(source, iterable);
  return selection !== null && isDocumentLookup(source, selection.value, "querySelectorAll") &&
    selection.variable.references.every((reference) => !reference.isRead() || reference.identifier === iterable);
}

function isDocumentLookup(source: SourceCode, value: Node, method: "getElementById" | "querySelectorAll"): boolean {
  const initializer = unwrapExpression(value);
  if (initializer.type !== "CallExpression" || initializer.optional) return false;
  const lookup = unwrapExpression(initializer.callee);
  if (lookup.type !== "MemberExpression" || lookup.optional || getPropertyName(lookup) !== method) return false;
  const receiver = unwrapExpression(lookup.object);
  return receiver.type === "Identifier" && receiver.name === "document" && isGlobal(source, receiver);
}

function connectivityGuard(source: SourceCode, guard: Node, variable: TsVariable): boolean {
  const test = unwrapExpression(guard);
  if (test.type !== "MemberExpression" || test.optional || getPropertyName(test) !== "isConnected") return false;
  const object = unwrapExpression(test.object);
  return object.type === "Identifier" && findVariable(source.getScope(object), object.name) === variable;
}

function keepsFirstExpiry(source: SourceCode, statements: readonly Node[], addition: Node, variable: TsVariable, token: string): boolean {
  for (const statement of statements) {
    if (statement === addition) return false;
    if (statement.type !== "IfStatement" || statement.alternate !== null) continue;
    const branch = statement.consequent;
    const exit = branch.type === "BlockStatement" && branch.body.length === 1 ? branch.body[0] : branch;
    if (exit?.type !== "ReturnStatement") continue;
    const test = unwrapExpression(statement.test);
    if (test.type !== "CallExpression") continue;
    const check = classMutation(source, test, "contains");
    if (check !== null && check.token === token && findVariable(source.getScope(check.element), check.element.name) === variable) return true;
  }
  return false;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Avoid discarded timers that reset React state or DOM classes after a newer update.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      noOverlappingStateResetTimer: "This discarded timeout can reset feedback after a newer invocation of the same handler, cutting it short. Cancel the previous timeout when scheduling a new one for the same state or element, or use effect cleanup with a distinct update token.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        const source = context.sourceCode;
        return !isTestFile(file) && !isGeneratedFile(file, source.text) &&
          (importsReactValue(source) || source.text.includes("classList"));
      },
      CallExpression(node) {
        const source = context.sourceCode;
        const [argument] = node.arguments;
        if (argument === undefined || !isDiscardedTimeout(source, node)) return;
        const callback = callbackCall(argument);
        if (callback === null) return;
        const { call: reset, guard } = callback;
        if (overlappingClassReset(source, node, reset, guard)) {
          context.report({ node, messageId: "noOverlappingStateResetTimer" });
          return;
        }
        if (guard !== null) return;
        const callee = unwrapExpression(reset.callee);
        if (callee.type !== "Identifier") return;
        const setter = findVariable(source.getScope(callee), callee.name);
        if (setter === null || stateForSetter(source, setter) === null) return;
        const declarator = setter.defs[0]?.node;
        if (declarator === undefined || !isConstDeclaration(parentOf(declarator))) return;
        const constant = constantArgument(source, reset);
        if (constant !== null && earlierDifferentUpdate(source, node, setter, constant.value) && !insideEffect(source, node)) {
          context.report({ node, messageId: "noOverlappingStateResetTimer" });
        }
      },
    };
  },
});
