/**
 * @fileoverview no-unproven-zod-custom — `z.custom<T>(check)` must not claim plain data that `check` does not prove.
 *
 * Zod only runs the callback and returns the raw value as `T`, so an unproven
 * `T` is a type assertion. Typed: the walk collects the calls and
 * `Program:exit` asks tsrs what each check proves (the type of a predicate, or
 * the input type of a schema whose `safeParse(value).success` is returned) and
 * whether that is assignable to `T`. Everything that `z.object` cannot
 * describe, such as functions and class instances, is left alone.
 */

import type { IndexKind, ObjectType, Symbol as TsSymbol, Type, TypeReference } from "tsrs/sync";

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { type NativeTypes, nativeTypes, unionMembers } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer, stableFunctionDeclaration } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { type TsrsServices, tsrsServices } from "../utils/tsrs-services.js";
import { zodFactory } from "./_zod-schema.js";
import { cachedIsAssignable, ensureZodContracts, type ZodParseCandidate, zodParseCandidate, type ZodTypeCache, zodTypeCache } from "./_zod-tsrs-cache.js";
import { inlineCustom, primitiveLiteral } from "./no-invalid-zod-custom-parse.js";

const NAME = "no-unproven-zod-custom";
const MAX_TYPES = 2000;
/** A longer chain of types is left alone: a generic type that keeps growing could overflow the stack before it meets `MAX_TYPES`. */
const MAX_DEPTH = 200;
const MAX_NAMED_FIELDS = 2;
const MAX_HELPERS = 3;

type Parameter = Node & { readonly name: string };
type FunctionNode = ESTree.ArrowFunctionExpression | ESTree.Function;

interface Check {
  /** Functions that return whether the value passes: their type predicates count. */
  readonly guards: readonly Node[];
  /** Schemas whose `safeParse(value).success` the check requires. */
  readonly schemas: readonly Node[];
  /** `null` or `undefined` passes too. */
  readonly nullable: boolean;
}

/** No check, or one that returns a constant. */
const UNCHECKED: Check = { guards: [], schemas: [], nullable: false };

interface Shape {
  /** Some leaf says more than `unknown`, `null` or `undefined`. */
  claims: boolean;
  /** A brand or template literal, which a sound check may prove without TypeScript seeing it. */
  refined: boolean;
}

/** One comparison of two types: the pairs it has met, and how deep it is. */
interface Walk {
  readonly pairs: Map<string, boolean>;
  readonly depth: number;
}

interface Finding {
  readonly messageId: "unproven" | "unprovenParameter";
  readonly fields: string;
}

interface Env {
  readonly native: NativeTypes;
  readonly cache: ZodTypeCache;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Do not give z.custom a plain data type that its check does not prove.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      unproven:
        "TypeScript cannot see a check in `z.custom<{{type}}>` that proves `{{type}}`{{fields}}, yet every value that passes gets that type. Describe the data with `z.object`, or `z.looseObject` to keep unknown keys (or `z.enum`, `z.array`, `z.discriminatedUnion`), and take the type from `z.infer`.",
      unprovenParameter:
        "The caller picks `{{type}}`, and TypeScript cannot see a check in `z.custom<{{type}}>` that proves it. Take the caller's schema as a parameter (`schema: z.ZodType<{{type}}>`) and use that.",
    },
  },
  createOnce(context) {
    let tsrs: TsrsServices | null = null;
    let calls: ESTree.CallExpression[] = [];
    let literalParses = new Set<Node>();

    return {
      before() {
        tsrs = null;
        calls = [];
        literalParses = new Set();
        const text = context.sourceCode.text;
        if (!text.includes("custom") || !text.includes("zod") || isGeneratedFile({ filename: context.filename, cwd: context.cwd }, text)) return false;
        tsrs = tsrsServices(context);
        return tsrs !== null;
      },
      CallExpression(node) {
        // `no-invalid-zod-custom-parse` compares this literal with the primitive type, so the claim is already decided.
        const custom = inlineCustom(node);
        const [value] = node.arguments;
        if (custom !== undefined && value !== undefined && primitiveLiteral(value) !== undefined) literalParses.add(custom);
        if (zodFactory(node.callee, context.sourceCode) === "custom") calls.push(node);
      },
      "Program:exit"() {
        if (calls.length === 0 || tsrs === null) return;
        const findings = tsrs.run((file) => {
          const env = { native: nativeTypes(file), cache: zodTypeCache(file) };
          return calls.map((node) => inspect(env, node, literalParses.has(node), context.sourceCode));
        });
        findings?.forEach((finding, i) => {
          const node = calls[i];
          if (finding === undefined || node === undefined) return;
          // A fake that stands in for a generic client has no schema to take.
          if (finding.messageId === "unprovenParameter" && isTestFile({ filename: context.filename, cwd: context.cwd })) return;
          context.report({ node, messageId: finding.messageId, data: { type: typeText(node, context.sourceCode), fields: finding.fields } });
        });
      },
    };
  },
});

