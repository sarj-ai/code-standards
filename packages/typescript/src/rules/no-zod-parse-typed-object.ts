/**
 * @fileoverview no-zod-parse-typed-object — keep runtime parsing at unknown-data boundaries.
 *
 * Port of the 18.x `no-zod-parse-typed-object` rule. Typed: it needs
 * tsrs types and strict null checks; without either it reports nothing, as the
 * original returns no visitors without a program. The walk collects parse
 * calls; `Program:exit` asks for their argument types in one request, resolves
 * the signatures of calls with an object argument in another, then runs the
 * original's shape checks on the zod calls left, over tsrs's full checker,
 * batching the type facts each step reads. Type identity (`seen`, the pair and
 * assignability caches) is by tsrs type id.
 */

import type { Node as TsNode } from "tsrs/ast";
import type { Signature, Symbol as TsSymbol, Type } from "tsrs/sync";

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { type NativeTypes, nativeTypes } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { stableValueBinding, typeOnlyReference, writtenMember } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { type TsrsServices, tsrsServices } from "../utils/tsrs-services.js";

import { hasDirective } from "./_import-binding.js";
import { zodFactory } from "./_zod-schema.js";
import {
  cachedIsAssignable,
  cachedPropertyMap,
  cachedUnionMembers,
  ensureAssignable,
  ensureNumberIndexTypes,
  ensureObjectMeta,
  ensureSymbolTypes,
  ensureTupleElementFlags,
  ensureTypeArguments,
  ensureUnions,
  ensureZodContracts,
  getTypesAtLocations,
  type ObjectMeta,
  type ZodParseCandidate,
  zodParseCandidate,
  type ZodTypeCache,
  zodTypeCache,
} from "./_zod-tsrs-cache.js";

const NAME = "no-zod-parse-typed-object";
const DECLARATION_FILE = /\.d\.[cm]?ts$/u;
const PREFETCH_MAX_WAVES = 6;
const PREFETCH_MAX_TYPES = 512;

export type Candidate = ZodParseCandidate;

interface Env {
  readonly native: NativeTypes;
  readonly cache: ZodTypeCache;
  readonly opaque: number;
}

function getUnionMembers(env: Env, type: Type): readonly Type[] {
  if (!type.isUnionType()) return [type];
  let members = env.cache.unionMembers.get(type.id);
  if (members === undefined) {
    ensureUnions(env.native, env.cache, [type]);
    members = env.cache.unionMembers.get(type.id) ?? [];
  }
  return members;
}

function getTypeArguments(env: Env, type: Type): readonly Type[] {
  let args = env.cache.typeArguments.get(type.id);
  if (args === undefined) {
    ensureTypeArguments(env.native, env.cache, [type]);
    args = env.cache.typeArguments.get(type.id) ?? [];
  }
  return args;
}

function getTupleElementFlags(env: Env, type: Type): readonly number[] {
  let flags = env.cache.tupleElementFlags.get(type.id);
  if (flags === undefined) {
    ensureTupleElementFlags(env.native, env.cache, [type]);
    flags = env.cache.tupleElementFlags.get(type.id) ?? [];
  }
  return flags;
}

interface PrefetchEntry {
  readonly type: Type;
  readonly location: TsNode;
}

function resolveKnownValues(
  env: Env,
  assignable: readonly { readonly parse: ObjectParse; readonly inputType: Type; readonly outputType: Type }[],
): { readonly parse: ObjectParse; readonly inputType: Type; readonly outputType: Type }[] {
  const uncached: PrefetchEntry[] = [];
  const seen = new Set<number>();
  for (const { parse } of assignable) {
    if (!env.cache.knownValues.has(parse.actual.id) && !seen.has(parse.actual.id)) {
      seen.add(parse.actual.id);
      uncached.push({ type: parse.actual, location: parse.value });
    }
  }
  if (uncached.length > 0) {
    prefetchTypeGraph(env, uncached, true);
    for (const { type, location } of uncached) {
      env.cache.knownValues.set(type.id, knownValue(env, type, location, new Set()));
    }
  }
  return assignable.filter(({ parse }) => env.cache.knownValues.get(parse.actual.id) === true);
}

