/**
 * @fileoverview _zod-tsrs-cache — Program-scoped batched cache of tsrs type facts shared by Zod typed rules.
 *
 * Scoped to `TsrsProgram` (via `WeakMap`) for program-wide type/symbol facts and `TsrsFile` (via `WeakMap`)
 * for per-file `TsNode -> Type` lookups so `no-erased-zod-literal-union` and `no-zod-parse-typed-object`
 * reuse schema contracts, union members, array/property metadata, and assignability across all files in
 * the same TypeScript program without duplicate IPC.
 */

import type { Signature, Symbol as TsSymbol, Type, TypeReference, UnionType } from "tsrs/sync";

import type { ESTree, Node, SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import type { NativeTypes, TsNode } from "../utils/checked-native-source.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import type { TsrsFile, TsrsProgram, TsrsRequest } from "../utils/tsrs-services.js";
import { zodFactory } from "./_zod-schema.js";

const PARSE_METHODS: ReadonlySet<string> = new Set(["parse", "parseAsync", "safeParse", "safeParseAsync", "spa"]);
const STANDALONE_PARSE_FUNCTIONS: ReadonlySet<string> = new Set(["parse", "parseAsync", "safeParse", "safeParseAsync"]);
const NON_ZOD_GLOBALS: ReadonlySet<string> = new Set(["JSON", "Date"]);

export interface ZodParseCandidate {
  readonly node: ESTree.CallExpression;
  readonly schema: Node;
  readonly argument: Node;
}

export type IndexInfoList = ReturnType<NativeTypes["checker"]["getIndexInfosOfType"]>;

export interface ZodContract {
  /** Zod v4 `_zod.output` type, undefined when `_zod` or `_zod.output` is absent. */
  readonly v4Output: Type | undefined;
  /** Effective schema input type (`_zod.input` when `_zod` exists, else legacy `_input`). */
  readonly input: Type | undefined;
  /** Effective schema output type (`_zod.output` when `_zod` exists, else legacy `_output`). */
  readonly output: Type | undefined;
}

export interface ObjectMeta {
  readonly callCount: number;
  readonly constructCount: number;
  readonly isTuple: boolean;
  readonly isArray: boolean;
  readonly properties: readonly TsSymbol[];
  readonly indexInfos: IndexInfoList;
}

export interface RelativeErasure {
  readonly path: string;
  readonly domain: string;
  readonly order: readonly number[];
}

export interface PairEdge {
  readonly isArray: boolean;
  readonly name: string;
  readonly from: Type;
  readonly to: Type;
  readonly propIndex: number;
}

type NumberIndexType = Type & { readonly getNumberIndexType: { gen(): TsrsRequest<Type | undefined> } };
type TupleTargetType = Type & { readonly getTarget: { gen(): TsrsRequest<{ readonly elementFlags: readonly number[] } | undefined> } };

export interface ProgramZodCache {
  readonly unionMembers: Map<number, readonly Type[]>;
  readonly zodContracts: Map<number, ZodContract>;
  readonly isArray: Map<number, boolean>;
  readonly properties: Map<number, readonly TsSymbol[]>;
  readonly propertyMaps: Map<number, ReadonlyMap<string, TsSymbol>>;
  readonly objectMeta: Map<number, ObjectMeta>;
  readonly numberIndexTypes: Map<number, Type | undefined>;
  readonly typeArguments: Map<number, readonly Type[]>;
  readonly tupleElementFlags: Map<number, readonly number[] | undefined>;
  readonly symbolTypes: Map<number, Type | undefined>;
  readonly assignable: Map<string, boolean>;
  readonly pairEdges: Map<string, readonly PairEdge[]>;
  readonly erasureResults: Map<string, readonly RelativeErasure[]>;
  readonly knownValues: Map<number, boolean>;
  readonly sameShapes: Map<string, boolean>;
}

export interface ZodTypeCache extends ProgramZodCache {
  readonly nodeTypes: Map<TsNode, Type | undefined>;
}

const PROGRAM_CACHES = new WeakMap<TsrsProgram, ProgramZodCache>();
const FILE_NODE_TYPES = new WeakMap<TsrsFile, Map<TsNode, Type | undefined>>();

export function zodTypeCache(file: TsrsFile): ZodTypeCache {
  let programCache = PROGRAM_CACHES.get(file.program);
  if (programCache === undefined) {
    programCache = {
      unionMembers: new Map(),
      zodContracts: new Map(),
      isArray: new Map(),
      properties: new Map(),
      propertyMaps: new Map(),
      objectMeta: new Map(),
      numberIndexTypes: new Map(),
      typeArguments: new Map(),
      tupleElementFlags: new Map(),
      symbolTypes: new Map(),
      assignable: new Map(),
      pairEdges: new Map(),
      erasureResults: new Map(),
      knownValues: new Map(),
      sameShapes: new Map(),
    };
    PROGRAM_CACHES.set(file.program, programCache);
  }
  let nodeTypes = FILE_NODE_TYPES.get(file);
  if (nodeTypes === undefined) {
    nodeTypes = new Map();
    FILE_NODE_TYPES.set(file, nodeTypes);
  }
  return { ...programCache, nodeTypes };
}

export function getTypesAtLocations(native: NativeTypes, cache: ZodTypeCache, nodes: readonly TsNode[]): (Type | undefined)[] {
  const missing: TsNode[] = [];
  const seen = new Set<TsNode>();
  for (const node of nodes) {
    if (!cache.nodeTypes.has(node) && !seen.has(node)) {
      seen.add(node);
      missing.push(node);
    }
  }
  if (missing.length > 0) {
    const resolved = native.checker.getTypeAtLocation(missing);
    missing.forEach((node, i) => {
      cache.nodeTypes.set(node, resolved[i]);
    });
  }
  return nodes.map((node) => cache.nodeTypes.get(node));
}

export function ensureUnions(native: NativeTypes, cache: ZodTypeCache, types: readonly (Type | undefined)[]): void {
  const missing: UnionType[] = [];
  const seen = new Set<number>();
  for (const type of types) {
    if (type !== undefined && type.isUnionType() && !cache.unionMembers.has(type.id) && !seen.has(type.id)) {
      seen.add(type.id);
      missing.push(type);
    }
  }
  if (missing.length === 0) return;
  const memberLists = native.file.batch(missing.map((type) => type.getTypes.gen() as TsrsRequest<readonly Type[] | undefined>));
  missing.forEach((type, i) => {
    cache.unionMembers.set(type.id, memberLists[i] ?? []);
  });
}

export function cachedUnionMembers(cache: ZodTypeCache, type: Type): readonly Type[] {
  return type.isUnionType() ? (cache.unionMembers.get(type.id) ?? []) : [type];
}

const EMPTY_CONTRACT: ZodContract = { v4Output: undefined, input: undefined, output: undefined };

interface ContractSymbols {
  readonly schemaId: number;
  readonly location: TsNode;
  readonly isV4: boolean;
  readonly input: TsSymbol | undefined;
  readonly output: TsSymbol | undefined;
}

export function ensureZodContracts(
  native: NativeTypes,
  cache: ZodTypeCache,
  entries: readonly { readonly schema: Type; readonly location: TsNode }[],
): void {
  const unique: { readonly schema: Type; readonly location: TsNode }[] = [];
  const seen = new Set<number>();
  for (const entry of entries) {
    if (!cache.zodContracts.has(entry.schema.id) && !seen.has(entry.schema.id)) {
      seen.add(entry.schema.id);
      unique.push(entry);
    }
  }
  if (unique.length === 0) return;

  const internalsList = native.file.batch(unique.map(({ schema }) => schema.getProperty.gen("_zod")));
  const v4Entries: { readonly schema: Type; readonly location: TsNode; readonly internals: TsSymbol }[] = [];
  const nonV4Entries: { readonly schema: Type; readonly location: TsNode }[] = [];
  unique.forEach((entry, i) => {
    const internals = internalsList[i];
    if (internals !== undefined) v4Entries.push({ ...entry, internals });
    else nonV4Entries.push(entry);
  });

  const pending: ContractSymbols[] = [];
  if (nonV4Entries.length > 0) pending.push(...resolveLegacyContractSymbols(native, cache, nonV4Entries));
  if (v4Entries.length > 0) pending.push(...resolveV4ContractSymbols(native, cache, v4Entries));
  if (pending.length > 0) populateContractTypes(native, cache, pending);
}

function resolveLegacyContractSymbols(
  native: NativeTypes,
  cache: ZodTypeCache,
  nonV4Entries: readonly { readonly schema: Type; readonly location: TsNode }[],
): ContractSymbols[] {
  const { file, sync } = native;
  const legacyResults = file.batch<[TsSymbol | undefined, TsSymbol | undefined]>(
    nonV4Entries.map(({ schema }) =>
      sync.all(schema.getProperty.gen("_input"), schema.getProperty.gen("_output")) as
        TsrsRequest<[TsSymbol | undefined, TsSymbol | undefined]>,
    ),
  );
  const resolved: ContractSymbols[] = [];
  nonV4Entries.forEach((entry, i) => {
    const [legacyInput, legacyOutput] = legacyResults[i] ?? [undefined, undefined];
    if (legacyInput !== undefined && legacyOutput !== undefined) {
      resolved.push({ schemaId: entry.schema.id, location: entry.location, isV4: false, input: legacyInput, output: legacyOutput });
    } else {
      cache.zodContracts.set(entry.schema.id, EMPTY_CONTRACT);
    }
  });
  return resolved;
}

function resolveV4ContractSymbols(
  native: NativeTypes,
  cache: ZodTypeCache,
  v4Entries: readonly { readonly schema: Type; readonly location: TsNode; readonly internals: TsSymbol }[],
): ContractSymbols[] {
  const { checker, file, sync } = native;
  const zodObjects = file.batch(v4Entries.map(({ internals, location }) => checker.getTypeOfSymbolAtLocation.gen(internals, location)));
  const ioSymbols = file.batch<[TsSymbol | undefined, TsSymbol | undefined]>(
    zodObjects.map((zodObject) =>
      sync.all(zodObject.getProperty.gen("input"), zodObject.getProperty.gen("output")) as
        TsrsRequest<[TsSymbol | undefined, TsSymbol | undefined]>,
    ),
  );
  const resolved: ContractSymbols[] = [];
  v4Entries.forEach((entry, i) => {
    const [input, output] = ioSymbols[i] ?? [undefined, undefined];
    if (input === undefined && output === undefined) {
      cache.zodContracts.set(entry.schema.id, EMPTY_CONTRACT);
    } else {
      resolved.push({ schemaId: entry.schema.id, location: entry.location, isV4: true, input, output });
    }
  });
  return resolved;
}

function populateContractTypes(native: NativeTypes, cache: ZodTypeCache, pending: readonly ContractSymbols[]): void {
  const { checker, file } = native;
  const requests: TsrsRequest<Type>[] = [];
  const slices = pending.map((entry) => {
    const inputIdx = entry.input === undefined ? -1 : requests.length;
    if (entry.input !== undefined) requests.push(checker.getTypeOfSymbolAtLocation.gen(entry.input, entry.location));
    const outputIdx = entry.output === undefined ? -1 : requests.length;
    if (entry.output !== undefined) requests.push(checker.getTypeOfSymbolAtLocation.gen(entry.output, entry.location));
    return { schemaId: entry.schemaId, isV4: entry.isV4, inputIdx, outputIdx };
  });
  const resolved = requests.length === 0 ? [] : file.batch(requests);
  for (const slice of slices) {
    const input = slice.inputIdx === -1 ? undefined : resolved[slice.inputIdx];
    const output = slice.outputIdx === -1 ? undefined : resolved[slice.outputIdx];
    cache.zodContracts.set(slice.schemaId, { v4Output: slice.isV4 ? output : undefined, input, output });
  }
}

export function ensureIsArray(native: NativeTypes, cache: ZodTypeCache, types: readonly Type[]): void {
  const missing: Type[] = [];
  const seen = new Set<number>();
  for (const type of types) {
    if (!cache.isArray.has(type.id) && !seen.has(type.id)) {
      seen.add(type.id);
      missing.push(type);
    }
  }
  if (missing.length === 0) return;
  const results = native.file.batch(missing.map((type) => native.checker.isArrayType.gen(type)));
  missing.forEach((type, i) => {
    cache.isArray.set(type.id, results[i] === true);
  });
}

export function ensureProperties(native: NativeTypes, cache: ZodTypeCache, types: readonly Type[]): void {
  const missing: Type[] = [];
  const seen = new Set<number>();
  for (const type of types) {
    if (!cache.properties.has(type.id) && !seen.has(type.id)) {
      seen.add(type.id);
      missing.push(type);
    }
  }
  if (missing.length === 0) return;
  const results = native.file.batch(missing.map((type) => type.getProperties.gen()));
  missing.forEach((type, i) => {
    cache.properties.set(type.id, results[i] ?? []);
  });
}

/** Syntactically primitive expressions can never have `TypeFlags.Object`. */
export function isSyntacticallyPrimitive(node: Node): boolean {
  if (node.type === "Literal") return !("regex" in node);
  return node.type === "TemplateLiteral" || node.type === "UnaryExpression" ||
    node.type === "UpdateExpression" || node.type === "BinaryExpression";
}

export function cachedPropertyMap(cache: ZodTypeCache, type: Type): ReadonlyMap<string, TsSymbol> {
  let map = cache.propertyMaps.get(type.id);
  if (map === undefined) {
    const built = new Map<string, TsSymbol>();
    for (const property of cache.properties.get(type.id) ?? []) {
      built.set(property.name, property);
    }
    cache.propertyMaps.set(type.id, built);
    map = built;
  }
  return map;
}

const EMPTY_INDEX_INFOS: IndexInfoList = [];

export function ensureObjectMeta(native: NativeTypes, cache: ZodTypeCache, types: readonly Type[]): void {
  const sequenceTypes: Type[] = [];
  const regularTypes: Type[] = [];
  const seen = new Set<number>();
  for (const type of types) {
    if (cache.objectMeta.has(type.id) || seen.has(type.id)) continue;
    seen.add(type.id);
    // Tuples and already-known arrays never read `properties` (45+ Array.prototype methods) or `indexInfos`.
    if (type.isTupleType() || cache.isArray.get(type.id) === true) sequenceTypes.push(type);
    else regularTypes.push(type);
  }
  if (sequenceTypes.length > 0) ensureSequenceObjectMeta(native, cache, sequenceTypes);
  if (regularTypes.length > 0) ensureRegularObjectMeta(native, cache, regularTypes);
}

function ensureSequenceObjectMeta(native: NativeTypes, cache: ZodTypeCache, sequenceTypes: readonly Type[]): void {
  const { file, sync } = native;
  type SeqMeta = [readonly Signature[], readonly Signature[]];
  const seqResults = file.batch<SeqMeta>(sequenceTypes.map((type) =>
    sync.all(type.getCallSignatures.gen(), type.getConstructSignatures.gen()) as TsrsRequest<SeqMeta>,
  ));
  sequenceTypes.forEach((type, i) => {
    const raw = seqResults[i];
    if (raw === undefined) return;
    const [calls, constructs] = raw;
    const isTuple = type.isTupleType();
    const isArray = !isTuple && cache.isArray.get(type.id) === true;
    if (isTuple) cache.isArray.set(type.id, false);
    cache.objectMeta.set(type.id, {
      callCount: calls.length,
      constructCount: constructs.length,
      isTuple,
      isArray,
      properties: cache.properties.get(type.id) ?? [],
      indexInfos: EMPTY_INDEX_INFOS,
    });
  });
}

function ensureRegularObjectMeta(native: NativeTypes, cache: ZodTypeCache, regularTypes: readonly Type[]): void {
  const { checker, file, sync } = native;
  type RawMeta = [readonly Signature[], readonly Signature[], boolean, readonly TsSymbol[], IndexInfoList];
  const results = file.batch<RawMeta>(regularTypes.map((type) =>
    sync.all(
      type.getCallSignatures.gen(),
      type.getConstructSignatures.gen(),
      checker.isArrayType.gen(type),
      type.getProperties.gen(),
      checker.getIndexInfosOfType.gen(type),
    ) as TsrsRequest<RawMeta>,
  ));
  regularTypes.forEach((type, i) => {
    const raw = results[i];
    if (raw === undefined) return;
    const [calls, constructs, isArray, properties, indexInfos] = raw;
    cache.isArray.set(type.id, isArray);
    cache.properties.set(type.id, properties);
    cache.objectMeta.set(type.id, {
      callCount: calls.length,
      constructCount: constructs.length,
      isTuple: false,
      isArray,
      properties,
      indexInfos,
    });
  });
}

export function ensureNumberIndexTypes(native: NativeTypes, cache: ZodTypeCache, types: readonly Type[]): void {
  const missing: Type[] = [];
  const seen = new Set<number>();
  for (const type of types) {
    if (!cache.numberIndexTypes.has(type.id) && !seen.has(type.id)) {
      seen.add(type.id);
      missing.push(type);
    }
  }
  if (missing.length === 0) return;
  const results = native.file.batch(missing.map((type) => (type as NumberIndexType).getNumberIndexType.gen()));
  missing.forEach((type, i) => {
    cache.numberIndexTypes.set(type.id, results[i]);
  });
}

export function ensureTypeArguments(native: NativeTypes, cache: ZodTypeCache, types: readonly Type[]): void {
  const missing: Type[] = [];
  const seen = new Set<number>();
  for (const type of types) {
    if (!cache.typeArguments.has(type.id) && !seen.has(type.id)) {
      seen.add(type.id);
      missing.push(type);
    }
  }
  if (missing.length === 0) return;
  const results = native.file.batch(missing.map((type) => native.checker.getTypeArguments.gen(type as TypeReference)));
  missing.forEach((type, i) => {
    cache.typeArguments.set(type.id, results[i] ?? []);
  });
}

export function ensureTupleElementFlags(native: NativeTypes, cache: ZodTypeCache, types: readonly Type[]): void {
  const missing: Type[] = [];
  const seen = new Set<number>();
  for (const type of types) {
    if (!cache.tupleElementFlags.has(type.id) && !seen.has(type.id)) {
      seen.add(type.id);
      missing.push(type);
    }
  }
  if (missing.length === 0) return;
  const results = native.file.batch(missing.map((type) => (type as TupleTargetType).getTarget.gen()));
  missing.forEach((type, i) => {
    cache.tupleElementFlags.set(type.id, results[i]?.elementFlags);
  });
}

export function ensureSymbolTypes(
  native: NativeTypes,
  cache: ZodTypeCache,
  entries: readonly { readonly symbol: TsSymbol; readonly location: TsNode }[],
): void {
  const missing: { readonly symbol: TsSymbol; readonly location: TsNode }[] = [];
  const seen = new Set<number>();
  for (const entry of entries) {
    if (!cache.symbolTypes.has(entry.symbol.id) && !seen.has(entry.symbol.id)) {
      seen.add(entry.symbol.id);
      missing.push(entry);
    }
  }
  if (missing.length === 0) return;
  const results = native.file.batch(
    missing.map(({ symbol, location }) => native.checker.getTypeOfSymbolAtLocation.gen(symbol, location)),
  );
  missing.forEach((entry, i) => {
    cache.symbolTypes.set(entry.symbol.id, results[i]);
  });
}

export function ensureAssignable(
  native: NativeTypes,
  cache: ZodTypeCache,
  pairs: readonly { readonly source: Type; readonly target: Type }[],
): void {
  const missing: { readonly key: string; readonly source: Type; readonly target: Type }[] = [];
  const seen = new Set<string>();
  for (const { source, target } of pairs) {
    if (source.id === target.id) continue;
    const key = `${String(source.id)}:${String(target.id)}`;
    if (!cache.assignable.has(key) && !seen.has(key)) {
      seen.add(key);
      missing.push({ key, source, target });
    }
  }
  if (missing.length === 0) return;
  const results = native.file.batch(
    missing.map(({ source, target }) => native.checker.isTypeAssignableTo.gen(source, target)),
  );
  missing.forEach((entry, i) => {
    cache.assignable.set(entry.key, results[i] === true);
  });
}

export function cachedIsAssignable(native: NativeTypes, cache: ZodTypeCache, source: Type, target: Type): boolean {
  if (source.id === target.id) return true;
  const key = `${String(source.id)}:${String(target.id)}`;
  let answer = cache.assignable.get(key);
  if (answer === undefined) {
    answer = native.checker.isTypeAssignableTo(source, target);
    cache.assignable.set(key, answer);
  }
  return answer;
}

/** Matches `schema.parse(value)` / `schema.spa(value)` and Zod v4 standalone `parse(schema, value)` / `z.parse(schema, value)`. */
export function zodParseCandidate(node: ESTree.CallExpression, sourceCode: SourceCode): ZodParseCandidate | null {
  if (node.optional) return null;
  const callee = unwrapExpression(node.callee);
  const standalone = zodFactory(callee, sourceCode);
  if (standalone !== null && STANDALONE_PARSE_FUNCTIONS.has(standalone)) {
    const [schema, argument] = node.arguments;
    if (schema === undefined || schema.type === "SpreadElement" ||
      argument === undefined || argument.type === "SpreadElement" ||
      isSyntacticallyPrimitive(unwrapExpression(argument))) return null;
    return { node, schema, argument };
  }
  const [argument] = node.arguments;
  if (argument === undefined || argument.type === "SpreadElement" ||
    isSyntacticallyPrimitive(unwrapExpression(argument)) ||
    callee.type !== "MemberExpression" || callee.optional || !PARSE_METHODS.has(getPropertyName(callee) ?? "")) return null;
  const receiver = unwrapExpression(callee.object);
  if (receiver.type === "Identifier" && NON_ZOD_GLOBALS.has(receiver.name) &&
    (findVariable(sourceCode.getScope(receiver), receiver.name)?.defs.length ?? 0) === 0) return null;
  return { node, schema: callee.object, argument };
}