function inspect(env: Env, node: ESTree.CallExpression, literalParse: boolean, source: SourceCode): Finding | undefined {
  const { checker, sync, ...native } = env.native;
  const [argument] = node.arguments;
  const [typeNode] = node.typeArguments?.params ?? [];
  const location = typeNode && native.outerNode(typeNode);
  if (location === undefined || argument?.type === "SpreadElement") return undefined;
  const target = checker.getTypeAtLocation(location);
  const check = argument === undefined ? UNCHECKED : checkOf(argument, source);
  const proofs = proofsOf(env, check);
  if (proofs === undefined || isProven(env, target, proofs, check.nullable)) return undefined;
  const messageId = (target.flags & sync.TypeFlags.TypeParameter) === 0 ? "unproven" : "unprovenParameter";
  const domain = messageId === "unproven" ? target : checker.getBaseConstraintOfType(target);
  if (domain === undefined) return { messageId, fields: "" };
  const leaves = unionMembers(domain).map((member) => leafKind(env.native, member));
  if (leaves.every((leaf) => leaf !== undefined)) {
    // A test such as a regular expression is the documented use for one primitive, so only a missing check or a known proof can fall short.
    const short = check === UNCHECKED ? !literalParse : proofs.length > 0 && !leaves.includes("refined");
    return short && !unionMembers(domain).some((member) => member.isIntersectionType()) ? { messageId, fields: "" } : undefined;
  }
  const shape = plainShape(env.native, domain);
  if (messageId === "unproven") return shape?.claims === true ? dataGap(env, target, proofs, { refined: shape.refined, words: wordsOf(argument, source) }) : undefined;
  return shape && { messageId, fields: "" };
}

function isProven(env: Env, target: Type, proofs: readonly Type[], nullable: boolean): boolean {
  const { Null, Undefined } = env.native.sync.TypeFlags;
  const admitsNull = unionMembers(target).some((member) => (member.flags & (Null | Undefined)) !== 0);
  return (admitsNull || !nullable) && proofs.some((proof) => proves(env, proof, target));
}

function checkOf(argument: Node, source: SourceCode, depth = 0): Check {
  const callback = unwrapExpression(argument);
  const owner = depth > MAX_HELPERS ? undefined : functionOf(callback, source);
  const result = owner === undefined ? undefined : returnedExpression(owner);
  if (result?.type === "Literal") return UNCHECKED;
  const parameter = owner?.params[0];
  const guards: Node[] = [callback];
  const schemas: Node[] = [];
  if (result === undefined || parameter?.type !== "Identifier") return { guards, schemas, nullable: false };
  const rest = afterNullTest(result, parameter, source);
  let nullable = rest !== undefined;
  for (const operand of conjuncts(rest ?? result)) {
    const [tested] = operand.type === "CallExpression" ? operand.arguments : [];
    if (operand.type === "CallExpression" && tested !== undefined && sameBinding(tested, parameter, source)) {
      const helper = checkOf(operand.callee, source, depth + 1);
      guards.push(...helper.guards);
      schemas.push(...helper.schemas);
      nullable ||= helper.nullable;
    }
    const candidate = successfulParse(operand, source);
    if (candidate !== null && sameBinding(candidate.argument, parameter, source)) schemas.push(candidate.schema);
  }
  return { guards, schemas, nullable };
}

/** The parse behind `Schema.safeParse(value).success`, also through a local constant. */
function successfulParse(node: Node, source: SourceCode): ZodParseCandidate | null {
  if (node.type !== "MemberExpression" || getPropertyName(node) !== "success") return null;
  const parse = constantValue(unwrapExpression(node.object), source);
  return parse?.type === "CallExpression" ? zodParseCandidate(parse, source) : null;
}