function resolveSameShapes(
  env: Env,
  known: readonly { readonly parse: ObjectParse; readonly inputType: Type; readonly outputType: Type }[],
): { readonly parse: ObjectParse; readonly inputType: Type; readonly outputType: Type }[] {
  const uncached: { readonly key: string; readonly inputType: Type; readonly outputType: Type; readonly location: TsNode }[] = [];
  const seen = new Set<string>();
  for (const { parse, inputType, outputType } of known) {
    const key = `${String(inputType.id)}:${String(outputType.id)}`;
    if (!env.cache.sameShapes.has(key) && !seen.has(key)) {
      seen.add(key);
      uncached.push({ key, inputType, outputType, location: parse.receiver });
    }
  }
  if (uncached.length > 0) {
    prefetchTypeGraph(
      env,
      uncached.flatMap(({ inputType, outputType, location }) =>
        inputType.id === outputType.id
          ? [{ type: inputType, location }]
          : [{ type: inputType, location }, { type: outputType, location }],
      ),
      false,
    );
    for (const { key, inputType, outputType, location } of uncached) {
      env.cache.sameShapes.set(key, sameShape(env, inputType, outputType, location));
    }
  }
  return known.filter(({ inputType, outputType }) => env.cache.sameShapes.get(`${String(inputType.id)}:${String(outputType.id)}`) === true);
}

/** Prefetch object metadata, unions, element types and property types in BFS waves to avoid serial IPC. */
function prefetchTypeGraph(env: Env, roots: readonly PrefetchEntry[], rejectConstructable: boolean): void {
  const visited = new Set<number>();
  let frontier: PrefetchEntry[] = [...roots];
  for (let wave = 0; wave < PREFETCH_MAX_WAVES && frontier.length > 0 && visited.size < PREFETCH_MAX_TYPES; wave += 1) {
    const objectEntries = collectWaveObjects(env, frontier, visited);
    if (objectEntries.length === 0) break;
    fetchWaveDetails(env, objectEntries, rejectConstructable);
    frontier = collectNextWave(env, objectEntries, rejectConstructable);
  }
}

function collectWaveObjects(env: Env, frontier: readonly PrefetchEntry[], visited: Set<number>): PrefetchEntry[] {
  const { native, cache, opaque } = env;
  const objectFlag = native.sync.TypeFlags.Object;
  ensureUnions(native, cache, frontier.map(({ type }) => type));
  const objectEntries: PrefetchEntry[] = [];
  for (const { type, location } of frontier) {
    for (const member of cachedUnionMembers(cache, type)) {
      if ((member.flags & opaque) !== 0 || (member.flags & objectFlag) === 0 || visited.has(member.id)) continue;
      visited.add(member.id);
      objectEntries.push({ type: member, location });
      if (visited.size >= PREFETCH_MAX_TYPES) return objectEntries;
    }
  }
  return objectEntries;
}

function isExpandableMeta(meta: ObjectMeta, rejectConstructable: boolean): boolean {
  return meta.callCount === 0 && (!rejectConstructable || meta.constructCount === 0);
}

function isExpandableObjectProps(meta: ObjectMeta, rejectConstructable: boolean): boolean {
  return meta.properties.length <= 128 && (!rejectConstructable || meta.properties.length + meta.indexInfos.length > 0);
}

function fetchWaveDetails(env: Env, objectEntries: readonly PrefetchEntry[], rejectConstructable: boolean): void {
  const { native, cache } = env;
  const methodFlag = native.sync.SymbolFlags.Method;
  ensureObjectMeta(native, cache, objectEntries.map(({ type }) => type));
  const tuples: Type[] = [];
  const arrays: Type[] = [];
  const propRequests: { readonly symbol: TsSymbol; readonly location: TsNode }[] = [];
  for (const { type, location } of objectEntries) {
    const meta = cache.objectMeta.get(type.id);
    if (meta === undefined || !isExpandableMeta(meta, rejectConstructable)) continue;
    if (meta.isTuple) tuples.push(type);
    else if (meta.isArray) arrays.push(type);
    else if (isExpandableObjectProps(meta, rejectConstructable)) {
      appendObjectPropRequests(meta.properties, location, methodFlag, propRequests);
    }
  }
  if (tuples.length > 0) {
    ensureTypeArguments(native, cache, tuples);
    if (!rejectConstructable) ensureTupleElementFlags(native, cache, tuples);
  }
  if (arrays.length > 0) ensureNumberIndexTypes(native, cache, arrays);
  if (propRequests.length > 0) ensureSymbolTypes(native, cache, propRequests);
}

