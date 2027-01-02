/**
 * @fileoverview no-static-inline-style — disallow static inline JSX style objects whose values can be expressed with CSS classes or tokens.
 */

import {
  defineRule,
  type ESTree,
  type Identifier,
  type Node,
  type ObjectPropertyNode,
  type SourceCode,
  type TsVariable,
} from "../types.js";
import { isConstAssertion, outerExpression, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { localValue, stableValueBinding, typeOnlyReference, writtenMember } from "../utils/stable-value-binding.js";
import { findVariable, isUnshadowedGlobal } from "../utils/static-string.js";
import { staticPropertyKey } from "../utils/tailwind.js";

const NAME = "no-static-inline-style";

const STYLE_TYPE_RE = /^(?:const|(?:React\.)?CSSProperties)$/u;
const STYLE_VALUE_PATH_RE = /^(?:ConditionalExpression|LogicalExpression|TS(?:As|Satisfies|NonNull)Expression|JSXExpressionContainer)$/u;
const ARITHMETIC_OPS: ReadonlySet<string> = new Set(["+", "-", "*", "/", "%", "**"]);
const OBJECT_KEY_READERS: ReadonlySet<string> = new Set([
  "keys",
  "getOwnPropertyNames",
  "hasOwn",
]);
const OBJECT_VALUE_READERS: ReadonlySet<string> = new Set([
  "values",
  "entries",
]);

interface ObjectBinding {
  readonly variable: TsVariable;
  readonly object: ESTree.ObjectExpression;
}

function isStaticStyleExpression(node: Node, sourceCode: SourceCode): boolean {
  const expr = unwrapTypeAssertion(node);
  if (expr.type === "ObjectExpression") return isStaticStyleObject(expr, sourceCode);
  if (expr.type === "Identifier") {
    const style = styleConstant(expr, sourceCode);
    return style !== null && isStaticStyleObject(style, sourceCode);
  }
  if (expr.type === "LogicalExpression" && expr.operator === "&&") {
    return isStaticStyleExpression(expr.right, sourceCode);
  }
  if (expr.type === "ConditionalExpression") {
    const leftStatic = isStaticStyleExpression(expr.consequent, sourceCode);
    const rightStatic = isStaticStyleExpression(expr.alternate, sourceCode);
    return (
      (leftStatic && (rightStatic || isNullishOrFalsyStyle(expr.alternate))) ||
      (rightStatic && isNullishOrFalsyStyle(expr.consequent))
    );
  }
  return false;
}

/** The object of a private constant that is only used as a `style`. */
function styleConstant(identifier: Identifier, sourceCode: SourceCode): ESTree.ObjectExpression | null {
  let value = localValue(sourceCode, identifier);
  const declaration = value === null ? null : parentOf(value);
  if (value === null || declaration?.type !== "VariableDeclarator" || declaration.parent.parent?.type === "ExportNamedDeclaration") return null;
  const types = [declaration.id.typeAnnotation?.typeAnnotation];
  for (; value.type === "TSAsExpression" || value.type === "TSSatisfiesExpression"; value = value.expression) types.push(value.typeAnnotation);
  if (value.type !== "ObjectExpression" || types.some((type) => type != null && !STYLE_TYPE_RE.test(sourceCode.getText(type)))) return null;
  const references = findVariable(sourceCode.getScope(identifier), identifier.name)?.references ?? [];
  return references.every((reference) => reference.isWrite() || typeOnlyReference(reference) || isStyleValue(reference.identifier)) ? value : null;
}

function isStyleValue(identifier: Node): boolean {
  let node = parentOf(identifier);
  while (node !== null && STYLE_VALUE_PATH_RE.test(node.type)) node = parentOf(node);
  return node?.type === "JSXAttribute" && node.name.name === "style";
}

function isStaticStyleObject(node: ESTree.ObjectExpression, sourceCode: SourceCode): boolean {
  if (node.properties.length === 0) return false;
  let checkedProperties = 0;
  for (const entry of node.properties) {
    if (entry.type !== "Property") return false;
    const key = staticPropertyKey(entry.key, entry.computed);
    if (key === null) return false;
    if (key.startsWith("--")) continue;
    checkedProperties += 1;
    if (!isStaticStyleValue(entry.value, sourceCode, new Set())) return false;
  }
  return checkedProperties > 0;
}

function isStaticStyleValue(node: Node, sourceCode: SourceCode, seen: ReadonlySet<Node>): boolean {
  const expr = unwrapTypeAssertion(node);
  if (expr.type === "Literal") return typeof expr.value === "string" || typeof expr.value === "number";
  if (expr.type === "Identifier") return isStaticStyleIdentifier(expr, sourceCode, seen);
  if (expr.type === "MemberExpression") {
    const member = resolveStaticMember(expr, sourceCode, seen);
    return member !== null && isStaticStyleValue(member.value, sourceCode, member.seen);
  }
  if (expr.type === "TemplateLiteral") {
    return expr.expressions.every((item) => isStaticStyleValue(item, sourceCode, seen));
  }
  if (expr.type === "UnaryExpression") {
    return (expr.operator === "-" || expr.operator === "+") && isStaticNumericValue(expr.argument, sourceCode, seen);
  }
  if (expr.type === "BinaryExpression") return isStaticBinaryStyleValue(expr, sourceCode, seen);
  if (expr.type === "LogicalExpression" && expr.operator === "&&") {
    return isStaticStyleValue(expr.right, sourceCode, seen);
  }
  if (expr.type === "ConditionalExpression") return isStaticConditionalStyleValue(expr, sourceCode, seen);
  return false;
}

function isStaticStyleIdentifier(node: Identifier, sourceCode: SourceCode, seen: ReadonlySet<Node>): boolean {
  const init = localValue(sourceCode, node);
  if (init === null || seen.has(init)) return false;
  const next = new Set(seen);
  next.add(init);
  return isStaticStyleValue(init, sourceCode, next);
}

function isStaticBinaryStyleValue(
  expr: Extract<Node, { type: "BinaryExpression" }>,
  sourceCode: SourceCode,
  seen: ReadonlySet<Node>,
): boolean {
  if (!ARITHMETIC_OPS.has(expr.operator)) return false;
  if (expr.operator === "+") {
    return isStaticStyleValue(expr.left, sourceCode, seen) && isStaticStyleValue(expr.right, sourceCode, seen);
  }
  return isStaticNumericValue(expr.left, sourceCode, seen) && isStaticNumericValue(expr.right, sourceCode, seen);
}

function isStaticNumericValue(node: Node, sourceCode: SourceCode, seen: ReadonlySet<Node>): boolean {
  const expr = unwrapTypeAssertion(node);
  if (expr.type === "Literal") return typeof expr.value === "number";
  if (expr.type === "Identifier") {
    const init = localValue(sourceCode, expr);
    if (init === null || seen.has(init)) return false;
    const next = new Set(seen);
    next.add(init);
    return isStaticNumericValue(init, sourceCode, next);
  }
  if (expr.type === "MemberExpression") {
    const member = resolveStaticMember(expr, sourceCode, seen);
    return member !== null && isStaticNumericValue(member.value, sourceCode, member.seen);
  }
  if (expr.type === "UnaryExpression") {
    return (expr.operator === "-" || expr.operator === "+") && isStaticNumericValue(expr.argument, sourceCode, seen);
  }
  return expr.type === "BinaryExpression" && ARITHMETIC_OPS.has(expr.operator) &&
    isStaticNumericValue(expr.left, sourceCode, seen) && isStaticNumericValue(expr.right, sourceCode, seen);
}

function isStaticConditionalStyleValue(
  expr: ESTree.ConditionalExpression,
  sourceCode: SourceCode,
  seen: ReadonlySet<Node>,
): boolean {
  const leftStatic = isStaticStyleValue(expr.consequent, sourceCode, seen);
  const rightStatic = isStaticStyleValue(expr.alternate, sourceCode, seen);
  return (
    (leftStatic && (rightStatic || isNullishOrFalsyStyle(expr.alternate))) ||
    (rightStatic && isNullishOrFalsyStyle(expr.consequent))
  );
}

function isNullishOrFalsyStyle(node: Node): boolean {
  const expr = unwrapTypeAssertion(node);
  if (expr.type === "Identifier") return expr.name === "undefined";
  if (expr.type === "Literal") return expr.value === null || expr.value === false;
  return expr.type === "UnaryExpression" && expr.operator === "void";
}

// Resolve static property reads on provably read-only local objects without cycling.
function resolveStaticMember(
  node: ESTree.MemberExpression,
  sourceCode: SourceCode,
  seen: ReadonlySet<Node>,
): { readonly value: Node; readonly seen: ReadonlySet<Node> } | null {
  const key = staticMemberKey(node);
  if (key === null) return null;
  const owner = resolveStaticObject(node.object, sourceCode, seen);
  if (owner === null) return null;
  const value = staticObjectProperty(owner.object, key);
  if (value === null || owner.seen.has(value)) return null;
  const next = new Set(owner.seen);
  next.add(value);
  return { value, seen: next };
}

function staticMemberKey(node: ESTree.MemberExpression): string | null {
  if (!node.computed) return node.property.type === "Identifier" ? node.property.name : null;
  return node.property.type === "Literal" && typeof node.property.value === "string"
    ? node.property.value
    : null;
}

function resolveStaticObject(
  node: Node,
  sourceCode: SourceCode,
  seen: ReadonlySet<Node>,
): { readonly object: ESTree.ObjectExpression; readonly seen: ReadonlySet<Node> } | null {
  const expr = unwrapTypeAssertion(node);
  if (expr.type === "ObjectExpression") return { object: expr, seen };
  if (expr.type === "Identifier") {
    const init = localValue(sourceCode, expr);
    if (init === null || seen.has(init)) return null;
    const next = new Set(seen);
    next.add(init);
    const resolved = resolveStaticObject(init, sourceCode, next);
    if (resolved === null || !hasOnlyReadOnlyUses(sourceCode, expr, resolved.object)) return null;
    return resolved;
  }
  if (expr.type === "MemberExpression") {
    const member = resolveStaticMember(expr, sourceCode, seen);
    if (member === null) return null;
    return resolveStaticObject(member.value, sourceCode, member.seen);
  }
  return null;
}

function staticObjectProperty(object: ESTree.ObjectExpression, key: string): Node | null {
  let matched: ObjectPropertyNode | null = null;
  for (const entry of object.properties) {
    if (entry.type === "SpreadElement") {
      // A later spread can overwrite an earlier key or supply an unfound one.
      matched = null;
      continue;
    }
    const entryKey = staticPropertyKey(entry.key, entry.computed);
    if (entryKey === null) {
      // A later dynamic computed key can also overwrite an earlier key.
      matched = null;
      continue;
    }
    if (entryKey === key) matched = entry;
  }
  return matched !== null ? matched.value : null;
}

// Allow only provably read-only references across local aliases and enclosing containers.
function hasOnlyReadOnlyUses(
  sourceCode: SourceCode,
  identifier: Identifier,
  rootObject: ESTree.ObjectExpression,
): boolean {
  const rootVar = findVariable(sourceCode.getScope(identifier), identifier.name);
  if (rootVar === null) return false;
  const visited = new Set<TsVariable>([rootVar]);
  const worklist: ObjectBinding[] = [{ variable: rootVar, object: rootObject }];
  for (const binding of worklist) {
    if (!verifyReadOnlyBinding(binding, sourceCode, visited, worklist)) return false;
  }
  return true;
}

function verifyReadOnlyBinding(
  binding: ObjectBinding,
  sourceCode: SourceCode,
  visited: Set<TsVariable>,
  worklist: ObjectBinding[],
): boolean {
  const { variable, object } = binding;
  const definition = variable.defs.length === 1 ? variable.defs[0] : undefined;
  const declarator = definition?.type === "Variable" ? definition.node : null;
  if (
    declarator?.type !== "VariableDeclarator" ||
    declarator.id.type !== "Identifier" ||
    declarator.init === null ||
    !stableValueBinding(variable)
  ) {
    return false;
  }
  const allowExport = isConstAssertion(declarator.init) && isDeeplyPrimitiveObject(object, sourceCode);
  if (declarator.parent.parent?.type === "ExportNamedDeclaration" && !allowExport) {
    return false;
  }
  return variable.references.every((reference) => {
    if (reference.isWrite() || typeOnlyReference(reference)) return true;
    return isReadOnlyReference(reference.identifier, object, allowExport, sourceCode, visited, worklist);
  });
}

function isReadOnlyReference(
  identifier: Identifier,
  object: ESTree.ObjectExpression,
  allowExport: boolean,
  sourceCode: SourceCode,
  visited: Set<TsVariable>,
  worklist: ObjectBinding[],
): boolean {
  const use = outerExpression(identifier);
  const parent = parentOf(use);
  if (parent === null) return false;
  if (
    allowExport &&
    ((parent.type === "ExportSpecifier" && parent.local === identifier) ||
      (parent.type === "ExportDefaultDeclaration" && parent.declaration === use))
  ) {
    return true;
  }
  return isReadOnlyObjectUse(use, parent, object, sourceCode, visited, worklist);
}

function isReadOnlyObjectUse(
  current: Node,
  parent: Node,
  object: ESTree.ObjectExpression,
  sourceCode: SourceCode,
  visited: Set<TsVariable>,
  worklist: ObjectBinding[],
): boolean {
  if (parent.type === "MemberExpression" && parent.object === current) {
    return isReadOnlyMemberUse(parent, object, sourceCode, visited, worklist);
  }
  if (parent.type === "VariableDeclarator" && parent.init === current && parent.id.type === "Identifier") {
    return enqueueObjectBinding(parent.id, object, sourceCode, visited, worklist);
  }
  if (parent.type === "Property" && parent.value === current) {
    const container = enclosingObjectContainer(parent);
    return container !== null && enqueueObjectBinding(container.id, container.object, sourceCode, visited, worklist);
  }
  if (
    (parent.type === "BinaryExpression" && parent.operator === "in" && parent.right === current) ||
    (parent.type === "UnaryExpression" && parent.operator === "typeof" && parent.argument === current)
  ) {
    return true;
  }
  if (parent.type === "SpreadElement" && parent.argument === current && parentOf(parent)?.type === "ObjectExpression") {
    return allPropertiesArePrimitive(object, sourceCode);
  }
  return parent.type === "CallExpression" && isReadOnlyObjectCall(parent, current, object, sourceCode);
}

function isReadOnlyMemberUse(
  member: ESTree.MemberExpression,
  object: ESTree.ObjectExpression,
  sourceCode: SourceCode,
  visited: Set<TsVariable>,
  worklist: ObjectBinding[],
): boolean {
  if (writtenMember(member)) return false;
  const key = staticMemberKey(member);
  if (key === null) return allPropertiesArePrimitive(object, sourceCode);
  const propValue = staticObjectProperty(object, key);
  if (propValue === null) return allPropertiesArePrimitive(object, sourceCode);
  if (isGuaranteedPrimitive(propValue, sourceCode, new Set())) return true;
  const nestedObject = resolveImmediateObject(propValue, sourceCode, new Set());
  if (nestedObject === null) return false;
  const nextUse = outerExpression(member);
  const nextParent = parentOf(nextUse);
  return nextParent !== null && isReadOnlyObjectUse(nextUse, nextParent, nestedObject, sourceCode, visited, worklist);
}

function enclosingObjectContainer(
  property: Node,
): { readonly id: Identifier; readonly object: ESTree.ObjectExpression } | null {
  let node: Node | null = parentOf(property);
  while (node !== null && node.type === "ObjectExpression") {
    const outer = outerExpression(node);
    const parent = parentOf(outer);
    if (parent?.type === "Property" && parent.value === outer) {
      node = parentOf(parent);
      continue;
    }
    if (parent?.type === "VariableDeclarator" && parent.init === outer && parent.id.type === "Identifier") {
      return { id: parent.id, object: node };
    }
    return null;
  }
  return null;
}

function enqueueObjectBinding(
  identifier: Identifier,
  object: ESTree.ObjectExpression,
  sourceCode: SourceCode,
  visited: Set<TsVariable>,
  worklist: ObjectBinding[],
): boolean {
  const variable = findVariable(sourceCode.getScope(identifier), identifier.name);
  if (variable === null) return false;
  if (!visited.has(variable)) {
    visited.add(variable);
    worklist.push({ variable, object });
  }
  return true;
}

function isReadOnlyObjectCall(
  call: ESTree.CallExpression,
  target: Node,
  object: ESTree.ObjectExpression,
  sourceCode: SourceCode,
): boolean {
  const callee = unwrapTypeAssertion(call.callee);
  if (
    callee.type !== "MemberExpression" ||
    callee.computed ||
    callee.object.type !== "Identifier" ||
    callee.object.name !== "Object" ||
    callee.property.type !== "Identifier" ||
    !isUnshadowedGlobal(sourceCode, callee.object)
  ) {
    return false;
  }
  const method = callee.property.name;
  if (OBJECT_KEY_READERS.has(method)) return call.arguments[0] === target;
  if (OBJECT_VALUE_READERS.has(method)) {
    return call.arguments[0] === target && allPropertiesArePrimitive(object, sourceCode);
  }
  if (method === "assign") {
    return (
      call.arguments[0] !== target &&
      call.arguments.some((argument) => argument === target) &&
      allPropertiesArePrimitive(object, sourceCode)
    );
  }
  return false;
}

function isDeeplyPrimitiveObject(object: ESTree.ObjectExpression, sourceCode: SourceCode): boolean {
  return object.properties.every((entry) => {
    if (entry.type !== "Property" || staticPropertyKey(entry.key, entry.computed) === null) return false;
    const value = unwrapTypeAssertion(entry.value);
    return value.type === "ObjectExpression"
      ? isDeeplyPrimitiveObject(value, sourceCode)
      : isGuaranteedPrimitive(value, sourceCode, new Set());
  });
}

function allPropertiesArePrimitive(object: ESTree.ObjectExpression, sourceCode: SourceCode): boolean {
  return object.properties.every(
    (entry) =>
      entry.type === "Property" &&
      staticPropertyKey(entry.key, entry.computed) !== null &&
      isGuaranteedPrimitive(entry.value, sourceCode, new Set()),
  );
}

function isGuaranteedPrimitive(node: Node, sourceCode: SourceCode, seen: ReadonlySet<Node>): boolean {
  const expr = unwrapTypeAssertion(node);
  if (expr.type === "Literal") return !("regex" in expr);
  if (expr.type === "TemplateLiteral" || expr.type === "UnaryExpression" || expr.type === "BinaryExpression") {
    return true;
  }
  if (expr.type === "Identifier") {
    if (expr.name === "undefined") return true;
    const init = localValue(sourceCode, expr);
    if (init === null || seen.has(init)) return false;
    const next = new Set(seen);
    next.add(init);
    return isGuaranteedPrimitive(init, sourceCode, next);
  }
  if (expr.type === "ConditionalExpression") {
    return (
      isGuaranteedPrimitive(expr.consequent, sourceCode, seen) &&
      isGuaranteedPrimitive(expr.alternate, sourceCode, seen)
    );
  }
  if (expr.type === "LogicalExpression") {
    return (
      isGuaranteedPrimitive(expr.left, sourceCode, seen) &&
      isGuaranteedPrimitive(expr.right, sourceCode, seen)
    );
  }
  return false;
}

function resolveImmediateObject(
  node: Node,
  sourceCode: SourceCode,
  seen: ReadonlySet<Node>,
): ESTree.ObjectExpression | null {
  const expr = unwrapTypeAssertion(node);
  if (expr.type === "ObjectExpression") return expr;
  if (expr.type === "Identifier") {
    const init = localValue(sourceCode, expr);
    if (init === null || seen.has(init)) return null;
    const next = new Set(seen);
    next.add(init);
    return resolveImmediateObject(init, sourceCode, next);
  }
  return null;
}

function unwrapTypeAssertion(node: Node): Node {
  let expression: Node = node;
  while (expression.type === "TSAsExpression" || expression.type === "TSSatisfiesExpression") {
    expression = expression.expression;
  }
  return expression;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description:
        "Disallow static inline JSX style objects whose values can be expressed with CSS classes or tokens.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      staticInlineStyle:
        "Avoid static inline `style` object; use Tailwind utilities or CSS classes instead. Name an off-scale value such as `calc(85dvh - 180px)` as a theme token and use its utility. Inline styles are reserved for CSS custom properties and runtime-computed geometry.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isStoryFile(file) || isGeneratedFile(file, context.sourceCode.text)) {
          return false;
        }
        return undefined;
      },
      "JSXAttribute[name.name='style']"(node: ESTree.JSXAttribute): void {
        if (node.value?.type !== "JSXExpressionContainer") return;
        if (isStaticStyleExpression(node.value.expression, context.sourceCode)) {
          context.report({ node, messageId: "staticInlineStyle" });
        }
      },
    };
  },
});