function functionOf(callback: Node, source: SourceCode): FunctionNode | undefined {
  const declared = callback.type === "Identifier" ? stableFunctionDeclaration(source, callback) : null;
  const owner = declared ?? constantValue(callback, source);
  return owner?.type === "ArrowFunctionExpression" || owner?.type === "FunctionExpression" || owner?.type === "FunctionDeclaration" ? owner : undefined;
}

function constantValue(node: Node, source: SourceCode): Node | undefined {
  if (node.type !== "Identifier") return node;
  const value = stableConstInitializer(source, node)?.value;
  return value === undefined ? undefined : unwrapExpression(value);
}

/** The only result of a function that does nothing but name constants first. */
function returnedExpression({ body }: FunctionNode): Node | undefined {
  if (body?.type !== "BlockStatement") return body === null ? undefined : unwrapExpression(body);
  const last = body.body.find((statement) => statement.type !== "VariableDeclaration");
  return last?.type === "ReturnStatement" && last.argument !== null ? unwrapExpression(last.argument) : undefined;
}

function conjuncts(node: Node): readonly Node[] {
  const value = unwrapExpression(node);
  return value.type === "LogicalExpression" && value.operator === "&&" ? [...conjuncts(value.left), ...conjuncts(value.right)] : [value];
}

/** The rest of `value === null || rest`. */
function afterNullTest(node: Node, parameter: Parameter, source: SourceCode): Node | undefined {
  if (node.type !== "LogicalExpression") return undefined;
  const test = unwrapExpression(node.left);
  return test.type === "BinaryExpression" && test.operator.startsWith("==") && sameBinding(test.left, parameter, source) &&
    ((test.right.type === "Literal" && test.right.value === null) || (test.right.type === "Identifier" && test.right.name === "undefined")) ? node.right : undefined;
}

function sameBinding(node: Node, parameter: Parameter, source: SourceCode): boolean {
  const value = unwrapExpression(node);
  return value.type === "Identifier" && value.name === parameter.name &&
    findVariable(source.getScope(value), value.name)?.defs[0]?.name === parameter;
}

/** What TypeScript knows about a value that passes, or `undefined` when a part of the check has no usable type. */
function proofsOf(env: Env, check: Check): readonly Type[] | undefined {
  const proofs = [...check.guards.map((guard) => predicateTypes(env.native, guard)), ...check.schemas.map((schema) => acceptedTypes(env, schema))];
  // The predicate of the whole callback already joins those of its parts.
  return proofs.every((known) => known !== undefined) ? proofs.slice(0, (proofs[0]?.length ?? 0) > 0 ? 1 : undefined).flat() : undefined;
}

function predicateTypes({ checker, sync, ...native }: NativeTypes, guard: Node): readonly Type[] | undefined {
  const node = native.node(guard);
  const type = node === undefined ? undefined : checker.getTypeAtLocation(node);
  if (type === undefined || (type.flags & sync.TypeFlags.Any) !== 0) return undefined;
  const guards = type.getCallSignatures().flatMap((signature) => {
    const proven = checker.getTypePredicateOfSignature(signature)?.type;
    return proven === undefined ? [] : [{ type: proven, generic: signature.getTypeParameters().length > 0 }];
  });
  return guards.some(({ generic }) => generic) ? undefined : guards.map((known) => known.type);
}

function acceptedTypes({ native, cache }: Env, schema: Node): readonly Type[] | undefined {
  const { Any, Unknown } = native.sync.TypeFlags;
  const location = native.node(schema);
  const type = location === undefined ? undefined : native.checker.getTypeAtLocation(location);
  if (location === undefined || type === undefined || (type.flags & Any) !== 0) return undefined;
  ensureZodContracts(native, cache, [{ schema: type, location }]);
  const { input, output } = cache.zodContracts.get(type.id) ?? {};
  // `z.ZodType<Draft>` leaves the input unknown, so only its output says what it accepts.
  const accepted = input !== undefined && (input.flags & Unknown) !== 0 ? output : input;
  return accepted === undefined ? [] : [accepted];
}

/** Whether every claim of `target` follows from `source`. Unlike assignability, `any` and a field that `source` leaves out prove nothing. */
function proves(env: Env, source: Type, target: Type, { pairs, depth }: Walk = { pairs: new Map(), depth: 0 }): boolean {
  const { native } = env;
  const { Any, Unknown, NonPrimitive } = native.sync.TypeFlags;
  if ((target.flags & Unknown) !== 0 || source.id === target.id) return true;
  if ((source.flags & (Any | NonPrimitive)) !== 0) return false;
  const key = `${String(source.id)}:${String(target.id)}`;
  const known = pairs.get(key) ?? (pairs.size > MAX_TYPES || depth > MAX_DEPTH ? true : undefined);
  if (known !== undefined) return known;
  // A recursive type meets its own pair again, which holds unless something else fails.
  pairs.set(key, true);
  const result = provesParts(env, source, target, { pairs, depth: depth + 1 });
  pairs.set(key, result);
  return result;
}