/** Built-in/class instances (Date, URL, Map, etc.) carry dozens of methods and fail on the first one. */
function appendObjectPropRequests(
  properties: readonly TsSymbol[],
  location: TsNode,
  methodFlag: number,
  out: { readonly symbol: TsSymbol; readonly location: TsNode }[],
): void {
  const firstMethod = properties.find((property) => (property.flags & methodFlag) !== 0);
  if (firstMethod !== undefined) {
    out.push({ symbol: firstMethod, location });
    return;
  }
  for (const property of properties) out.push({ symbol: property, location });
}

function collectNextWave(env: Env, objectEntries: readonly PrefetchEntry[], rejectConstructable: boolean): PrefetchEntry[] {
  const nextFrontier: PrefetchEntry[] = [];
  for (const entry of objectEntries) {
    const meta = env.cache.objectMeta.get(entry.type.id);
    if (meta !== undefined && isExpandableMeta(meta, rejectConstructable)) {
      appendNextWaveEntries(env.cache, entry, meta, rejectConstructable, nextFrontier);
    }
  }
  return nextFrontier;
}

function appendNextWaveEntries(
  cache: ZodTypeCache,
  { type, location }: PrefetchEntry,
  meta: ObjectMeta,
  rejectConstructable: boolean,
  out: PrefetchEntry[],
): void {
  if (meta.isTuple) {
    for (const element of cache.typeArguments.get(type.id) ?? []) out.push({ type: element, location });
    return;
  }
  if (meta.isArray) {
    const element = cache.numberIndexTypes.get(type.id);
    if (element !== undefined) out.push({ type: element, location });
    return;
  }
  if (!isExpandableObjectProps(meta, rejectConstructable)) return;
  for (const property of meta.properties) {
    const propType = cache.symbolTypes.get(property.id);
    if (propType !== undefined) out.push({ type: propType, location });
  }
  for (const index of meta.indexInfos) out.push({ type: index.valueType, location });
}

function knownValue(env: Env, type: Type, location: TsNode, seen: Set<number>): boolean {
  const flags = env.native.sync.TypeFlags;
  if ((type.flags & env.opaque) !== 0) return false;
  if (type.isUnionType()) return getUnionMembers(env, type).every((member) => knownValue(env, member, location, seen));
  if ((type.flags & flags.Object) === 0 || seen.has(type.id)) return true;
  if (seen.size >= 128) return false;
  const meta = getObjectMeta(env, type);
  if (meta === undefined || meta.callCount > 0 || meta.constructCount > 0) return false;
  seen.add(type.id);
  if (type.isTupleType()) {
    const elements = getTypeArguments(env, type);
    return elements.length <= 128 && elements.every((element) => knownValue(env, element, location, seen));
  }
  if (meta.isArray) {
    const element = getNumberIndexType(env, type);
    return element !== undefined && knownValue(env, element, location, seen);
  }
  if (meta.properties.length + meta.indexInfos.length === 0 || meta.properties.length > 128) return false;
  ensureSymbolTypes(env.native, env.cache, meta.properties.map((property) => ({ symbol: property, location })));
  return meta.properties.every((property) => {
    const member = env.cache.symbolTypes.get(property.id);
    return member !== undefined && knownValue(env, member, location, seen);
  }) && meta.indexInfos.every((index) => knownValue(env, index.valueType, location, seen));
}

function getObjectMeta(env: Env, type: Type): ObjectMeta | undefined {
  let meta = env.cache.objectMeta.get(type.id);
  if (meta === undefined) {
    ensureObjectMeta(env.native, env.cache, [type]);
    meta = env.cache.objectMeta.get(type.id);
  }
  return meta;
}

function getNumberIndexType(env: Env, type: Type): Type | undefined {
  if (!env.cache.numberIndexTypes.has(type.id)) ensureNumberIndexTypes(env.native, env.cache, [type]);
  return env.cache.numberIndexTypes.get(type.id);
}

/** A parse call whose argument has an object type, with its tsrs nodes. */
interface ObjectParse {
  readonly candidate: Candidate;
  readonly value: TsNode;
  readonly receiver: TsNode;
  readonly actual: Type;
}

