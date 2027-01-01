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
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName, staticString } from "../utils/static-string.js";
import {
  ABSENT_MARKERS,
  type AbsenceState,
  fieldReader,
  isAbsentLiteral,
  isAllowedFieldWrapper,
  isDiscriminatedOption,
  isReadOnlyArrayUsage,
  itemPresenceCheck,
  mayReturnEarly,
  onlyAddsIssues,
  PRESENT_MARKERS,
  resolveSchemaFields,
  returnedValue,
  type SchemaFieldAdapter,
  soleReturn,
  unwrapSchemaAlias,
  updateAbsenceState,
} from "./_zod-refinement.js";
import { zodFactory } from "./_zod-schema.js";

const NAME = "no-zod-presence-refinement";
const REFINEMENTS: ReadonlySet<string> = new Set(["refine", "superRefine"]);
const EQUALITY: ReadonlySet<string> = new Set(["===", "!==", "==", "!="]);
const MAX_DEPTH = 4;
const MAX_FIELDS = 8;

type FieldOf = (node: Node) => string | null;

interface FieldAbsence {
  readonly nullable: boolean;
  readonly optional: boolean;
}

interface Env {
  readonly fieldOf: FieldOf;
  readonly localFormulas: ReadonlyMap<string, Formula>;
  readonly localFieldArrays: ReadonlyMap<string, readonly string[]>;
}

const FIELD_ABSENCE_ADAPTER: SchemaFieldAdapter<FieldAbsence> = {
  classify: fieldAbsence,
  setOptional: (state, optional) => ({ ...state, optional }),
};

/** The fields of the object schema `receiver` refines that may be absent after parsing. */
function absentableFields(receiver: Node, source: SourceCode): ReadonlySet<string> | null {
  const map = resolveSchemaFields(receiver, source, FIELD_ABSENCE_ADAPTER);
  if (map === null) return null;
  const absentables = new Set<string>();
  for (const [name, state] of map) {
    if (state.nullable || state.optional) absentables.add(name);
  }
  return absentables;
}

/** Whether the outermost absence-relevant wrapper of a field schema leaves the parsed value possibly absent. */
function fieldAbsence(value: Node, source: SourceCode): FieldAbsence {
  let node = unwrapSchemaAlias(value, source, MAX_DEPTH);
  let state: AbsenceState = { nullable: null, optional: null };
  while (node.type === "CallExpression" && !node.optional) {
    const step = absenceWrapperStep(node, source);
    if (step === null || (!step.isFactory && step.name !== null && !isAllowedFieldWrapper(step.name))) break;
    if (step.name !== null) state = updateAbsenceState(state, step.name, node, step.isFactory);
    if (step.next === null) break;
    node = unwrapSchemaAlias(step.next, source, MAX_DEPTH);
  }
  return { nullable: state.nullable === true, optional: state.optional === true };
}

function absenceWrapperStep(
  node: ESTree.CallExpression,
  source: SourceCode,
): { readonly name: string | null; readonly next: Node | null; readonly isFactory: boolean } | null {
  const factory = zodFactory(node.callee, source);
  if (factory !== null) {
    const inner = node.arguments[0];
    const unwraps = factory === "readonly" || ABSENT_MARKERS.has(factory) || PRESENT_MARKERS.has(factory);
    const next = unwraps && inner !== undefined && inner.type !== "SpreadElement" ? inner : null;
    return { name: factory, next, isFactory: true };
  }
  const callee = unwrapExpression(node.callee);
  return callee.type === "MemberExpression" && !callee.optional
    ? { name: getPropertyName(callee), next: callee.object, isFactory: false }
    : null;
}

/** A Boolean function of which fields are present. */
interface Formula {
  readonly fields: ReadonlySet<string>;
  readonly booleanValued: boolean;
  readonly holds: (present: ReadonlySet<string>) => boolean;
}

const constant = (value: boolean): Formula => ({ fields: new Set(), booleanValued: true, holds: () => value });

function combine(parts: readonly Formula[], holds: (present: ReadonlySet<string>) => boolean, booleanValued = true): Formula {
  return { fields: new Set(parts.flatMap((part) => [...part.fields])), booleanValued, holds };
}

function fieldPresence(field: string, present: boolean): Formula {
  return { fields: new Set([field]), booleanValued: true, holds: (fields) => fields.has(field) === present };
}

