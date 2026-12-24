/** @fileoverview _updater-function-fix — wrap a setter argument in an updater when only the state it reads can change. */

import type { FixFn } from "@oxlint/plugins";

import type { ESTree, Identifier, Node, SourceCode, TsVariable } from "../types.js";
import { forEachOwnAstChild, isErasedExpression, outerExpression, parentOf } from "../utils/ast.js";
import { enclosingFunction, stableConstInitializer, stableValueBinding, typeOnlyReference } from "../utils/stable-value-binding.js";
import { stateForSetter } from "../utils/state-for-setter.js";
import { findVariable } from "../utils/static-string.js";

const PARAMETER = "previous";
const PRIMITIVE_TYPES: ReadonlySet<string> = new Set(["TSBooleanKeyword", "TSNumberKeyword", "TSStringKeyword"]);

interface StateWrite {
  readonly argument: Node;
  readonly state: TsVariable;
  readonly setter: TsVariable;
}

interface SettledReads {
  readonly state: TsVariable;
  readonly source: Readonly<SourceCode>;
  readonly reads: Node[];
}

/**
 * React may run an updater during the next render, so everything besides the state must keep its value until
 * then: the argument holds only literals, operators, settled bindings and direct reads of the state.
 */
export function updaterFunctionFix({ argument, state, setter }: StateWrite, source: Readonly<SourceCode>): FixFn | null {
  // A cast can name the setter's whole parameter type, which the updater would no longer match.
  if (isErasedExpression(argument)) return null;
  const handler = enclosingFunction(argument);
  if (handler === null || isCallArgument(handler) || writesBeside(argument, handler, setter) ||
    !hasPlainInitialValue(state) || !isReadBeside(state, setter) || callsBefore(argument, handler, source) || findVariable(source.getScope(argument), PARAMETER) !== null) return null;
  const reads: Node[] = [];
  if (!collectReads(argument, { state, source, reads }, !isContainer(argument))) return null;
  const isObject = source.getText(argument).startsWith("{");
  return (fixer) => [
    fixer.insertTextBefore(argument, `(${PARAMETER}) => ${isObject ? "(" : ""}`),
    ...reads.map((read) => fixer.replaceText(read, isShorthand(read) ? `${state.name}: ${PARAMETER}` : PARAMETER)),
    ...(isObject ? [fixer.insertTextAfter(argument, ")")] : []),
  ];
}

function isShorthand(read: Node): boolean {
  const parent = parentOf(read);
  return parent?.type === "Property" && parent.shorthand;
}

/** An effect, timer, promise or array callback can depend on when or how often it runs. */
function isCallArgument(handler: Node): boolean {
  const parent = parentOf(outerExpression(handler));
  return parent?.type === "CallExpression" || parent?.type === "NewExpression";
}

/** A second write in the handler, or a loop around this one, would add up instead of repeating one value. */
function writesBeside(argument: Node, handler: Node, setter: TsVariable): boolean {
  for (let current = parentOf(argument); current !== null && current !== handler; current = parentOf(current)) {
    if (/^(?:DoWhile|For|ForIn|ForOf|While)Statement$/u.test(current.type)) return true;
  }
  return setter.references.filter(({ identifier }) =>
    identifier.range[0] >= handler.range[0] && identifier.range[1] <= handler.range[1]).length !== 1;
}

/** Without a read outside every write, moving the reads into updaters leaves the state unused. */
function isReadBeside(state: TsVariable, setter: TsVariable): boolean {
  const writes = setter.references.map(({ identifier }) => directCall(identifier));
  return state.references.some((reference) => reference.isRead() && !typeOnlyReference(reference) &&
    !writes.some((write) => write !== null && isInside(reference.identifier, write)));
}

function directCall(callee: Node): Node | null {
  const parent = parentOf(outerExpression(callee));
  return parent?.type === "CallExpression" && parent.callee === outerExpression(callee) ? parent : null;
}

function isInside(node: Node, container: Node): boolean {
  return node.range[0] >= container.range[0] && node.range[1] <= container.range[1];
}

/** An earlier call may queue its own write, such as closing every menu before this one toggles. */
function callsBefore(argument: Node, handler: Node, source: Readonly<SourceCode>): boolean {
  const canWrite = (node: Node): boolean => {
    if (node.range[0] >= argument.range[0]) return false;
    const runsOtherCode = node.type === "NewExpression" || node.type === "TaggedTemplateExpression" ||
      (node.type === "CallExpression" && !isInside(argument, node) && parentOf(node)?.type !== "AwaitExpression" &&
        !isHarmlessCall(node.callee, handler, source));
    return runsOtherCode || forEachOwnAstChild(node, canWrite);
  };
  return forEachOwnAstChild(handler, canWrite);
}

