/**
 * @fileoverview no-zod-presence-refinement — put a presence relation between optional fields into the schema's shape.
 *
 * `z.object({ emotion: E.optional(), delivery: D.optional() }).refine((c) => !(c.emotion && c.delivery))` rejects the
 * combination at runtime, but `z.infer` still yields `{ emotion?: E; delivery?: D }`, so every producer may build the
 * rejected value and every reader re-checks which fields are set. The rule reports a refinement whose predicate (or a
 * `superRefine` branch that adds an issue) only tests which of two or more optional or nullable fields of that object
 * are present. A union of the allowed field combinations states the same contract in the type. An option of a same-file
 * `z.discriminatedUnion` is silent: Zod accepts neither a plain union there nor two options with the same tag.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";
import { zodExtensionShape, zodFactory, zodObjectFields, zodObjectShape } from "./_zod-schema.js";

const NAME = "no-zod-presence-refinement";
const REFINEMENTS: ReadonlySet<string> = new Set(["refine", "superRefine"]);
const SHAPE_KEEPING: ReadonlySet<string> = new Set([
  "strict", "strip", "passthrough", "loose", "refine", "superRefine", "check", "describe", "meta", "readonly",
]);
const ABSENT_MARKERS: ReadonlySet<string> = new Set(["optional", "nullable", "nullish"]);
const PRESENT_MARKERS: ReadonlySet<string> = new Set(["default", "prefault", "catch", "nonoptional"]);
const EQUALITY: ReadonlySet<string> = new Set(["===", "!==", "==", "!="]);
const MAX_DEPTH = 4;
const MAX_FIELDS = 8;

type FieldOf = (node: Node) => string | null;

/** The fields of the object schema `receiver` refines that may be absent after parsing. */
function absentableFields(receiver: Node, source: SourceCode, depth: number): ReadonlySet<string> | null {
  if (depth > MAX_DEPTH) return null;
  const node = unwrapExpression(receiver);
  if (node.type === "Identifier") {
    const initializer = stableConstInitializer(source, node)?.value;
    return initializer === undefined ? null : absentableFields(initializer, source, depth + 1);
  }
  if (node.type !== "CallExpression" || node.optional) return null;
  const callee = unwrapExpression(node.callee);
  if (callee.type === "MemberExpression" && !callee.optional) {
    const method = getPropertyName(callee);
    if (method !== null && SHAPE_KEEPING.has(method)) return absentableFields(callee.object, source, depth + 1);
    const extensionShape = zodExtensionShape(node);
    if (extensionShape !== null) {
      const base = absentableFields(callee.object, source, depth + 1);
      return base === null ? null : applyShapeAbsence(base, extensionShape, source);
    }
  }
  const shape = zodObjectShape(node, source);
  return shape === null ? null : applyShapeAbsence(new Set(), shape, source);
}

function applyShapeAbsence(base: ReadonlySet<string>, shape: ESTree.ObjectExpression, source: SourceCode): ReadonlySet<string> | null {
  if (shape.properties.some((property) => property.type !== "Property" || property.computed)) return null;
  const fields = new Set(base);
  for (const field of zodObjectFields(shape)) {
    if (mayBeAbsent(field.property.value, source)) fields.add(field.name);
    else fields.delete(field.name);
  }
  return fields;
}

/** Whether the outermost absence-relevant wrapper of a field schema leaves the parsed value possibly absent. */
function mayBeAbsent(value: Node, source: SourceCode): boolean {
  let node = unwrapExpression(value);
  while (node.type === "CallExpression" && !node.optional) {
    const step = absenceWrapperStep(node, source);
    if (step === null) return false;
    if (step.name !== null) {
      if (ABSENT_MARKERS.has(step.name)) return true;
      if (PRESENT_MARKERS.has(step.name)) return false;
    }
    if (step.next === null) return false;
    node = unwrapExpression(step.next);
  }
  return false;
}