/** `node` as a presence formula, when it is built only from presence tests and Boolean connectives. */
function presence(node: Node, env: Env): Formula | null {
  const value = unwrapExpression(node);
  if (value.type === "Identifier") {
    const alias = env.localFormulas.get(value.name);
    if (alias !== undefined) return alias;
  }
  const field = env.fieldOf(value);
  if (field !== null) return { ...fieldPresence(field, true), booleanValued: false };
  switch (value.type) {
    case "Literal":
      return typeof value.value === "boolean" ? constant(value.value) : null;
    case "UnaryExpression":
      return value.operator === "!" ? negated(value.argument, env) : null;
    case "LogicalExpression":
      return value.operator === "??" ? null : connected(value.operator, presence(value.left, env), presence(value.right, env));
    case "ConditionalExpression":
      return chosen(presence(value.test, env), presence(value.consequent, env), presence(value.alternate, env));
    case "CallExpression":
      return presenceCall(value, env);
    case "BinaryExpression":
      return EQUALITY.has(value.operator) ? comparison(value, env) : null;
    default:
      return null;
  }
}

function negated(argument: Node, env: Env): Formula | null {
  const inner = presence(argument, env);
  return inner === null ? null : combine([inner], (p) => !inner.holds(p), true);
}

function connected(operator: "&&" | "||", left: Formula | null, right: Formula | null): Formula | null {
  if (left === null || right === null) return null;
  return combine(
    [left, right],
    operator === "&&" ? (p) => left.holds(p) && right.holds(p) : (p) => left.holds(p) || right.holds(p),
    left.booleanValued && right.booleanValued,
  );
}

function chosen(test: Formula | null, yes: Formula | null, no: Formula | null): Formula | null {
  if (test === null || yes === null || no === null) return null;
  return combine([test, yes, no], (p) => (test.holds(p) ? yes.holds(p) : no.holds(p)), yes.booleanValued && no.booleanValued);
}

function presenceCall(value: ESTree.CallExpression, env: Env): Formula | null {
  if (value.optional) return null;
  const callee = unwrapExpression(value.callee);
  const [argument] = value.arguments;
  if (callee.type === "Identifier" && callee.name === "Boolean" && value.arguments.length === 1 && argument !== undefined && argument.type !== "SpreadElement") {
    const inner = presence(argument, env);
    return inner === null ? null : { ...inner, booleanValued: true };
  }
  if (callee.type !== "MemberExpression" || callee.optional || value.arguments.length !== 1 || argument === undefined || argument.type === "SpreadElement") {
    return null;
  }
  const method = getPropertyName(callee);
  if (method !== "some" && method !== "every") return null;
  return arrayPresence(callee.object, method, argument, env);
}

function arrayPresence(receiver: Node, method: "some" | "every", callback: Node, env: Env): Formula | null {
  const target = unwrapExpression(receiver);
  const fields = target.type === "Identifier" ? (env.localFieldArrays.get(target.name) ?? null) : extractFieldArray(target, env.fieldOf);
  if (fields === null || fields.length === 0) return null;
  const fn = unwrapExpression(callback);
  if ((fn.type !== "ArrowFunctionExpression" && fn.type !== "FunctionExpression") || fn.params.length !== 1 || fn.body === null) return null;
  const [param] = fn.params;
  if (param?.type !== "Identifier") return null;
  const body = fn.body.type === "BlockStatement" ? soleReturn(fn.body) : fn.body;
  if (body === undefined) return null;
  const check = itemPresenceCheck(body, param.name);
  if (check === null) return null;
  const atoms = fields.map((field) => fieldPresence(field, check.present));
  const [first, ...rest] = atoms;
  if (first === undefined) return null;
  return combine(
    atoms,
    method === "some"
      ? (p) => first.holds(p) || rest.some((atom) => atom.holds(p))
      : (p) => first.holds(p) && rest.every((atom) => atom.holds(p)),
  );
}

function extractFieldArray(node: Node, fieldOf: FieldOf): readonly string[] | null {
  const value = unwrapExpression(node);
  if (value.type !== "ArrayExpression" || value.elements.length === 0) return null;
  const names: string[] = [];
  for (const element of value.elements) {
    if (element === null || element.type === "SpreadElement") return null;
    const field = fieldOf(unwrapExpression(element));
    if (field === null) return null;
    names.push(field);
  }
  return names;
}