/** Another useState setter, or a method of the handler's own parameter such as `event.preventDefault()`. */
function isHarmlessCall(callee: Node, handler: Node, source: Readonly<SourceCode>): boolean {
  const target = callee.type === "MemberExpression" ? callee.object : callee;
  if (target.type !== "Identifier") return false;
  const variable = findVariable(source.getScope(target), target.name);
  if (variable === null) return false;
  return callee.type === "MemberExpression"
    ? variable.defs[0]?.type === "Parameter" && variable.defs[0].node === handler
    : stateForSetter(source, variable) !== null;
}

/** An array or object holds any value; elsewhere React would call a function that a parameter holds. */
function isContainer(argument: Node): boolean {
  return argument.type === "ArrayExpression" || argument.type === "ObjectExpression";
}

/** TypeScript cannot have narrowed a state whose type is one primitive, one array or one inferred literal. */
function hasPlainInitialValue(state: TsVariable): boolean {
  const declaration = state.defs[0]?.node;
  if (declaration?.type !== "VariableDeclarator" || declaration.init === null ||
    declaration.id.type !== "ArrayPattern" || declaration.id.typeAnnotation) return false;
  const call = declaration.init;
  if (call.type !== "CallExpression") return false;
  const type = call.typeArguments?.params[0];
  if (type !== undefined) return call.arguments.length === 1 && (type.type === "TSArrayType" || PRIMITIVE_TYPES.has(type.type));
  const [initial] = call.arguments;
  return initial?.type === "ObjectExpression" || initial?.type === "TemplateLiteral" ||
    (initial?.type === "Literal" && ["boolean", "number", "string"].includes(typeof initial.value));
}

/** Collect the state reads, or stop at a value that could differ by the time the updater runs. */
function collectReads(node: Node, write: SettledReads, inContents: boolean): boolean {
  if (isErasedExpression(node)) return collectReads(node.expression, write, inContents);
  if (node.type === "Identifier") {
    if (!write.state.references.some((reference) => reference.identifier === node)) return isSettled(node, write, inContents);
    write.reads.push(node);
    return true;
  }
  if (node.type === "ObjectExpression") return node.properties.every((property) => collectField(property, write, inContents));
  const children = operands(node);
  return children !== null && children.every((child) => collectReads(child, write, inContents || readsContents(node)));
}

function collectField(property: ESTree.ObjectExpression["properties"][number], write: SettledReads, inContents: boolean): boolean {
  if (property.type === "SpreadElement") return collectReads(property.argument, write, true);
  return property.kind === "init" && !property.method &&
    (!property.computed || collectReads(property.key, write, true)) && collectReads(property.value, write, inContents);
}

/** Spreads and coercions look inside their operand, so a later mutation of that operand would show. */
function readsContents(node: Node): boolean {
  return node.type === "SpreadElement" || node.type === "TemplateLiteral" ||
    (node.type === "UnaryExpression" && node.operator !== "!") ||
    (node.type === "BinaryExpression" && node.operator !== "===" && node.operator !== "!==");
}

/** A never-reassigned parameter, or an awaited const that was not requested with the state. */
function isSettled(node: Identifier, { state, source }: SettledReads, inContents: boolean): boolean {
  const awaited = stableConstInitializer(source, node)?.value;
  if (awaited !== undefined) {
    return !inContents && awaited.type === "AwaitExpression" && !state.references.some(({ identifier }) =>
      identifier.range[0] >= awaited.range[0] && identifier.range[1] <= awaited.range[1]);
  }
  const variable = findVariable(source.getScope(node), node.name);
  const definition = variable?.defs[0];
  if (variable?.defs.length !== 1 || definition?.type !== "Parameter" || !stableValueBinding(variable)) return false;
  return !inContents || (definition.name.type === "Identifier" &&
    PRIMITIVE_TYPES.has(definition.name.typeAnnotation?.typeAnnotation.type ?? ""));
}

/** The operands of an expression that runs no other code, or null for any other expression. */
function operands(node: Node): readonly Node[] | null {
  switch (node.type) {
    case "Literal": return [];
    case "UnaryExpression": return node.operator === "delete" ? null : [node.argument];
    case "SpreadElement": return [node.argument];
    case "BinaryExpression":
    case "LogicalExpression": return [node.left, node.right];
    case "ConditionalExpression": return [node.test, node.consequent, node.alternate];
    case "TemplateLiteral": return node.expressions;
    case "ArrayExpression": return node.elements.filter((element) => element !== null);
    default: return null;
  }
}