function sameShape(env: Env, input: Type, output: Type, location: TsNode): boolean {
  const flags = env.native.sync.TypeFlags;
  const opaque = env.opaque;
  let remaining = 128;
  const pairs = new Map<number, Map<number, boolean>>();

  function compare(left: Type, right: Type): boolean {
    if (((left.flags | right.flags) & opaque) !== 0) return false;
    if (left.isUnionType() || right.isUnionType()) return sameUnion(left, right);
    if ((left.flags & flags.Object) === 0 || (right.flags & flags.Object) === 0) {
      return cachedIsAssignable(env.native, env.cache, left, right) && cachedIsAssignable(env.native, env.cache, right, left);
    }
    return memoizedObjectShape(left, right);
  }

  function sameUnion(left: Type, right: Type): boolean {
    const a = getUnionMembers(env, left).filter((member) => (member.flags & flags.Undefined) === 0);
    const b = getUnionMembers(env, right).filter((member) => (member.flags & flags.Undefined) === 0);
    const limit = [...a, ...b].every((member) => (member.flags & (flags.Object | opaque)) === 0) ? 128 : 16;
    return a.length > 0 && a.length === b.length && a.length <= limit &&
      a.every((member) => identicalPrimitive(member, b) || b.some((other) => compare(member, other))) &&
      b.every((member) => identicalPrimitive(member, a) || a.some((other) => compare(other, member)));
  }

  /** Object pairs are compared once; a pair under comparison counts as matching, so recursive types terminate. */
  function memoizedObjectShape(left: Type, right: Type): boolean {
    const previous = pairs.get(left.id)?.get(right.id);
    if (previous !== undefined) return previous;
    if (remaining-- <= 0) return false;
    ensureObjectMeta(env.native, env.cache, left.id === right.id ? [left] : [left, right]);
    const leftMeta = env.cache.objectMeta.get(left.id);
    const rightMeta = env.cache.objectMeta.get(right.id);
    if (leftMeta === undefined || rightMeta === undefined || leftMeta.callCount > 0 || rightMeta.callCount > 0) return false;
    const matches = pairs.get(left.id) ?? new Map<number, boolean>();
    matches.set(right.id, true);
    pairs.set(left.id, matches);
    const result = sameObjectShape(left, right, leftMeta, rightMeta);
    matches.set(right.id, result);
    return result;
  }

  function identicalPrimitive(member: Type, others: readonly Type[]): boolean {
    return (member.flags & (flags.Object | opaque)) === 0 && others.some((other) => other.id === member.id);
  }

  function sameObjectShape(left: Type, right: Type, leftMeta: ObjectMeta, rightMeta: ObjectMeta): boolean {
    if (leftMeta.isTuple || rightMeta.isTuple) return leftMeta.isTuple && rightMeta.isTuple && sameTuplePositions(left, right);
    if (leftMeta.isArray) return rightMeta.isArray && sameArrayElements(left, right);
    return leftMeta.properties.length === rightMeta.properties.length && leftMeta.properties.length <= 128 &&
      sameProperties(left, right, leftMeta.properties) && sameIndexInfos(left, right, leftMeta, rightMeta);
  }

  function sameArrayElements(left: Type, right: Type): boolean {
    ensureNumberIndexTypes(env.native, env.cache, left.id === right.id ? [left] : [left, right]);
    const a = env.cache.numberIndexTypes.get(left.id);
    const b = env.cache.numberIndexTypes.get(right.id);
    return a !== undefined && b !== undefined && compare(a, b);
  }

  function sameProperties(left: Type, right: Type, properties: readonly TsSymbol[]): boolean {
    if (left.id === right.id) {
      ensureSymbolTypes(env.native, env.cache, properties.map((property) => ({ symbol: property, location })));
      for (const property of properties) {
        const a = env.cache.symbolTypes.get(property.id);
        if (a === undefined || !compare(a, a)) return false;
      }
      return true;
    }
    const rightProps = cachedPropertyMap(env.cache, right);
    const matched: [TsSymbol, TsSymbol][] = [];
    for (const property of properties) {
      const other = rightProps.get(property.name);
      if (other === undefined) break;
      matched.push([property, other]);
    }
    ensureSymbolTypes(
      env.native,
      env.cache,
      matched.flatMap(([property, other]) => [{ symbol: property, location }, { symbol: other, location }]),
    );
    for (const [property, other] of matched) {
      const a = env.cache.symbolTypes.get(property.id);
      const b = env.cache.symbolTypes.get(other.id);
      if (a === undefined || b === undefined || !compare(a, b)) return false;
    }
    return matched.length === properties.length;
  }

  function sameIndexInfos(left: Type, right: Type, leftMeta: ObjectMeta, rightMeta: ObjectMeta): boolean {
    const a = leftMeta.indexInfos;
    const b = rightMeta.indexInfos;
    if (a.length !== b.length) return false;
    if (left.id === right.id) {
      return a.every((index) => compare(index.valueType, index.valueType));
    }
    if (a.length > 0) {
      const keyPairs = a.flatMap((index) => b.flatMap((other) => [
        { source: index.keyType, target: other.keyType },
        { source: other.keyType, target: index.keyType },
      ]));
      ensureAssignable(env.native, env.cache, keyPairs);
    }
    return a.every((index) => b.some((other) =>
      cachedIsAssignable(env.native, env.cache, index.keyType, other.keyType) &&
      cachedIsAssignable(env.native, env.cache, other.keyType, index.keyType) &&
      compare(index.valueType, other.valueType)));
  }

  function sameTuplePositions(left: Type, right: Type): boolean {
    if (!left.isTupleType() || !right.isTupleType()) return false;
    const tupleTypes = left.id === right.id ? [left] : [left, right];
    ensureTypeArguments(env.native, env.cache, tupleTypes);
    ensureTupleElementFlags(env.native, env.cache, tupleTypes);
    const a = getTypeArguments(env, left);
    const b = getTypeArguments(env, right);
    const rightFlags = getTupleElementFlags(env, right);
    return a.length <= 128 && a.length === b.length && getTupleElementFlags(env, left).every((flag, index) => flag === rightFlags[index]) &&
      a.every((element, index) => {
        const other = b[index];
        return other !== undefined && compare(element, other);
      });
  }

  return compare(input, output);
}