function absenceWrapperStep(
  node: ESTree.CallExpression,
  source: SourceCode,
): { readonly name: string | null; readonly next: Node | null } | null {
  const factory = zodFactory(node.callee, source);
  if (factory !== null) {
    const inner = node.arguments[0];
    const next = factory === "readonly" && inner !== undefined && inner.type !== "SpreadElement" ? inner : null;
    return { name: factory, next };
  }
  const callee = unwrapExpression(node.callee);
  return callee.type === "MemberExpression" ? { name: getPropertyName(callee), next: callee.object } : null;
}

/** A Boolean function of which fields are present. */
interface Formula {
  readonly fields: ReadonlySet<string>;
  readonly holds: (present: ReadonlySet<string>) => boolean;
}

const constant = (value: boolean): Formula => ({ fields: new Set(), holds: () => value });

function combine(parts: readonly Formula[], holds: (present: ReadonlySet<string>) => boolean): Formula {
  return { fields: new Set(parts.flatMap((part) => [...part.fields])), holds };
}

function fieldPresence(field: string, present: boolean): Formula {
  return { fields: new Set([field]), holds: (fields) => fields.has(field) === present };
}

/** `node` as a presence formula, when it is built only from presence tests and Boolean connectives. */
function presence(node: Node, fieldOf: FieldOf): Formula | null {
  const value = unwrapExpression(node);
  const field = fieldOf(value);
  if (field !== null) return fieldPresence(field, true);
  switch (value.type) {
    case "Literal":
      return typeof value.value === "boolean" ? constant(value.value) : null;
    case "UnaryExpression":
      return value.operator === "!" ? negated(value.argument, fieldOf) : null;
    case "LogicalExpression":
      return value.operator === "??" ? null : connected(value.operator, presence(value.left, fieldOf), presence(value.right, fieldOf));
    case "ConditionalExpression":
      return chosen(presence(value.test, fieldOf), presence(value.consequent, fieldOf), presence(value.alternate, fieldOf));
    case "CallExpression":
      return booleanCall(value, fieldOf);
    case "BinaryExpression":
      return EQUALITY.has(value.operator) ? comparison(value, fieldOf) : null;
    default:
      return null;
  }
}

function negated(argument: Node, fieldOf: FieldOf): Formula | null {
  const inner = presence(argument, fieldOf);
  return inner === null ? null : combine([inner], (p) => !inner.holds(p));
}

function connected(operator: "&&" | "||", left: Formula | null, right: Formula | null): Formula | null {
  if (left === null || right === null) return null;
  return combine([left, right], operator === "&&" ? (p) => left.holds(p) && right.holds(p) : (p) => left.holds(p) || right.holds(p));
}

function chosen(test: Formula | null, yes: Formula | null, no: Formula | null): Formula | null {
  if (test === null || yes === null || no === null) return null;
  return combine([test, yes, no], (p) => (test.holds(p) ? yes.holds(p) : no.holds(p)));
}

function booleanCall(value: ESTree.CallExpression, fieldOf: FieldOf): Formula | null {
  const callee = unwrapExpression(value.callee);
  const [argument] = value.arguments;
  const isBoolean = callee.type === "Identifier" && callee.name === "Boolean" && value.arguments.length === 1;
  return isBoolean && argument !== undefined && argument.type !== "SpreadElement" ? presence(argument, fieldOf) : null;
}

function comparison(value: Extract<Node, { type: "BinaryExpression" }>, fieldOf: FieldOf): Formula | null {
  const equal = value.operator === "===" || value.operator === "==";
  const left = unwrapExpression(value.left);
  const right = unwrapExpression(value.right);
  for (const [side, other] of [[left, right], [right, left]] as const) {
    const tested = absenceTested(side, other, fieldOf);
    if (tested !== undefined) return tested === null ? null : fieldPresence(tested, !equal);
  }
  if (fieldOf(left) !== null || fieldOf(right) !== null) return null;
  const a = presence(left, fieldOf);
  const b = presence(right, fieldOf);
  return a === null || b === null ? null : combine([a, b], (p) => (a.holds(p) === b.holds(p)) === equal);
}