function provesParts(env: Env, source: Type, target: Type, walk: Walk): boolean {
  const { native, cache } = env;
  const { Object: ObjectFlag, Intersection } = native.sync.TypeFlags;
  if (source.isUnionType()) return source.getTypes().every((member) => proves(env, member, target, walk));
  const assignable = cachedIsAssignable(native, cache, source, target);
  const [given, wanted] = indexTypes(native, native.sync.IndexKind.Number, source, target);
  if (target.isUnionType()) {
    // One object can cover a discriminated union that no single member accepts.
    return target.getTypes().some((member) => proves(env, source, member, walk)) || (assignable && given === undefined &&
      target.getProperties().every((property) => provesField(env, source, property, walk)));
  }
  if ([source, target].some((type) => (type.flags & (ObjectFlag | Intersection)) === 0)) return assignable;
  if (given !== undefined && wanted !== undefined) return (assignable || !target.isTupleType()) && proves(env, given, wanted, walk);
  const [value, wantedValue] = indexTypes(native, native.sync.IndexKind.String, source, target);
  if (wantedValue !== undefined && !(value === undefined ? assignable : proves(env, value, wantedValue, walk))) return false;
  return target.getProperties().every((property) => provesField(env, source, property, walk));
}

function indexTypes({ checker }: NativeTypes, kind: IndexKind, ...types: readonly Type[]): readonly (Type | undefined)[] {
  return types.map((type) => checker.getIndexInfoOfType(type, kind)?.valueType);
}

function provesField(env: Env, source: Type, property: TsSymbol, walk?: Walk): boolean {
  const { checker, sync } = env.native;
  const { Unknown, Undefined, Never } = sync.TypeFlags;
  const wanted = checker.getTypeOfSymbol(property);
  if ((wanted.flags & (Unknown | Undefined)) !== 0) return true;
  const own = source.getProperty(property.name);
  const optional = (property.flags & sync.SymbolFlags.Optional) !== 0;
  const rest = optional ? checker.getIndexInfoOfType(source, sync.IndexKind.String)?.valueType : undefined;
  const given = own === undefined ? rest : checker.getTypeOfSymbol(own);
  // The input of `z.object({})` is `Record<string, never>`.
  return given !== undefined && (given.flags & Never) === 0 && proves(env, given, wanted, walk);
}

function dataGap(env: Env, target: Type, proofs: readonly Type[], { refined, words }: { readonly refined: boolean; readonly words: ReadonlySet<string> }): Finding | undefined {
  if (testsVersion(env.native, target, proofs, words)) return undefined;
  const fields = unprovenFields(env, target, proofs);
  // TypeScript cannot join several proofs, nor see that a test covers a brand or a template.
  if (proofs.length > (refined ? 0 : 1) && fields?.some(({ absent }) => absent) !== true) return undefined;
  const named = (fields ?? []).filter(({ name }) => !words.has(name)).slice(0, MAX_NAMED_FIELDS).map(({ name }) => `\`${name}\``);
  return { messageId: "unproven", fields: named.length === 0 ? "" : `, for example ${named.join(" or ")}` };
}

function wordsOf(argument: Node | undefined, source: SourceCode): ReadonlySet<string> {
  return new Set(argument === undefined ? [] : source.getText(functionOf(unwrapExpression(argument), source) ?? argument).match(/[\w$]+/gu));
}

/** The app's own saved state: its version decides whether to keep it, and a full schema would replace it with a fresh state. */
function testsVersion({ checker, sync }: NativeTypes, target: Type, proofs: readonly Type[], words: ReadonlySet<string>): boolean {
  const { StringLiteral, NumberLiteral } = sync.TypeFlags;
  return unionMembers(target).some((member) => member.getProperty("version") !== undefined) &&
    (words.has("version") || proofs.some((proof) => {
      const version = proof.getProperty("version");
      return version !== undefined && (checker.getTypeOfSymbol(version).flags & (StringLiteral | NumberLiteral)) !== 0;
    }));
}