function readProperty(node: Node, name: string): ESTree.MemberExpression | null {
  const value = outerExpression(node);
  const member = parentOf(value);
  return member?.type === "MemberExpression" && member.object === value && getPropertyName(member) === name &&
    !writtenMember(member) ? member : null;
}

function readsIssues(node: Node): boolean {
  const error = readProperty(node, "error");
  return error !== null && readProperty(error, "issues") !== null;
}

/** Form validation needs refinement issues even when all input fields already have the right types. */
function onlyReportsIssues(call: ESTree.CallExpression, source: Readonly<SourceCode>): boolean {
  const callee = unwrapExpression(call.callee);
  const method = zodFactory(callee, source) ?? getPropertyName(callee);
  if (method !== "safeParse" && method !== "safeParseAsync" && method !== "spa") return false;
  const parent = parentOf(outerExpression(call));
  if (method !== "safeParse" && parent?.type !== "AwaitExpression") return false;
  const result = outerExpression(parent?.type === "AwaitExpression" ? parent : call);
  if (readsIssues(result)) return true;
  const binding = parentOf(result);
  if (binding?.type !== "VariableDeclarator" || binding.init !== result || binding.id.type !== "Identifier") return false;
  const declaration = parentOf(binding);
  if (declaration?.type !== "VariableDeclaration" || declaration.kind !== "const" ||
    parentOf(declaration)?.type === "ExportNamedDeclaration") return false;
  const variable = findVariable(source.getScope(binding.id), binding.id.name);
  if (variable === null || variable.defs.length !== 1) return false;
  let hasIssues = false;
  return stableValueBinding(variable, (reference) => {
    if (typeOnlyReference(reference) || readProperty(reference.identifier, "success") !== null) return true;
    if (!readsIssues(reference.identifier)) return false;
    hasIssues = true;
    return true;
  }) && hasIssues;
}

