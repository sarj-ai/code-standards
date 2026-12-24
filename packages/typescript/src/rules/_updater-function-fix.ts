/** @fileoverview _updater-function-fix — wrap a setter argument in an updater when only the state it reads can change. */

import type { FixFn } from "@oxlint/plugins";

import type { ESTree, Identifier, Node, SourceCode, TsVariable } from "../types.js";
import { isErasedExpression, parentOf } from "../utils/ast.js";
import { enclosingFunction, stableValueBinding, typeOnlyReference } from "../utils/stable-value-binding.js";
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
 * The updater must give today's result, so the call is the whole inline handler of a `<button>`, and nothing else
 * uses the setter. Buttons cannot nest, so one event runs it once. Any other handler may run or write twice.
 */
export function updaterFunctionFix({ argument, state, setter }: StateWrite, source: Readonly<SourceCode>): FixFn | null {
  // A cast can name the setter's whole parameter type, which the updater would no longer match.
  if (isErasedExpression(argument)) return null;
  const handler = enclosingFunction(argument);
  if (handler === null || !isButtonHandler(handler) || !isWholeBody(argument, handler) || !isOnlyWrite(setter) ||
    !hasPlainInitialValue(state) || !isReadOutside(state, handler) ||
    findVariable(source.getScope(argument), PARAMETER) !== null) return null;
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

function isButtonHandler(handler: Node): boolean {
  const container = parentOf(handler);
  const attribute = container?.type === "JSXExpressionContainer" ? parentOf(container) : null;
  const element = attribute?.type === "JSXAttribute" ? parentOf(attribute) : null;
  return attribute?.type === "JSXAttribute" && attribute.name.type === "JSXIdentifier" && /^on[A-Z]/u.test(attribute.name.name) &&
    element?.type === "JSXOpeningElement" && element.name.type === "JSXIdentifier" && element.name.name === "button";
}

function isWholeBody(argument: Node, handler: ESTree.Function | ESTree.ArrowFunctionExpression): boolean {
  const { body } = handler;
  const [only, ...others] = body?.type === "BlockStatement" ? body.body : [body];
  const call = only?.type === "ExpressionStatement" ? only.expression : only;
  return others.length === 0 && call !== undefined && call !== null && call === parentOf(argument);
}

function isOnlyWrite(setter: TsVariable): boolean {
  return setter.references.filter((reference) => reference.init !== true).length === 1;
}

/** With no read outside the handler, the state would become unused. */
function isReadOutside(state: TsVariable, handler: Node): boolean {
  return state.references.some((reference) =>
    reference.isRead() && !typeOnlyReference(reference) && !isInside(reference.identifier, handler));
}

function isInside(node: Node, container: Node): boolean {
  return node.range[0] >= container.range[0] && node.range[1] <= container.range[1];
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
  return (initial?.type === "ObjectExpression" && !initial.properties.some((property) => property.type === "SpreadElement")) ||
    initial?.type === "TemplateLiteral" ||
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

/** A never-reassigned parameter; one whose contents are read must hold a primitive. */
function isSettled(node: Identifier, { source }: SettledReads, inContents: boolean): boolean {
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