/** The claims of plain data that `z.object` and its siblings can describe; `undefined` for anything else. */
function plainShape(native: NativeTypes, type: Type, shape: Shape = { claims: false, refined: false }, seen = new Set<number>(), depth = 0): Shape | undefined {
  if (seen.has(type.id)) return shape;
  seen.add(type.id);
  const { Null, Undefined, Unknown, NonPrimitive } = native.sync.TypeFlags;
  const leaf = type.isUnionType() ? undefined : leafKind(native, type);
  shape.refined ||= leaf === "refined";
  shape.claims ||= leaf !== undefined && (type.flags & (Null | Undefined)) === 0;
  if (leaf !== undefined || (type.flags & (Unknown | NonPrimitive)) !== 0) return shape;
  const parts = seen.size > MAX_TYPES || depth > MAX_DEPTH ? undefined : partsOf(native, type);
  return parts?.every((part) => plainShape(native, part, shape, seen, depth + 1) !== undefined) === true ? shape : undefined;
}

/** The types one level below, or `undefined` when `type` is not plain data. */
function partsOf(native: NativeTypes, type: Type): readonly Type[] | undefined {
  const { checker, file, sync } = native;
  if (type.isUnionType()) return type.getTypes();
  if (type.isTupleType() || checker.isArrayType(type)) return checker.getTypeArguments(type as TypeReference);
  const owners = type.isIntersectionType() ? type.getTypes() : [type];
  // The symbol of a mapped type such as `Pick` or `z.infer` is the helper's; its properties lead back to the data.
  const own = owners.every((owner) => (owner.flags & sync.TypeFlags.Object) !== 0 &&
    (((owner as ObjectType).objectFlags & sync.ObjectFlags.Mapped) !== 0 || !foreign(native, owner.getSymbol())));
  if (!own || type.getCallSignatures().length > 0) return undefined;
  const properties = type.getProperties();
  // A field with a unique symbol as its key is a brand.
  if (properties.some((property) => property.name.startsWith("__@") || foreign(native, property))) return undefined;
  return [...file.batch(properties.map((property) => checker.getTypeOfSymbol.gen(property))), ...checker.getIndexInfosOfType(type).map((info) => info.valueType)];
}

/** A leaf that JSON-like data can hold: `scalar`, or `refined` for a branded primitive or a template literal. */
function leafKind({ sync }: NativeTypes, type: Type): "scalar" | "refined" | undefined {
  const flags = sync.TypeFlags;
  if ((type.flags & flags.TemplateLiteral) !== 0) return "refined";
  const scalar = flags.StringLike | flags.NumberLike | flags.BigIntLike | flags.BooleanLike | flags.ESSymbolLike | flags.Null | flags.Undefined;
  if ((type.flags & scalar) !== 0) return "scalar";
  return type.isIntersectionType() && type.getTypes().some((part) => (part.flags & scalar) !== 0) ? "refined" : undefined;
}

/** A class, or a declaration of an installed package or the TypeScript library. */
function foreign({ sync }: NativeTypes, symbol: TsSymbol | undefined): boolean {
  return symbol !== undefined && ((symbol.flags & sync.SymbolFlags.Class) !== 0 ||
    symbol.declarations.some(({ path }) => path.replaceAll("\\", "/").includes("/node_modules/")));
}

/** The fields of a single object type that no proof covers. */
function unprovenFields(
  env: Env, target: Type, proofs: readonly Type[],
): readonly { readonly name: string; readonly absent: boolean }[] | undefined {
  const { checker, sync } = env.native;
  const { Any, Unknown, Null, Undefined } = sync.TypeFlags;
  const [object, ...others] = unionMembers(target).filter((member) => (member.flags & (Null | Undefined)) === 0);
  if (object === undefined || others.length > 0 || object.isTupleType() || checker.isArrayType(object)) return undefined;
  return object.getProperties().filter((property) => !proofs.some((proof) => provesField(env, proof, property))).map((property) => {
    const given = proofs.flatMap((proof) => proof.getProperty(property.name) ?? []).map((symbol) => checker.getTypeOfSymbol(symbol));
    return { name: property.name, absent: given.every((type) => (type.flags & (Any | Unknown)) !== 0) };
  });
}

function typeText(node: ESTree.CallExpression, source: SourceCode): string {
  const [typeNode] = node.typeArguments?.params ?? [];
  return typeNode === undefined ? "" : source.getText(typeNode).replaceAll(/\s+/gu, " ");
}