/** The field `side` reads when `other` makes the comparison an absence test; undefined when it is not one. */
function absenceTested(side: Node, other: Node, fieldOf: FieldOf): string | null | undefined {
  if (isAbsentLiteral(other)) return fieldOf(side);
  if (side.type === "UnaryExpression" && side.operator === "typeof" && staticString(other) === "undefined") return fieldOf(unwrapExpression(side.argument));
  return undefined;
}

function isAbsentLiteral(node: Node): boolean {
  const value = unwrapExpression(node);
  if (value.type === "Identifier") return value.name === "undefined";
  if (value.type === "Literal") return value.value === null && !("regex" in value && value.regex !== undefined);
  return value.type === "UnaryExpression" && value.operator === "void";
}

/** Field reads through the callback's value parameter, or its destructured names. */
function fieldReader(parameter: Node | undefined, fields: ReadonlySet<string>): FieldOf | null {
  if (parameter?.type === "Identifier") {
    const name = parameter.name;
    return (node) => {
      if (node.type !== "MemberExpression") return null;
      const object = unwrapExpression(node.object);
      const key = getPropertyName(node);
      return object.type === "Identifier" && object.name === name && key !== null && fields.has(key) ? key : null;
    };
  }
  if (parameter?.type !== "ObjectPattern") return null;
  const locals = new Map<string, string>();
  for (const property of parameter.properties) {
    if (property.type !== "Property" || property.computed || property.value.type !== "Identifier") continue;
    const key = getPropertyName(property);
    if (key !== null && fields.has(key)) locals.set(property.value.name, key);
  }
  return (node) => (node.type === "Identifier" ? (locals.get(node.name) ?? null) : null);
}

/** `if (a) return b; … return c;` with presence-only conditions and results; falling off the end rejects. */
function predicate(body: Node, fieldOf: FieldOf): Formula | null {
  if (body.type !== "BlockStatement") return presence(body, fieldOf);
  const branches: (readonly [Formula, Formula])[] = [];
  for (const statement of body.body) {
    const returned = returnedValue(statement);
    const isGuard = returned === undefined && statement.type === "IfStatement" && statement.alternate === null;
    const result = isGuard ? returnedValue(statement.consequent) : returned;
    const test = isGuard ? presence(statement.test, fieldOf) : constant(true);
    const outcome = result === undefined ? null : presence(result, fieldOf);
    if (test === null || outcome === null) return null;
    branches.push([test, outcome]);
  }
  if (branches.length === 0) return null;
  return combine(branches.flat(), (p) => branches.find(([test]) => test.holds(p))?.[1].holds(p) ?? false);
}

/** Whether `rejects` excludes some combination other than "no field present" — a non-empty patch is not a variant. */
function rejectsVariant(rejects: Formula): boolean {
  const fields = [...rejects.fields];
  if (fields.length < 2 || fields.length > MAX_FIELDS) return false;
  let rejected = 0;
  let onlyEmpty = true;
  for (let mask = 0; mask < 1 << fields.length; mask += 1) {
    if (!rejects.holds(new Set(fields.filter((_, index) => (mask & (1 << index)) !== 0)))) continue;
    rejected += 1;
    if (mask !== 0) onlyEmpty = false;
  }
  return rejected > 0 && rejected < 1 << fields.length && !onlyEmpty;
}

function returnedValue(statement: Node): Node | undefined {
  const sole = statement.type === "BlockStatement" && statement.body.length === 1 ? statement.body[0] : statement;
  return sole?.type === "ReturnStatement" && sole.argument !== null ? sole.argument : undefined;
}

/** Top-level `if` conditions of a `superRefine` body that only add issues and reject a variant. */
function issueBranches(body: Node, context: string, fieldOf: FieldOf): (readonly [Node, Formula])[] {
  if (body.type !== "BlockStatement") return [];
  const branches: (readonly [Node, Formula])[] = [];
  for (const statement of body.body) {
    if (statement.type !== "IfStatement" || !onlyAddsIssues(statement.consequent, context)) continue;
    const rejects = presence(statement.test, fieldOf);
    if (rejects !== null && rejectsVariant(rejects)) branches.push([statement.test, rejects]);
  }
  return branches;
}