function comparison(value: Extract<Node, { type: "BinaryExpression" }>, env: Env): Formula | null {
  const equal = value.operator === "===" || value.operator === "==";
  const left = unwrapExpression(value.left);
  const right = unwrapExpression(value.right);
  for (const [side, other] of [[left, right], [right, left]] as const) {
    const tested = absenceTested(side, other, env.fieldOf);
    if (tested !== undefined) return tested === null ? null : fieldPresence(tested, !equal);
  }
  if (env.fieldOf(left) !== null || env.fieldOf(right) !== null) return null;
  const a = presence(left, env);
  const b = presence(right, env);
  if (a === null || b === null || !a.booleanValued || !b.booleanValued) return null;
  return combine([a, b], (p) => (a.holds(p) === b.holds(p)) === equal);
}

/** The field `side` reads when `other` makes the comparison an absence test; undefined when it is not one. */
function absenceTested(side: Node, other: Node, fieldOf: FieldOf): string | null | undefined {
  if (isAbsentLiteral(other)) return fieldOf(side);
  if (side.type === "UnaryExpression" && side.operator === "typeof" && staticString(other) === "undefined") return fieldOf(unwrapExpression(side.argument));
  return undefined;
}

function collectLocals(body: ESTree.BlockStatement, baseEnv: Env): Env {
  const localFormulas = new Map(baseEnv.localFormulas);
  const localFieldArrays = new Map(baseEnv.localFieldArrays);
  const env: Env = { ...baseEnv, localFormulas, localFieldArrays };
  for (const statement of body.body) {
    if (statement.type !== "VariableDeclaration" || statement.kind !== "const") continue;
    for (const decl of statement.declarations) {
      if (decl.id.type !== "Identifier" || decl.init === null) continue;
      const arr = extractFieldArray(decl.init, env.fieldOf);
      if (arr !== null && isReadOnlyArrayUsage(body, decl.id)) {
        localFieldArrays.set(decl.id.name, arr);
        continue;
      }
      const formula = presence(decl.init, env);
      if (formula !== null) localFormulas.set(decl.id.name, formula);
    }
  }
  return env;
}

/** `if (a) return b; … return c;` with presence-only conditions and results; falling off the end rejects. */
function predicate(body: Node, baseEnv: Env): Formula | null {
  if (body.type !== "BlockStatement") return presence(body, baseEnv);
  const env = collectLocals(body, baseEnv);
  const branches: (readonly [Formula, Formula])[] = [];
  for (const statement of body.body) {
    if (statement.type === "VariableDeclaration" && statement.kind === "const") continue;
    const returned = returnedValue(statement);
    const isGuard = returned === undefined && statement.type === "IfStatement" && statement.alternate === null;
    const result = isGuard ? returnedValue(statement.consequent) : returned;
    const test = isGuard ? presence(statement.test, env) : constant(true);
    const outcome = result === undefined ? null : presence(result, env);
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

/** Top-level `if` conditions of a `superRefine` body that only add issues and reject a variant. */
function issueBranches(body: Node, context: string, baseEnv: Env): (readonly [Node, Formula])[] {
  if (body.type !== "BlockStatement") return [];
  const env = collectLocals(body, baseEnv);
  const branches: (readonly [Node, Formula])[] = [];
  for (const statement of body.body) {
    if (statement.type === "IfStatement" && onlyAddsIssues(statement.consequent, context)) {
      const rejects = presence(statement.test, env);
      if (rejects !== null && rejectsVariant(rejects)) branches.push([statement.test, rejects]);
    }
    if (mayReturnEarly(statement)) break;
  }
  return branches;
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
        const fields = absentableFields(callee.object, context.sourceCode);
        if (fields === null || fields.size < 2) return;
        const [value, issues] = fn.params;
        const fieldOf = fieldReader(value, fields);
        if (fieldOf === null) return;
        const baseEnv: Env = { fieldOf, localFormulas: new Map(), localFieldArrays: new Map() };
        if (method === "refine") {
          const allowed = predicate(fn.body, baseEnv);
          if (allowed !== null && rejectsVariant(combine([allowed], (p) => !allowed.holds(p))) && !isDiscriminatedOption(node, context.sourceCode)) {
            report(callee.property, allowed.fields);
          }
        } else if (issues?.type === "Identifier") {
          const branches = issueBranches(fn.body, issues.name, baseEnv);
          if (branches.length === 0 || isDiscriminatedOption(node, context.sourceCode)) return;
          for (const [test, rejects] of branches) report(test, rejects.fields);
        }
      },
    };
  },
});
