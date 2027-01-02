/**
 * @fileoverview no-zod-state-dependent-nullable — model a tag-dependent optional or nullable Zod object field as a discriminated union.
 *
 * `z.object({ status: z.enum(["pending", "failed"]), failureCode: CodeSchema.nullable() }).refine((v) => v.status === "failed" ? v.failureCode !== null : v.failureCode === null)`
 * rejects inconsistent combinations at runtime, but `z.infer` still gives `failureCode: Code | null` on every variant.
 * Producers can build invalid objects without a type error, and readers must re-check nullability after narrowing `status`.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isPresent } from "../utils/is-present.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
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

const NAME = "no-zod-state-dependent-nullable";
const REFINEMENTS: ReadonlySet<string> = new Set(["refine", "superRefine"]);
const BOOLEAN_FACTORIES: ReadonlySet<string> = new Set(["boolean", "coerce.boolean", "stringbool"]);
const TRUTHY_FACTORIES: ReadonlySet<string> = new Set([
  "object", "strictObject", "looseObject", "discriminatedUnion",
  "array", "tuple", "record", "map", "set", "date", "function", "symbol", "instanceof", "file",
]);
const EQUALITY: ReadonlySet<string> = new Set(["===", "!==", "==", "!="]);
const MAX_DEPTH = 4;
const MAX_FIELDS = 8;
const MAX_STATES = 256;
const OTHER_TAG = Symbol("other");

type TagLiteral = string | number | boolean;
type TagValue = TagLiteral | typeof OTHER_TAG;

interface FieldMeta {
  readonly nullable: boolean;
  readonly optional: boolean;
  readonly absentable: boolean;
  readonly isBoolean: boolean;
  readonly truthyWhenPresent: boolean;
  readonly closedDomain: readonly TagLiteral[] | null;
}

type FactoryClassification = Omit<FieldMeta, "nullable" | "optional" | "absentable">;

type SchemaFields = ReadonlyMap<string, FieldMeta>;

interface Formula {
  readonly tags: ReadonlyMap<string, ReadonlySet<TagLiteral>>;
  readonly absentables: ReadonlySet<string>;
  readonly booleanValued: boolean;
  readonly holds: (tagValues: ReadonlyMap<string, TagValue>, present: ReadonlySet<string>) => boolean;
}

interface Env {
  readonly readField: (node: Node) => string | null;
  readonly fields: SchemaFields;
  readonly source: SourceCode;
  readonly localFormulas: ReadonlyMap<string, Formula>;
  readonly localFieldArrays: ReadonlyMap<string, readonly string[]>;
}

const constant = (value: boolean): Formula => ({
  tags: new Map(),
  absentables: new Set(),
  booleanValued: true,
  holds: () => value,
});

function combine(parts: readonly Formula[], holds: Formula["holds"], booleanValued = true): Formula {
  const absentables = new Set<string>();
  for (const part of parts) {
    for (const field of part.absentables) absentables.add(field);
  }
  return { tags: mergeMaps(parts), absentables, booleanValued, holds };
}

function mergeMaps(parts: readonly Formula[]): Map<string, Set<TagLiteral>> {
  const tags = new Map<string, Set<TagLiteral>>();
  for (const part of parts) {
    for (const [name, literals] of part.tags) {
      let bucket = tags.get(name);
      if (bucket === undefined) {
        bucket = new Set();
        tags.set(name, bucket);
      }
      for (const lit of literals) bucket.add(lit);
    }
  }
  return tags;
}

function tagMatches(field: string, values: readonly TagLiteral[], positive: boolean): Formula {
  const accepted = new Set<TagLiteral>(values);
  return {
    tags: new Map([[field, accepted]]),
    absentables: new Set(),
    booleanValued: true,
    holds: (tagValues) => {
      const current = tagValues.get(field);
      const hit = current !== undefined && current !== OTHER_TAG && accepted.has(current);
      return positive ? hit : !hit;
    },
  };
}

function fieldPresence(field: string, present: boolean): Formula {
  return {
    tags: new Map(),
    absentables: new Set([field]),
    booleanValued: true,
    holds: (_tagValues, presentSet) => presentSet.has(field) === present,
  };
}

const FIELD_META_ADAPTER: SchemaFieldAdapter<FieldMeta> = {
  classify: classifyField,
  setOptional: (meta, optional) => ({ ...meta, optional, absentable: meta.nullable || optional }),
};

function schemaFields(receiver: Node, source: SourceCode): Map<string, FieldMeta> | null {
  return resolveSchemaFields(receiver, source, FIELD_META_ADAPTER);
}

function classifyField(value: Node, source: SourceCode): FieldMeta {
  let node = unwrapSchemaAlias(value, source, MAX_DEPTH);
  let absence: AbsenceState = { nullable: null, optional: null };
  let isBoolean = false;
  let truthyWhenPresent = false;
  let closedDomain: readonly TagLiteral[] | null = null;
  let sawOverwrite = false;
  while (node.type === "CallExpression" && !node.optional) {
    const step = wrapperStep(node, source);
    if (step === null || (step.method !== null && !isAllowedFieldWrapper(step.method))) break;
    const marker = step.factory ?? step.method;
    if (marker !== null) absence = updateAbsenceState(absence, marker, node, step.factory !== null);
    if (marker === "overwrite" || marker === "catch") sawOverwrite = true;
    if (step.factory !== null) {
      const leaf = classifyFactory(step.factory, node, source, sawOverwrite);
      isBoolean = isBoolean || leaf.isBoolean;
      truthyWhenPresent = truthyWhenPresent || leaf.truthyWhenPresent;
      closedDomain = closedDomain ?? leaf.closedDomain;
    }
    if (step.next === null) break;
    node = unwrapSchemaAlias(step.next, source, MAX_DEPTH);
  }
  const nullable = absence.nullable === true;
  const optional = absence.optional === true;
  return { nullable, optional, absentable: nullable || optional, isBoolean, truthyWhenPresent, closedDomain };
}

function wrapperStep(
  node: ESTree.CallExpression,
  source: SourceCode,
): { readonly factory: string | null; readonly method: string | null; readonly next: Node | null } | null {
  const factory = zodFactory(node.callee, source);
  if (factory !== null) {
    const inner = node.arguments[0];
    const unwraps = factory === "readonly" || ABSENT_MARKERS.has(factory) || PRESENT_MARKERS.has(factory);
    const next = unwraps && inner !== undefined && inner.type !== "SpreadElement" ? inner : null;
    return { factory, method: null, next };
  }
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression" || callee.optional) return null;
  const method = getPropertyName(callee);
  return method === null ? null : { factory: null, method, next: callee.object };
}

function classifyFactory(
  factory: string,
  call: ESTree.CallExpression,
  source: SourceCode,
  sawOverwrite: boolean,
): FactoryClassification {
  if (BOOLEAN_FACTORIES.has(factory)) return { isBoolean: true, truthyWhenPresent: false, closedDomain: null };
  if (TRUTHY_FACTORIES.has(factory)) return { isBoolean: false, truthyWhenPresent: true, closedDomain: null };
  const domain = factory === "literal" ? literalArgument(call, source) : factory === "enum" ? enumArgument(call, source) : null;
  if (domain === null || sawOverwrite) return { isBoolean: false, truthyWhenPresent: false, closedDomain: null };
  return { isBoolean: false, truthyWhenPresent: domain.every((item) => Boolean(item)), closedDomain: domain };
}

function literalArgument(call: ESTree.CallExpression, source: SourceCode): readonly TagLiteral[] | null {
  if (call.arguments.length === 0 || call.arguments.length > 2) return null;
  const [arg] = call.arguments;
  if (arg === undefined || arg.type === "SpreadElement") return null;
  const target = unwrapSchemaAlias(arg, source, MAX_DEPTH);
  if (target.type === "ArrayExpression") return staticTagList(target, source);
  const single = staticTagLiteral(target, source);
  return single === null ? null : [single];
}

function enumArgument(call: ESTree.CallExpression, source: SourceCode): readonly TagLiteral[] | null {
  if (call.arguments.length === 0 || call.arguments.length > 2) return null;
  const [arg] = call.arguments;
  if (arg === undefined || arg.type === "SpreadElement") return null;
  const target = unwrapSchemaAlias(arg, source, MAX_DEPTH);
  return target.type === "ArrayExpression" ? staticTagList(target, source) : null;
}

function staticTagList(list: ESTree.ArrayExpression, source: SourceCode): readonly TagLiteral[] | null {
  if (list.elements.length === 0) return null;
  const literals: TagLiteral[] = [];
  for (const element of list.elements) {
    if (element === null || element.type === "SpreadElement") return null;
    const literal = staticTagLiteral(element, source);
    if (literal === null) return null;
    literals.push(literal);
  }
  return literals;
}

function staticTagLiteral(node: Node, source: SourceCode, depth = 0): TagLiteral | null {
  if (depth > MAX_DEPTH) return null;
  const value = unwrapExpression(node);
  if (value.type === "Literal") {
    if ("regex" in value && value.regex !== undefined) return null;
    if (typeof value.value === "string" || typeof value.value === "number" || typeof value.value === "boolean") {
      return value.value;
    }
    return null;
  }
  if (value.type === "UnaryExpression" && value.operator === "-" && value.argument.type === "Literal" && typeof value.argument.value === "number") {
    return -value.argument.value;
  }
  if (value.type === "Identifier") {
    const init = stableConstInitializer(source, value)?.value;
    return init === undefined ? null : staticTagLiteral(init, source, depth + 1);
  }
  return null;
}

function parseFormula(node: Node, env: Env): Formula | null {
  const value = unwrapExpression(node);
  if (value.type === "Identifier") {
    const alias = env.localFormulas.get(value.name);
    if (alias !== undefined) return alias;
  }
  const direct = env.readField(value);
  if (direct !== null) return directFieldFormula(direct, env.fields);
  switch (value.type) {
    case "Literal":
      return typeof value.value === "boolean" ? constant(value.value) : null;
    case "UnaryExpression": {
      if (value.operator !== "!") return null;
      const inner = parseFormula(value.argument, env);
      return inner === null ? null : negate(inner);
    }
    case "LogicalExpression":
      return value.operator === "??" ? null : connect(value.operator, parseFormula(value.left, env), parseFormula(value.right, env));
    case "ConditionalExpression":
      return choose(parseFormula(value.test, env), parseFormula(value.consequent, env), parseFormula(value.alternate, env));
    case "CallExpression":
      return parseCall(value, env);
    case "BinaryExpression":
      return EQUALITY.has(value.operator) ? parseComparison(value, env) : null;
    default:
      return null;
  }
}

function directFieldFormula(field: string, fields: SchemaFields): Formula | null {
  const meta = fields.get(field);
  if (meta === undefined) return null;
  if (meta.absentable) return meta.truthyWhenPresent ? { ...fieldPresence(field, true), booleanValued: false } : null;
  return meta.isBoolean ? tagMatches(field, [true], true) : null;
}

function negate(inner: Formula): Formula {
  return combine([inner], (tv, p) => !inner.holds(tv, p), true);
}

function connect(operator: "&&" | "||", left: Formula | null, right: Formula | null): Formula | null {
  if (left === null || right === null) return null;
  return combine(
    [left, right],
    operator === "&&" ? (tv, p) => left.holds(tv, p) && right.holds(tv, p) : (tv, p) => left.holds(tv, p) || right.holds(tv, p),
    left.booleanValued && right.booleanValued,
  );
}

function choose(test: Formula | null, yes: Formula | null, no: Formula | null): Formula | null {
  if (test === null || yes === null || no === null) return null;
  return combine([test, yes, no], (tv, p) => (test.holds(tv, p) ? yes.holds(tv, p) : no.holds(tv, p)), yes.booleanValued && no.booleanValued);
}

function parseCall(call: ESTree.CallExpression, env: Env): Formula | null {
  if (call.optional) return null;
  const callee = unwrapExpression(call.callee);
  const [argument] = call.arguments;
  if (callee.type === "Identifier" && callee.name === "Boolean" && call.arguments.length === 1 && argument !== undefined && argument.type !== "SpreadElement") {
    const inner = parseFormula(argument, env);
    return inner === null ? null : { ...inner, booleanValued: true };
  }
  if (callee.type !== "MemberExpression" || callee.optional || call.arguments.length !== 1 || argument === undefined || argument.type === "SpreadElement") {
    return null;
  }
  const method = getPropertyName(callee);
  if (method === "includes") return parseIncludes(callee.object, argument, env);
  if (method === "some" || method === "every") return parseArrayPresence(callee.object, method, argument, env);
  return null;
}

function parseIncludes(receiver: Node, argument: Node, env: Env): Formula | null {
  const field = env.readField(unwrapExpression(argument));
  if (field === null || env.fields.get(field)?.absentable) return null;
  const list = unwrapExpression(receiver);
  const literals = list.type === "ArrayExpression" ? staticTagList(list, env.source) : null;
  return literals === null ? null : tagMatches(field, literals, true);
}

function parseArrayPresence(receiver: Node, method: "some" | "every", callback: Node, env: Env): Formula | null {
  const fields = readAbsentableArray(receiver, env);
  if (fields === null || fields.length === 0) return null;
  const fn = unwrapExpression(callback);
  if ((fn.type !== "ArrowFunctionExpression" && fn.type !== "FunctionExpression") || fn.params.length !== 1 || fn.body === null) return null;
  const [param] = fn.params;
  if (param?.type !== "Identifier") return null;
  const body = fn.body.type === "BlockStatement" ? soleReturn(fn.body) : fn.body;
  if (body === undefined) return null;
  const check = itemPresenceCheck(body, param.name);
  if (check === null || (!check.explicit && fields.some((field) => !env.fields.get(field)?.truthyWhenPresent))) return null;
  const atoms = fields.map((field) => fieldPresence(field, check.present));
  const [first, ...rest] = atoms;
  if (first === undefined) return null;
  return combine(
    atoms,
    method === "some"
      ? (tv, p) => first.holds(tv, p) || rest.some((atom) => atom.holds(tv, p))
      : (tv, p) => first.holds(tv, p) && rest.every((atom) => atom.holds(tv, p)),
  );
}

function readAbsentableArray(receiver: Node, env: Env): readonly string[] | null {
  const target = unwrapExpression(receiver);
  if (target.type === "Identifier") return env.localFieldArrays.get(target.name) ?? null;
  return extractAbsentableArray(target, env);
}

function extractAbsentableArray(node: Node, env: Env): readonly string[] | null {
  const value = unwrapExpression(node);
  if (value.type !== "ArrayExpression" || value.elements.length === 0) return null;
  const names: string[] = [];
  for (const element of value.elements) {
    if (element === null || element.type === "SpreadElement") return null;
    const field = env.readField(unwrapExpression(element));
    if (field === null || !env.fields.get(field)?.absentable) return null;
    names.push(field);
  }
  return names;
}

function parseComparison(value: Extract<Node, { type: "BinaryExpression" }>, env: Env): Formula | null {
  const equal = value.operator === "===" || value.operator === "==";
  const left = unwrapExpression(value.left);
  const right = unwrapExpression(value.right);
  const leftResult = compareSide(left, right, equal, env, 0);
  if (leftResult !== undefined) return leftResult;
  const rightResult = compareSide(right, left, equal, env, 0);
  if (rightResult !== undefined) return rightResult;
  const a = parseFormula(left, env);
  const b = parseFormula(right, env);
  if (a === null || b === null || !a.booleanValued || !b.booleanValued) return null;
  return combine([a, b], (tv, p) => (a.holds(tv, p) === b.holds(tv, p)) === equal);
}

function compareSide(side: Node, other: Node, equal: boolean, env: Env, depth: number): Formula | null | undefined {
  const absentField = absenceTested(side, other, env);
  if (absentField !== undefined) {
    return absentField !== null && env.fields.get(absentField)?.absentable ? fieldPresence(absentField, !equal) : null;
  }
  const field = env.readField(side);
  if (field === null) return undefined;
  const meta = env.fields.get(field);
  if (meta === undefined) return null;
  if (other.type === "ConditionalExpression") {
    return compareConditional(side, other, equal, env, meta, depth);
  }
  const literal = staticTagLiteral(other, env.source);
  if (literal === null) return !meta.absentable && meta.isBoolean ? undefined : null;
  if (!meta.absentable) return tagMatches(field, [literal], equal);
  return meta.closedDomain !== null && meta.closedDomain.length === 1 && meta.closedDomain[0] === literal ? fieldPresence(field, equal) : null;
}

function compareConditional(
  side: Node,
  other: ESTree.ConditionalExpression,
  equal: boolean,
  env: Env,
  meta: FieldMeta,
  depth: number,
): Formula | null | undefined {
  if (depth >= MAX_DEPTH) return null;
  const test = parseFormula(other.test, env);
  const yes = compareSide(side, unwrapExpression(other.consequent), equal, env, depth + 1);
  const no = compareSide(side, unwrapExpression(other.alternate), equal, env, depth + 1);
  if (test === null || yes == null || no == null) return !meta.absentable && meta.isBoolean ? undefined : null;
  return combine([test, yes, no], (tv, p) => (test.holds(tv, p) ? yes.holds(tv, p) : no.holds(tv, p)));
}

function absenceTested(side: Node, other: Node, env: Env): string | null | undefined {
  if (isAbsentLiteral(other)) return env.readField(side);
  if (side.type === "UnaryExpression" && side.operator === "typeof" && staticString(other) === "undefined") {
    return env.readField(unwrapExpression(side.argument));
  }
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
      const arr = extractAbsentableArray(decl.init, env);
      if (arr !== null && isReadOnlyArrayUsage(body, decl.id)) {
        localFieldArrays.set(decl.id.name, arr);
        continue;
      }
      const formula = parseFormula(decl.init, env);
      if (formula !== null) localFormulas.set(decl.id.name, formula);
    }
  }
  return env;
}

function collectRefineReports(
  node: ESTree.CallExpression,
  property: Node,
  body: Node,
  baseEnv: Env,
  fields: SchemaFields,
  source: SourceCode,
): readonly (readonly [Node, readonly Formula[]])[] {
  const matched = refineFormulas(body, baseEnv)
    .map((allowed) => negate(allowed))
    .filter((rejects) => couplesTagAndAbsence(rejects, fields));
  return matched.length > 0 && !isDiscriminatedOption(node, source) ? [[property, matched]] : [];
}

function refineFormulas(body: Node, baseEnv: Env): Formula[] {
  if (body.type !== "BlockStatement") {
    const whole = parseFormula(body, baseEnv);
    if (whole !== null) return [whole];
    return splitAnd(body).map((part) => parseFormula(part, baseEnv)).filter(isPresent);
  }
  const env = collectLocals(body, baseEnv);
  const statements = body.body.filter((stmt) => stmt.type !== "VariableDeclaration");
  const [only, extra] = statements;
  if (only !== undefined && extra === undefined) {
    const ret = returnedValue(only);
    if (ret !== undefined) return refineFormulas(ret, env);
  }
  const branches: (readonly [Formula, Formula])[] = [];
  for (const statement of statements) {
    const returned = returnedValue(statement);
    const isGuard = returned === undefined && statement.type === "IfStatement" && statement.alternate === null;
    const result = isGuard ? returnedValue(statement.consequent) : returned;
    const test = isGuard ? parseFormula(statement.test, env) : constant(true);
    const outcome = result === undefined ? null : parseFormula(result, env);
    if (test === null || outcome === null) return [];
    branches.push([test, outcome]);
  }
  if (branches.length === 0) return [];
  return [combine(branches.flat(), (tv, p) => branches.find(([test]) => test.holds(tv, p))?.[1].holds(tv, p) ?? false)];
}

function splitAnd(node: Node): Node[] {
  const value = unwrapExpression(node);
  return value.type === "LogicalExpression" && value.operator === "&&" ? [...splitAnd(value.left), ...splitAnd(value.right)] : [value];
}

function collectSuperRefineReports(
  node: ESTree.CallExpression,
  body: ESTree.BlockStatement,
  contextName: string,
  baseEnv: Env,
  fields: SchemaFields,
  source: SourceCode,
): readonly (readonly [Node, readonly Formula[]])[] {
  const env = collectLocals(body, baseEnv);
  const reported: (readonly [Node, readonly Formula[]])[] = [];
  for (const statement of body.body) {
    if (statement.type === "IfStatement" && onlyAddsIssues(statement.consequent, contextName)) {
      const matched = forbiddenClauses(statement.test, env).filter((rejects) => couplesTagAndAbsence(rejects, fields));
      if (matched.length > 0) reported.push([statement.test, matched]);
    }
    if (mayReturnEarly(statement)) break;
  }
  return reported.length > 0 && !isDiscriminatedOption(node, source) ? reported : [];
}

function forbiddenClauses(expr: Node, env: Env): Formula[] {
  const direct = parseFormula(expr, env);
  if (direct !== null) return [direct];
  const value = unwrapExpression(expr);
  if (value.type === "LogicalExpression" && value.operator === "||") {
    return [...forbiddenClauses(value.left, env), ...forbiddenClauses(value.right, env)];
  }
  if (value.type === "LogicalExpression" && value.operator === "&&") {
    const leftFormula = parseFormula(value.left, env);
    if (leftFormula !== null) {
      return splitOr(value.right)
        .map((part) => parseFormula(part, env))
        .filter(isPresent)
        .map((rightFormula) => connect("&&", leftFormula, rightFormula))
        .filter(isPresent);
    }
    const rightFormula = parseFormula(value.right, env);
    if (rightFormula !== null) {
      return splitOr(value.left)
        .map((part) => parseFormula(part, env))
        .filter(isPresent)
        .map((partFormula) => connect("&&", partFormula, rightFormula))
        .filter(isPresent);
    }
  }
  return [];
}

function splitOr(node: Node): Node[] {
  const value = unwrapExpression(node);
  return value.type === "LogicalExpression" && value.operator === "||" ? [...splitOr(value.left), ...splitOr(value.right)] : [value];
}

function couplesTagAndAbsence(rejects: Formula, fields: SchemaFields): boolean {
  if (rejects.tags.size === 0 || rejects.absentables.size === 0) return false;
  const tagEntries = [...rejects.tags.entries()].map(([name, lits]) => [name, tagDomain(name, lits, fields)] as const);
  const absentables = [...rejects.absentables];
  if (tagEntries.length + absentables.length > MAX_FIELDS) return false;

  const tagCombinations = buildTagCombinations(tagEntries);
  const presenceCount = 1 << absentables.length;
  if (tagCombinations === null || tagCombinations.length * presenceCount > MAX_STATES) return false;

  return verifyMutualDependence(rejects, tagCombinations, absentables, presenceCount);
}

function tagDomain(field: string, literals: ReadonlySet<TagLiteral>, fields: SchemaFields): readonly TagValue[] {
  const meta = fields.get(field);
  if (meta?.isBoolean) return [true, false];
  if (meta?.closedDomain != null) {
    const mentioned = meta.closedDomain.filter((item) => literals.has(item));
    const unmentioned = meta.closedDomain.find((item) => !literals.has(item));
    return unmentioned === undefined ? mentioned : [...mentioned, unmentioned];
  }
  return [...literals, OTHER_TAG];
}

function buildTagCombinations(
  tagEntries: readonly (readonly [string, readonly TagValue[]])[],
): readonly Map<string, TagValue>[] | null {
  let combinations: Map<string, TagValue>[] = [new Map<string, TagValue>()];
  for (const [name, domain] of tagEntries) {
    const next: Map<string, TagValue>[] = [];
    for (const current of combinations) {
      for (const val of domain) {
        const copy = new Map<string, TagValue>(current);
        copy.set(name, val);
        next.push(copy);
        if (next.length > MAX_STATES) return null;
      }
    }
    combinations = next;
  }
  return combinations;
}

function verifyMutualDependence(
  rejects: Formula,
  tagCombinations: readonly Map<string, TagValue>[],
  absentables: readonly string[],
  presenceCount: number,
): boolean {
  let rejected = 0;
  let absenceMatters = false;
  const outcomeByPresence = new Array<number>(presenceCount).fill(0);

  for (const tagValuation of tagCombinations) {
    let sawTrue = false;
    let sawFalse = false;
    for (let mask = 0; mask < presenceCount; mask += 1) {
      const present = new Set(absentables.filter((_, idx) => (mask & (1 << idx)) !== 0));
      if (rejects.holds(tagValuation, present)) {
        rejected += 1;
        sawTrue = true;
        outcomeByPresence[mask] = (outcomeByPresence[mask] ?? 0) | 1;
      } else {
        sawFalse = true;
        outcomeByPresence[mask] = (outcomeByPresence[mask] ?? 0) | 2;
      }
    }
    if (sawTrue && sawFalse) absenceMatters = true;
  }

  const total = tagCombinations.length * presenceCount;
  return rejected > 0 && rejected < total && absenceMatters && outcomeByPresence.some((bits) => bits === 3);
}

function formatNames(names: Iterable<string>): string {
  return [...new Set(names)].map((name) => `\`${name}\``).join(", ");
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Model a tag-dependent optional or nullable Zod object field as a discriminated union.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      stateDependentNullable:
        "This refinement ties the presence of {{fields}} to {{tags}}, so the inferred type still allows the states it rejects. Model the variants as a `z.discriminatedUnion` (or `z.union`) so each variant declares only its valid fields.",
    },
  },
  createOnce(context) {
    const report = (node: Node, matched: readonly Formula[]): void => {
      context.report({
        node,
        messageId: "stateDependentNullable",
        data: {
          tags: formatNames(matched.flatMap((f) => [...f.tags.keys()])),
          fields: formatNames(matched.flatMap((f) => [...f.absentables])),
        },
      });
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
        const fields = schemaFields(callee.object, context.sourceCode);
        if (fields === null || ![...fields.values()].some((meta) => meta.absentable)) return;
        const [value, issues] = fn.params;
        const readField = fieldReader(value, fields);
        if (readField === null) return;
        const baseEnv: Env = {
          readField,
          fields,
          source: context.sourceCode,
          localFormulas: new Map(),
          localFieldArrays: new Map(),
        };
        const reports =
          method === "refine"
            ? collectRefineReports(node, callee.property, fn.body, baseEnv, fields, context.sourceCode)
            : issues?.type === "Identifier" && fn.body.type === "BlockStatement"
              ? collectSuperRefineReports(node, fn.body, issues.name, baseEnv, fields, context.sourceCode)
              : [];
        for (const [target, matched] of reports) report(target, matched);
      },
    };
  },
});