/** Whether a branch only reports issues through the refinement context (and may return). */
function onlyAddsIssues(statement: Node, context: string): boolean {
  const statements = statement.type === "BlockStatement" ? statement.body : [statement];
  let reports = false;
  for (const entry of statements) {
    if (entry.type === "ReturnStatement" && entry.argument === null) continue;
    if (entry.type !== "ExpressionStatement" || entry.expression.type !== "CallExpression") return false;
    const callee = unwrapExpression(entry.expression.callee);
    if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "addIssue") return false;
    const object = unwrapExpression(callee.object);
    if (object.type !== "Identifier" || object.name !== context) return false;
    reports = true;
  }
  return reports;
}

/** Whether the chain around `refinement`, or the `const` it initializes, is an option of a `z.discriminatedUnion`. */
function isDiscriminatedOption(refinement: Node, source: SourceCode): boolean {
  let schema = outerExpression(refinement);
  let parent = parentOf(schema);
  while ((parent?.type === "MemberExpression" && parent.object === schema) || (parent?.type === "CallExpression" && parent.callee === schema)) {
    schema = outerExpression(parent);
    parent = parentOf(schema);
  }
  if (isOptionSlot(schema, source)) return true;
  if (parent?.type !== "VariableDeclarator" || parent.id.type !== "Identifier") return false;
  const variable = findVariable(source.getScope(parent), parent.id.name);
  return variable?.references.some(({ identifier }) => isOptionSlot(outerExpression(identifier), source)) ?? false;
}

function isOptionSlot(node: Node, source: SourceCode): boolean {
  const options = parentOf(node);
  if (options?.type !== "ArrayExpression") return false;
  const list = outerExpression(options);
  const call = parentOf(list);
  return call?.type === "CallExpression" && call.arguments[1] === list && zodFactory(call.callee, source) === "discriminatedUnion";
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Model a presence relation between optional Zod object fields as a union of the allowed shapes.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      presenceRefinement:
        "This refinement only checks which of {{fields}} are present, so the inferred type still allows the combination it rejects. Declare the allowed combinations as a union of object schemas instead.",
    },
  },
  createOnce(context) {
    const report = (node: Node, fields: ReadonlySet<string>): void => {
      context.report({ node, messageId: "presenceRefinement", data: { fields: [...fields].map((field) => `\`${field}\``).join(", ") } });
    };
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        const text = context.sourceCode.text;
        return /\.(?:super)?[Rr]efine\(/u.test(text) && !isTestFile(file) && !isGeneratedFile(file, text);
      },
      CallExpression(node: ESTree.CallExpression) {
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression" || callee.computed || node.optional) return;
        const method = getPropertyName(callee);
        const callback = node.arguments[0];
        if (method === null || !REFINEMENTS.has(method) || callback === undefined) return;
        const fn = unwrapExpression(callback);
        if ((fn.type !== "ArrowFunctionExpression" && fn.type !== "FunctionExpression") || fn.body === null) return;
        const fields = absentableFields(callee.object, context.sourceCode, 0);
        if (fields === null || fields.size < 2) return;
        const [value, issues] = fn.params;
        const fieldOf = fieldReader(value, fields);
        if (fieldOf === null) return;
        if (method === "refine") {
          const allowed = predicate(fn.body, fieldOf);
          if (allowed !== null && rejectsVariant(combine([allowed], (p) => !allowed.holds(p))) && !isDiscriminatedOption(node, context.sourceCode)) {
            report(callee.property, allowed.fields);
          }
        } else if (issues?.type === "Identifier") {
          const branches = issueBranches(fn.body, issues.name, fieldOf);
          if (branches.length === 0 || isDiscriminatedOption(node, context.sourceCode)) return;
          for (const [test, rejects] of branches) report(test, rejects.fields);
        }
      },
    };
  },
});