function isZodDeclaration(signature: Signature | undefined): boolean {
  const path = signature?.declaration?.path;
  return path !== undefined && DECLARATION_FILE.test(path) && path.replaceAll("\\", "/").includes("/node_modules/zod/");
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Reuse known object contracts instead of parsing them again with Zod.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      typedObject:
        "This object already has a compatible TypeScript contract. Reuse the typed value and make defaults or normalization explicit; reserve Zod parsing for unknown boundary data.",
    },
  },
  createOnce(context) {
    let tsrs: TsrsServices | null = null;
    let candidates: Candidate[] = [];

    function resolve(native: NativeTypes): boolean[] {
      const flags = native.sync.TypeFlags;
      const cache = zodTypeCache(native.file);
      const env: Env = {
        native,
        cache,
        opaque: flags.Any | flags.Unknown | flags.Never | flags.TypeParameter | flags.Conditional | flags.IndexedAccess |
          flags.Intersection | flags.NonPrimitive,
      };
      // Check argument types, Zod schema contracts, assignability, known-value, and same-shape before
      // calling `getResolvedSignature`, so incompatible/transforming adapter parses skip signature IPC.
      const located = candidates.flatMap((candidate) => {
        const value = native.node(unwrapExpression(candidate.argument));
        const receiver = native.node(candidate.schema);
        return value === undefined || receiver === undefined ? [] : [{ candidate, value, receiver }];
      });
      const actuals = located.length === 0 ? [] : getTypesAtLocations(native, cache, located.map(({ value }) => value));
      ensureUnions(native, cache, actuals);
      const objects = located.flatMap((parse, i): ObjectParse[] => {
        const actual = actuals[i];
        if (actual === undefined) return [];
        const members = cachedUnionMembers(cache, actual);
        return members.every((type) => (type.flags & flags.Object) !== 0) ? [{ ...parse, actual }] : [];
      });
      if (objects.length === 0) return candidates.map(() => false);

      const schemas = getTypesAtLocations(native, cache, objects.map(({ receiver }) => receiver));
      const withSchema = objects.flatMap((parse, i) => {
        const schema = schemas[i];
        return schema === undefined ? [] : [{ parse, schema }];
      });
      ensureZodContracts(native, cache, withSchema.map(({ parse, schema }) => ({ schema, location: parse.receiver })));

      const withContracts = withSchema.flatMap(({ parse, schema }) => {
        const contract = cache.zodContracts.get(schema.id);
        return contract?.input !== undefined && contract.output !== undefined
          ? [{ parse, inputType: contract.input, outputType: contract.output }]
          : [];
      });
      if (withContracts.length === 0) return candidates.map(() => false);

      ensureAssignable(
        native,
        cache,
        withContracts.map(({ parse, inputType }) => ({ source: parse.actual, target: inputType })),
      );
      const assignable = withContracts.filter(({ parse, inputType }) =>
        cachedIsAssignable(native, cache, parse.actual, inputType),
      );
      if (assignable.length === 0) return candidates.map(() => false);

      const known = resolveKnownValues(env, assignable);
      if (known.length === 0) return candidates.map(() => false);

      const matching = resolveSameShapes(env, known);
      if (matching.length === 0) return candidates.map(() => false);

      const withCalls = matching.flatMap(({ parse }) => {
        const call = native.node(parse.candidate.node);
        return call === undefined ? [] : [{ candidate: parse.candidate, call }];
      });
      if (withCalls.length === 0) return candidates.map(() => false);

      const signatures = native.file.batch(withCalls.map(({ call }) => native.checker.getResolvedSignature.gen(call)));
      const found = new Set(
        withCalls
          .filter((_, i) => isZodDeclaration(signatures[i]))
          .map(({ candidate }) => candidate),
      );
      return candidates.map((candidate) => found.has(candidate));
    }

    return {
      before() {
        tsrs = null;
        candidates = [];
        const file = { filename: context.filename, cwd: context.cwd };
        const text = context.sourceCode.text;
        // A "use server" module exports Server Actions: their typed parameters are client-controlled input,
        // which require-schema-for-server-action-input asks to parse.
        if ((!text.includes("parse") && !text.includes("Parse") && !text.includes(".spa") && !/["'`]spa["'`]/u.test(text)) || isGeneratedFile(file, text) || isTestFile(file) || isStoryFile(file) ||
          (text.includes("use server") && hasDirective(context.sourceCode.ast, "use server"))) return false;
        tsrs = tsrsServices(context);
        return tsrs !== null;
      },
      CallExpression(node: ESTree.CallExpression) {
        const candidate = zodParseCandidate(node, context.sourceCode);
        if (candidate !== null) candidates.push(candidate);
      },
      "Program:exit"() {
        if (candidates.length === 0 || tsrs === null) return;
        const options = tsrs.compilerOptions;
        if (!(options.strictNullChecks ?? options.strict ?? false)) return;
        const found = tsrs.run((file) => resolve(nativeTypes(file)));
        if (found === null) return;
        candidates.forEach((candidate, i) => {
          if (found[i] === true && !onlyReportsIssues(candidate.node, context.sourceCode)) {
            context.report({ node: candidate.node, messageId: "typedObject" });
          }
        });
      },
    };
  },
});
