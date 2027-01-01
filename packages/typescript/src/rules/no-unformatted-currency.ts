/**
 * @fileoverview no-unformatted-currency — an amount of money on screen must not be a raw or stringified number beside a currency.
 *
 * Turning a number straight into text with `String(amount)`, `toString()` or template interpolation drops thousands
 * separators, drops trailing fraction digits, leaks binary floating-point tails and puts a minus sign after the currency.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { isCurrencyFrontendFile, MENTIONS_CURRENCY, showsMoney, type Surroundings, surroundings } from "../utils/currency-context.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGlobalName } from "../utils/intl.js";
import { enclosingFunction, stableConstInitializer, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticValue } from "../utils/static-string.js";

const NAME = "no-unformatted-currency";
const STRING_GLOBAL: ReadonlySet<string> = new Set(["String"]);
const NUMBER_GLOBALS: ReadonlySet<string> = new Set(["Number", "parseFloat", "parseInt"]);
const NUMBER_OBJECT: ReadonlySet<string> = new Set(["Number"]);
const NUMBER_PARSE_METHODS: ReadonlySet<string> = new Set(["parseFloat", "parseInt"]);
const MATH_GLOBAL: ReadonlySet<string> = new Set(["Math"]);
const MATH_METHODS: ReadonlySet<string> = new Set(["round", "floor", "ceil", "trunc", "abs", "max", "min", "pow"]);
const ROUNDING_METHODS: ReadonlySet<string> = new Set(["round", "floor", "ceil", "trunc"]);
const MAX_METHOD: ReadonlySet<string> = new Set(["max"]);
const NUMERIC_OPERATORS: ReadonlySet<string> = new Set(["-", "*", "/", "%", "**"]);
const FORMATTED_METHODS: ReadonlySet<string> = new Set(["toFixed", "toLocaleString", "format"]);
const REPLACE_METHODS: ReadonlySet<string> = new Set(["replace", "replaceAll"]);
// PHC hashes and spreadsheet cell or range references reuse a dollar sign as a delimiter.
const SHEET_REF_BEFORE = /\$[A-Z\d]+(?::[A-Z]*)?\$$/u;
const HASH_BEFORE = /\$$/u;
const HASH_AFTER = /^\$/u;
// Uppercase SQL positional placeholders reuse a dollar sign before the parameter index.
const SQL_SELECT_BEFORE = /\bSELECT\b/u;
const SQL_FROM_BEFORE = /\bFROM\s+[\w."]+/u;
const SQL_DML_BEFORE = /\b(?:INSERT\s+INTO|UPDATE\s+[\w."]+\s+SET|DELETE\s+FROM)\s+[\w."]+/u;
const SQL_OPERAND_BEFORE = /(?:[=<>!(,]|\b(?:LIMIT|OFFSET|VALUES|IN|LIKE|ILIKE)\b)\s*\$$/u;
const SQL_WHERE_BEFORE = /\bWHERE\b\s+[\w."]+\s*(?:=|!=|<>|[<>]=?|LIKE|ILIKE|IN\s*\()\s*\$$/u;
const SMALL_GROUPING_LIMIT = 1000;
const MAX_DEPTH = 6;

type PrimitiveKind = "number" | "string";
type TypeAnnotationNode = ESTree.TSTypeAnnotation["typeAnnotation"];
type TypeMember = ESTree.TSInterfaceBody["body"][number];
interface LocalTypeIndex {
  readonly members: Map<string, Map<string, TypeAnnotationNode>>;
  readonly aliases: Map<string, TypeAnnotationNode>;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Format money with `Intl.NumberFormat`, not a raw number or `String()` beside a currency.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noUnformattedCurrency: "An unformatted number beside a currency drops thousands separators, drops trailing decimals and places a minus sign after the currency. Use the app's shared money formatter, or `Intl.NumberFormat`.",
    },
  },
  createOnce(context) {
    let source: SourceCode;
    let types: LocalTypeIndex | null = null;
    const reported = new Set<Node>();

    function typeIndex(): LocalTypeIndex {
      types ??= collectLocalTypes(source.ast);
      return types;
    }

    function reportIfUnformatted(expression: Node): void {
      const value = unwrapChain(expression);
      if (value.type === "ConditionalExpression") {
        reportIfUnformatted(value.consequent);
        reportIfUnformatted(value.alternate);
        return;
      }
      if (value.type === "LogicalExpression") {
        if (value.operator === "??" || value.operator === "||") reportIfUnformatted(value.left);
        reportIfUnformatted(value.right);
        return;
      }
      if (reported.has(value) || isFormattedCall(value)) return;
      if (isUnformattedStringCall(source, value, typeIndex) || isUnformattedToString(source, value, typeIndex) ||
        isUnformattedNumber(source, expression, value, typeIndex)) {
        reported.add(value);
        context.report({ node: value, messageId: "noUnformattedCurrency" });
      }
    }

    return {
      before() {
        source = context.sourceCode;
        types = null;
        reported.clear();
        return MENTIONS_CURRENCY.test(source.text) && isCurrencyFrontendFile(context);
      },
      TemplateLiteral(node) {
        if (isRegexReplacementTemplate(node)) return;
        for (let index = 0; index < node.expressions.length; index++) {
          const expression = node.expressions[index];
          const before = node.quasis[index]?.value.cooked ?? "";
          const after = node.quasis[index + 1]?.value.cooked ?? "";
          if (expression !== undefined && showsUnformattedMoney({ before, after })) reportIfUnformatted(expression);
        }
      },
      BinaryExpression(node) {
        if (node.operator !== "+" || isNumeric(source, node, typeIndex, 0)) return;
        for (const side of [node.left, node.right]) {
          if (side.type === "BinaryExpression" && side.operator === "+" && !isNumeric(source, side, typeIndex, 0)) continue;
          const text = surroundings(side);
          if (text !== null && showsUnformattedMoney(text)) reportIfUnformatted(side);
        }
      },
      JSXExpressionContainer(node) {
        const element = parentOf(node);
        if ((element?.type !== "JSXElement" && element?.type !== "JSXFragment") ||
          node.expression.type === "JSXEmptyExpression") return;
        const text = surroundings(node.expression);
        if (text !== null && showsUnformattedMoney(text)) reportIfUnformatted(node.expression);
      },
    };
  },
});

function showsUnformattedMoney(text: Surroundings): boolean {
  return showsMoney(text) && !isNonMoneyDollar(text);
}

function isNonMoneyDollar({ before, after }: Surroundings): boolean {
  if (!HASH_BEFORE.test(before)) return false;
  return HASH_AFTER.test(after) || SHEET_REF_BEFORE.test(before) || isSqlPlaceholder(before);
}

function isSqlPlaceholder(before: string): boolean {
  if (SQL_WHERE_BEFORE.test(before)) return true;
  const hasStatement = (SQL_SELECT_BEFORE.test(before) && SQL_FROM_BEFORE.test(before)) || SQL_DML_BEFORE.test(before);
  return hasStatement && SQL_OPERAND_BEFORE.test(before);
}

function isRegexReplacementTemplate(node: ESTree.TemplateLiteral): boolean {
  const outer = outerExpression(node);
  const parent = parentOf(outer);
  if (parent?.type !== "CallExpression" || parent.arguments[1] !== outer) return false;
  const callee = unwrapExpression(parent.callee);
  const method = callee.type === "MemberExpression" ? getPropertyName(callee) : null;
  if (method === null || !REPLACE_METHODS.has(method)) return false;
  return node.quasis.some((quasi) => /\$$/u.test(quasi.value.cooked ?? ""));
}

function isFormattedCall(node: Node): boolean {
  if (node.type !== "CallExpression") return false;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression") return false;
  const name = getPropertyName(callee);
  return name !== null && FORMATTED_METHODS.has(name);
}

function isUnformattedStringCall(source: SourceCode, node: Node, typeIndex: () => LocalTypeIndex): boolean {
  if (node.type !== "CallExpression" || node.arguments.length !== 1 ||
    !isGlobalName(source, unwrapExpression(node.callee), STRING_GLOBAL)) return false;
  const [argument] = node.arguments;
  if (argument === undefined || argument.type === "SpreadElement") return false;
  const inner = unwrapChain(argument);
  if (isFormattedCall(inner) || isKnownString(source, argument, typeIndex, 0)) return false;
  return !isSmallInteger(source, inner);
}

function isUnformattedToString(source: SourceCode, node: Node, typeIndex: () => LocalTypeIndex): boolean {
  if (node.type !== "CallExpression" || node.arguments.length > 1) return false;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "toString") return false;
  const [radix] = node.arguments;
  if (radix !== undefined && numericValue(radix) !== 10) return false;
  const receiver = unwrapChain(callee.object);
  return isNumeric(source, callee.object, typeIndex, 0) && !isSmallInteger(source, receiver);
}

function isUnformattedNumber(
  source: SourceCode,
  raw: Node,
  unwrapped: Node,
  typeIndex: () => LocalTypeIndex,
): boolean {
  return isNumeric(source, raw, typeIndex, 0) && !isSmallInteger(source, unwrapped);
}

function isSmallInteger(source: SourceCode, node: Node): boolean {
  return isSmallIntegerConstant(source, node) || isBoundedSmallInteger(source, node);
}

function isSmallIntegerConstant(source: SourceCode, node: Node): boolean {
  const numeric = numericValue(node);
  if (numeric !== null) return Number.isInteger(numeric) && numeric >= 0 && numeric < SMALL_GROUPING_LIMIT;
  if (node.type !== "Identifier") return false;
  const initial = stableConstInitializer(source, node);
  if (initial === null) return false;
  const value = numericValue(initial.value);
  return value !== null && Number.isInteger(value) && value >= 0 && value < SMALL_GROUPING_LIMIT;
}

function isBoundedSmallInteger(source: SourceCode, node: Node): boolean {
  const info = roundedSource(source, node);
  const fn = info === null ? null : enclosingFunction(node);
  const body = fn?.body?.type === "BlockStatement" ? fn.body : null;
  if (info === null || body === null) return false;
  const bounds = collectBounds(body.body, node.range[0], info.names);
  return bounds.hasUpper && (info.nonNegative || bounds.hasLower);
}

function collectBounds(
  statements: readonly ESTree.Statement[],
  position: number,
  names: ReadonlySet<string>,
): { readonly hasUpper: boolean; readonly hasLower: boolean } {
  let hasUpper = false;
  let hasLower = false;
  for (const statement of statements) {
    if (statement.range[0] >= position) break;
    if (statement.type !== "IfStatement") continue;
    const nested = boundsFromContainingIf(statement, position, names);
    if (nested !== null) {
      hasUpper ||= nested.hasUpper;
      hasLower ||= nested.hasLower;
      continue;
    }
    if (!alwaysExits(statement.consequent)) continue;
    if (guardsUpperBound(statement.test, names)) hasUpper = true;
    if (guardsNonNegative(statement.test, names)) hasLower = true;
  }
  return { hasUpper, hasLower };
}

function boundsFromContainingIf(
  statement: ESTree.IfStatement,
  position: number,
  names: ReadonlySet<string>,
): { readonly hasUpper: boolean; readonly hasLower: boolean } | null {
  if (statement.range[1] < position) return null;
  if (containsPosition(statement.consequent, position)) {
    return statement.consequent.type === "BlockStatement"
      ? collectBounds(statement.consequent.body, position, names)
      : { hasUpper: false, hasLower: false };
  }
  if (statement.alternate !== null && containsPosition(statement.alternate, position)) {
    const nested = statement.alternate.type === "BlockStatement"
      ? collectBounds(statement.alternate.body, position, names)
      : { hasUpper: false, hasLower: false };
    return {
      hasUpper: nested.hasUpper || guardsUpperBound(statement.test, names),
      hasLower: nested.hasLower || guardsNonNegative(statement.test, names),
    };
  }
  return { hasUpper: false, hasLower: false };
}

function containsPosition(node: Node, position: number): boolean {
  return node.range[0] <= position && position <= node.range[1];
}

function roundedSource(
  source: SourceCode,
  node: Node,
): { readonly names: ReadonlySet<string>; readonly nonNegative: boolean } | null {
  const names = new Set<string>();
  let current = unwrapChain(node);
  if (current.type === "Identifier") {
    const initial = stableConstInitializer(source, current);
    if (initial === null) return null;
    names.add(current.name);
    current = unwrapChain(initial.value);
  }
  const clamped = unwrapNonNegativeMax(source, current);
  const rounded = mathCall(source, clamped.value, ROUNDING_METHODS);
  if (rounded === null || rounded.arguments.length !== 1) return null;
  const [inner] = rounded.arguments;
  if (inner === undefined || inner.type === "SpreadElement") return null;
  const arg = unwrapChain(inner);
  if (arg.type === "Identifier" && isStableIdentifier(source, arg)) names.add(arg.name);
  return names.size > 0 ? { names, nonNegative: clamped.nonNegative } : null;
}

function unwrapNonNegativeMax(
  source: SourceCode,
  node: Node,
): { readonly value: Node; readonly nonNegative: boolean } {
  const call = mathCall(source, node, MAX_METHOD);
  if (call === null || call.arguments.length !== 2) return { value: node, nonNegative: false };
  const [first, second] = call.arguments;
  if (first !== undefined && numericValue(first) === 0 && second !== undefined && second.type !== "SpreadElement") {
    return { value: unwrapChain(second), nonNegative: true };
  }
  if (second !== undefined && numericValue(second) === 0 && first !== undefined && first.type !== "SpreadElement") {
    return { value: unwrapChain(first), nonNegative: true };
  }
  return { value: node, nonNegative: false };
}

function isStableIdentifier(source: SourceCode, identifier: Identifier): boolean {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  return variable !== null && stableValueBinding(variable);
}

function mathCall(source: SourceCode, node: Node, methods: ReadonlySet<string>): ESTree.CallExpression | null {
  if (node.type !== "CallExpression") return null;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression") return null;
  const method = getPropertyName(callee);
  return method !== null && methods.has(method) && isGlobalName(source, unwrapExpression(callee.object), MATH_GLOBAL)
    ? node
    : null;
}

function alwaysExits(statement: ESTree.Statement): boolean {
  if (statement.type === "ReturnStatement" || statement.type === "ThrowStatement") return true;
  if (statement.type !== "BlockStatement") return false;
  const last = statement.body.at(-1);
  return last !== undefined && alwaysExits(last);
}

function guardsUpperBound(test: Node, names: ReadonlySet<string>): boolean {
  const value = unwrapExpression(test);
  if (value.type === "LogicalExpression" && value.operator === "||") {
    return guardsUpperBound(value.left, names) || guardsUpperBound(value.right, names);
  }
  if (value.type !== "BinaryExpression") return false;
  const left = unwrapExpression(value.left);
  const right = unwrapExpression(value.right);
  const rightNum = numericValue(right);
  if (left.type === "Identifier" && names.has(left.name) && rightNum !== null) {
    return (value.operator === ">=" && rightNum <= SMALL_GROUPING_LIMIT) ||
      (value.operator === ">" && rightNum < SMALL_GROUPING_LIMIT);
  }
  const leftNum = numericValue(left);
  return right.type === "Identifier" && names.has(right.name) && leftNum !== null &&
    ((value.operator === "<=" && leftNum <= SMALL_GROUPING_LIMIT) ||
      (value.operator === "<" && leftNum < SMALL_GROUPING_LIMIT));
}

function guardsNonNegative(test: Node, names: ReadonlySet<string>): boolean {
  const value = unwrapExpression(test);
  if (value.type === "LogicalExpression" && value.operator === "||") {
    return guardsNonNegative(value.left, names) || guardsNonNegative(value.right, names);
  }
  if (value.type !== "BinaryExpression") return false;
  const left = unwrapExpression(value.left);
  const right = unwrapExpression(value.right);
  const rightNum = numericValue(right);
  if (left.type === "Identifier" && names.has(left.name) && rightNum !== null) {
    return (value.operator === "<=" || value.operator === "<") && rightNum >= 0;
  }
  const leftNum = numericValue(left);
  return right.type === "Identifier" && names.has(right.name) && leftNum !== null &&
    (value.operator === ">=" || value.operator === ">") && leftNum >= 0;
}

function numericValue(node: Node): number | null {
  const result = staticValue(node);
  return typeof result?.value === "number" ? result.value : null;
}

function assertedPrimitive(node: Node, kind: PrimitiveKind, typeIndex: () => LocalTypeIndex): boolean {
  if (node.type === "TSAsExpression" || node.type === "TSTypeAssertion" || node.type === "TSSatisfiesExpression") {
    return isOnlyPrimitive(node.typeAnnotation, kind, typeIndex);
  }
  return false;
}

function isKnownString(source: SourceCode, node: Node, typeIndex: () => LocalTypeIndex, depth: number): boolean {
  if (depth > MAX_DEPTH) return false;
  if (assertedPrimitive(node, "string", typeIndex)) return true;
  const value = unwrapChain(node);
  if (value.type === "TemplateLiteral" || (value.type === "Literal" && typeof value.value === "string") ||
    isFormattedCall(value)) return true;
  if (value.type === "ConditionalExpression") {
    return isKnownString(source, value.consequent, typeIndex, depth + 1) &&
      isKnownString(source, value.alternate, typeIndex, depth + 1);
  }
  if (value.type === "LogicalExpression" && (value.operator === "??" || value.operator === "||")) {
    return isKnownString(source, value.left, typeIndex, depth + 1) &&
      isKnownString(source, value.right, typeIndex, depth + 1);
  }
  if (value.type === "BinaryExpression" && value.operator === "+") {
    return isKnownString(source, value.left, typeIndex, depth + 1) ||
      isKnownString(source, value.right, typeIndex, depth + 1);
  }
  if (value.type === "Identifier") return bindingMatchesType(source, value, "string", typeIndex, depth);
  if (value.type === "MemberExpression") return memberMatchesType(source, value, "string", typeIndex, depth);
  return false;
}

function isNumeric(source: SourceCode, node: Node, typeIndex: () => LocalTypeIndex, depth: number): boolean {
  if (depth > MAX_DEPTH) return false;
  if (assertedPrimitive(node, "number", typeIndex)) return true;
  const value = unwrapChain(node);
  if (value.type === "Literal") return typeof value.value === "number";
  if (value.type === "UnaryExpression") return value.operator === "-" || value.operator === "+";
  if (value.type === "ConditionalExpression") {
    return isNumeric(source, value.consequent, typeIndex, depth + 1) &&
      isNumeric(source, value.alternate, typeIndex, depth + 1);
  }
  if (value.type === "LogicalExpression" && (value.operator === "??" || value.operator === "||")) {
    return isNumeric(source, value.left, typeIndex, depth + 1) &&
      isNumeric(source, value.right, typeIndex, depth + 1);
  }
  if (value.type === "BinaryExpression") {
    if (NUMERIC_OPERATORS.has(value.operator)) return true;
    return value.operator === "+" &&
      isNumeric(source, value.left, typeIndex, depth + 1) &&
      isNumeric(source, value.right, typeIndex, depth + 1);
  }
  if (value.type === "CallExpression") return isNumericCall(source, value);
  if (value.type === "Identifier") return bindingMatchesType(source, value, "number", typeIndex, depth);
  if (value.type === "MemberExpression") return memberMatchesType(source, value, "number", typeIndex, depth);
  return false;
}

function isNumericCall(source: SourceCode, call: ESTree.CallExpression): boolean {
  const callee = unwrapExpression(call.callee);
  if (isGlobalName(source, callee, NUMBER_GLOBALS) || mathCall(source, call, MATH_METHODS) !== null) return true;
  if (callee.type !== "MemberExpression") return false;
  const method = getPropertyName(callee);
  return method !== null && NUMBER_PARSE_METHODS.has(method) &&
    isGlobalName(source, unwrapExpression(callee.object), NUMBER_OBJECT);
}

function bindingMatchesType(
  source: SourceCode,
  identifier: Identifier,
  kind: PrimitiveKind,
  typeIndex: () => LocalTypeIndex,
  depth: number,
): boolean {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable === null || variable.defs.length !== 1) return false;
  const [definition] = variable.defs;
  const annotation = bindingTypeAnnotation(source, definition?.name, definition?.node, typeIndex, depth);
  if (annotation !== null) return isOnlyPrimitive(annotation, kind, typeIndex);
  const declarator = definition?.type === "Variable" && definition.node.type === "VariableDeclarator" &&
    definition.node.id.type === "Identifier" ? definition.node : null;
  if (declarator?.init == null) return false;
  return kind === "number"
    ? isNumeric(source, declarator.init, typeIndex, depth + 1)
    : isKnownString(source, declarator.init, typeIndex, depth + 1);
}

function memberMatchesType(
  source: SourceCode,
  member: ESTree.MemberExpression,
  kind: PrimitiveKind,
  typeIndex: () => LocalTypeIndex,
  depth: number,
): boolean {
  const property = getPropertyName(member);
  if (property === null) return false;
  const objectType = expressionTypeNode(source, member.object, typeIndex, depth + 1);
  const fieldType = objectType === null ? null : propertyTypeOf(objectType, property, typeIndex);
  return fieldType !== null && isOnlyPrimitive(fieldType, kind, typeIndex);
}

function expressionTypeNode(
  source: SourceCode,
  node: Node,
  typeIndex: () => LocalTypeIndex,
  depth: number,
): TypeAnnotationNode | null {
  if (depth > MAX_DEPTH) return null;
  const value = unwrapChain(node);
  if (value.type === "Identifier") {
    const variable = findVariable(source.getScope(value), value.name);
    if (variable === null || variable.defs.length !== 1) return null;
    const [definition] = variable.defs;
    return bindingTypeAnnotation(source, definition?.name, definition?.node, typeIndex, depth + 1);
  }
  if (value.type === "MemberExpression") {
    const property = getPropertyName(value);
    const parentType = property === null ? null : expressionTypeNode(source, value.object, typeIndex, depth + 1);
    return parentType === null || property === null ? null : propertyTypeOf(parentType, property, typeIndex);
  }
  return null;
}

function bindingTypeAnnotation(
  source: SourceCode,
  nameNode: Node | undefined,
  defNode: Node | undefined,
  typeIndex: () => LocalTypeIndex,
  depth: number,
): TypeAnnotationNode | null {
  if (nameNode !== undefined && "typeAnnotation" in nameNode && nameNode.typeAnnotation?.type === "TSTypeAnnotation") {
    return nameNode.typeAnnotation.typeAnnotation;
  }
  if (nameNode?.type === "Identifier") {
    const destructured = destructuredPropertyType(source, nameNode, defNode, typeIndex, depth);
    if (destructured !== null) return destructured;
  }
  if (defNode?.type === "VariableDeclarator" && defNode.id.type === "Identifier" &&
    defNode.id.typeAnnotation?.type === "TSTypeAnnotation") {
    return defNode.id.typeAnnotation.typeAnnotation;
  }
  return null;
}

function destructuredPropertyType(
  source: SourceCode,
  nameNode: Identifier,
  defNode: Node | undefined,
  typeIndex: () => LocalTypeIndex,
  depth: number,
): TypeAnnotationNode | null {
  const holder = parentOf(nameNode);
  const prop = holder?.type === "AssignmentPattern" && holder.left === nameNode ? parentOf(holder) : holder;
  const pattern = prop?.type === "Property" && prop.value === (holder?.type === "AssignmentPattern" ? holder : nameNode)
    ? parentOf(prop)
    : null;
  if (prop === null || pattern?.type !== "ObjectPattern") return null;
  const key = getPropertyName(prop);
  if (key === null) return null;
  if ("typeAnnotation" in pattern && pattern.typeAnnotation?.type === "TSTypeAnnotation") {
    return propertyTypeOf(pattern.typeAnnotation.typeAnnotation, key, typeIndex);
  }
  if (defNode?.type === "VariableDeclarator" && defNode.id === pattern && defNode.init !== null) {
    const initType = expressionTypeNode(source, defNode.init, typeIndex, depth + 1);
    return initType === null ? null : propertyTypeOf(initType, key, typeIndex);
  }
  return null;
}

function propertyTypeOf(
  typeNode: TypeAnnotationNode,
  property: string,
  typeIndex: () => LocalTypeIndex,
  seen: ReadonlySet<string> = new Set(),
): TypeAnnotationNode | null {
  if (typeNode.type === "TSParenthesizedType") return propertyTypeOf(typeNode.typeAnnotation, property, typeIndex, seen);
  if (typeNode.type === "TSTypeLiteral") return memberFromSignatures(typeNode.members, property);
  if (typeNode.type === "TSIntersectionType") {
    for (const branch of typeNode.types) {
      const hit = propertyTypeOf(branch, property, typeIndex, seen);
      if (hit !== null) return hit;
    }
    return null;
  }
  if (typeNode.type === "TSTypeReference" && typeNode.typeName.type === "Identifier") {
    return referencePropertyType(typeNode, property, typeIndex, seen);
  }
  if (typeNode.type === "TSUnionType") {
    const found = typeNode.types
      .filter((branch) => branch.type !== "TSNullKeyword" && branch.type !== "TSUndefinedKeyword")
      .map((branch) => propertyTypeOf(branch, property, typeIndex, seen));
    return found.length === 1 ? (found[0] ?? null) : null;
  }
  return null;
}

function referencePropertyType(
  typeNode: ESTree.TSTypeReference,
  property: string,
  typeIndex: () => LocalTypeIndex,
  seen: ReadonlySet<string>,
): TypeAnnotationNode | null {
  if (typeNode.typeName.type !== "Identifier") return null;
  const name = typeNode.typeName.name;
  if ((name === "Readonly" || name === "Partial" || name === "Required") &&
    typeNode.typeArguments?.params[0] !== undefined) {
    return propertyTypeOf(typeNode.typeArguments.params[0], property, typeIndex, seen);
  }
  if (seen.has(name)) return null;
  const nextSeen = new Set(seen);
  nextSeen.add(name);
  const index = typeIndex();
  const direct = index.members.get(name)?.get(property);
  if (direct !== undefined) return direct;
  const alias = index.aliases.get(name);
  return alias === undefined ? null : propertyTypeOf(alias, property, typeIndex, nextSeen);
}

function isOnlyPrimitive(
  typeNode: TypeAnnotationNode,
  kind: PrimitiveKind,
  typeIndex: () => LocalTypeIndex,
  seen: ReadonlySet<string> = new Set(),
): boolean {
  if (typeNode.type === "TSParenthesizedType") return isOnlyPrimitive(typeNode.typeAnnotation, kind, typeIndex, seen);
  const keyword = kind === "number" ? "TSNumberKeyword" : "TSStringKeyword";
  if (typeNode.type === keyword) return true;
  if (typeNode.type === "TSLiteralType") {
    return typeNode.literal.type === "Literal" && typeof typeNode.literal.value === kind;
  }
  if (typeNode.type === "TSTypeReference") return isPrimitiveAlias(typeNode, kind, typeIndex, seen);
  if (typeNode.type !== "TSUnionType") return false;
  const nonNull = typeNode.types.filter((branch) => branch.type !== "TSNullKeyword" && branch.type !== "TSUndefinedKeyword");
  return nonNull.length > 0 && nonNull.every((branch) => isOnlyPrimitive(branch, kind, typeIndex, seen));
}

function isPrimitiveAlias(
  typeNode: ESTree.TSTypeReference,
  kind: PrimitiveKind,
  typeIndex: () => LocalTypeIndex,
  seen: ReadonlySet<string>,
): boolean {
  if (typeNode.typeName.type !== "Identifier") return false;
  const name = typeNode.typeName.name;
  const alias = seen.has(name) ? undefined : typeIndex().aliases.get(name);
  if (alias === undefined) return false;
  const nextSeen = new Set(seen);
  nextSeen.add(name);
  return isOnlyPrimitive(alias, kind, typeIndex, nextSeen);
}

function collectLocalTypes(program: ESTree.Program): LocalTypeIndex {
  const members = new Map<string, Map<string, TypeAnnotationNode>>();
  const aliases = new Map<string, TypeAnnotationNode>();
  const interfaceExtends: { readonly name: string; readonly bases: readonly string[] }[] = [];
  for (const statement of program.body) {
    const declaration = statement.type === "ExportNamedDeclaration" ? statement.declaration : statement;
    if (declaration?.type === "TSInterfaceDeclaration") {
      members.set(declaration.id.name, signaturesToMap(declaration.body.body));
      const bases = interfaceBases(declaration);
      if (bases.length > 0) interfaceExtends.push({ name: declaration.id.name, bases });
    } else if (declaration?.type === "TSTypeAliasDeclaration") {
      aliases.set(declaration.id.name, declaration.typeAnnotation);
      if (declaration.typeAnnotation.type === "TSTypeLiteral") {
        members.set(declaration.id.name, signaturesToMap(declaration.typeAnnotation.members));
      }
    }
  }
  applyInheritedMembers(members, interfaceExtends);
  return { members, aliases };
}

function interfaceBases(declaration: ESTree.TSInterfaceDeclaration): string[] {
  const bases: string[] = [];
  for (const heritage of declaration.extends ?? []) {
    if (heritage.expression.type === "Identifier") bases.push(heritage.expression.name);
  }
  return bases;
}

function applyInheritedMembers(
  members: Map<string, Map<string, TypeAnnotationNode>>,
  interfaceExtends: readonly { readonly name: string; readonly bases: readonly string[] }[],
): void {
  for (const { name, bases } of interfaceExtends) {
    const target = members.get(name);
    if (target === undefined) continue;
    for (const base of bases) {
      const baseMembers = members.get(base);
      if (baseMembers !== undefined) copyMissingMembers(target, baseMembers);
    }
  }
}

function copyMissingMembers(
  target: Map<string, TypeAnnotationNode>,
  source: ReadonlyMap<string, TypeAnnotationNode>,
): void {
  for (const [key, fieldType] of source) {
    if (!target.has(key)) target.set(key, fieldType);
  }
}

function signaturesToMap(members: readonly TypeMember[]): Map<string, TypeAnnotationNode> {
  const map = new Map<string, TypeAnnotationNode>();
  for (const member of members) {
    if (member.type !== "TSPropertySignature" || member.typeAnnotation == null) continue;
    const key = signatureKey(member);
    if (key !== null) map.set(key, member.typeAnnotation.typeAnnotation);
  }
  return map;
}

function memberFromSignatures(members: readonly TypeMember[], property: string): TypeAnnotationNode | null {
  for (const member of members) {
    if (member.type !== "TSPropertySignature" || member.typeAnnotation == null) continue;
    if (signatureKey(member) === property) return member.typeAnnotation.typeAnnotation;
  }
  return null;
}

function signatureKey(member: ESTree.TSPropertySignature): string | null {
  if (member.computed) return null;
  if (member.key.type === "Identifier") return member.key.name;
  return member.key.type === "Literal" && typeof member.key.value === "string" ? member.key.value : null;
}
