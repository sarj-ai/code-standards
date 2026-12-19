/**
 * @fileoverview _zod-tsrs-cache — Program-scoped batched cache of tsrs type facts shared by Zod typed rules.
 *
 * Scoped to `TsrsProgram` (via `WeakMap`) for program-wide type/symbol facts and `TsrsFile` (via `WeakMap`)
 * for per-file `TsNode -> Type` lookups so `no-erased-zod-literal-union` and `no-zod-parse-typed-object`
 * reuse schema contracts, union members, array/property metadata, and assignability across all files in
 * the same TypeScript program without duplicate IPC.
 */

import type { Signature, Symbol as TsSymbol, Type, TypeReference, UnionType } from "tsrs/sync";

import type { NativeTypes, TsNode } from "../utils/checked-native-source.js";
import type { TsrsFile, TsrsProgram, TsrsRequest } from "../utils/tsrs-services.js";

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
  readonly objectMeta: Map<number, ObjectMeta>;
  readonly numberIndexTypes: Map<number, Type | undefined>;
  readonly typeArguments: Map<number, readonly Type[]>;
  readonly tupleElementFlags: Map<number, readonly number[] | undefined>;
  readonly propertyLookups: Map<string, TsSymbol | undefined>;
  readonly symbolTypes: Map<number, Type | undefined>;
  readonly assignable: Map<string, boolean>;
  readonly pairEdges: Map<string, readonly PairEdge[]>;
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
      objectMeta: new Map(),
      numberIndexTypes: new Map(),
      typeArguments: new Map(),
      tupleElementFlags: new Map(),
      propertyLookups: new Map(),
      symbolTypes: new Map(),
      assignable: new Map(),
      pairEdges: new Map(),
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

  const { file, sync } = native;
  const propResults = file.batch<[TsSymbol | undefined, TsSymbol | undefined, TsSymbol | undefined]>(
    unique.map(({ schema }) =>
      sync.all(schema.getProperty.gen("_zod"), schema.getProperty.gen("_input"), schema.getProperty.gen("_output")) as
        TsrsRequest<[TsSymbol | undefined, TsSymbol | undefined, TsSymbol | undefined]>,
    ),
  );
  const v4Entries: { readonly schema: Type; readonly location: TsNode; readonly internals: TsSymbol }[] = [];
  const pending: ContractSymbols[] = [];
  unique.forEach((entry, i) => {
    const [internals, legacyInput, legacyOutput] = propResults[i] ?? [undefined, undefined, undefined];
    if (internals !== undefined) {
      v4Entries.push({ ...entry, internals });
    } else if (legacyInput !== undefined && legacyOutput !== undefined) {
      pending.push({ schemaId: entry.schema.id, location: entry.location, isV4: false, input: legacyInput, output: legacyOutput });
    } else {
      cache.zodContracts.set(entry.schema.id, EMPTY_CONTRACT);
    }
  });

  if (v4Entries.length > 0) pending.push(...resolveV4ContractSymbols(native, cache, v4Entries));
  if (pending.length > 0) populateContractTypes(native, cache, pending);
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

export function ensureObjectMeta(native: NativeTypes, cache: ZodTypeCache, types: readonly Type[]): void {
  const missing: Type[] = [];
  const seen = new Set<number>();
  for (const type of types) {
    if (!cache.objectMeta.has(type.id) && !seen.has(type.id)) {
      seen.add(type.id);
      missing.push(type);
    }
  }
  if (missing.length === 0) return;
  const { checker, file, sync } = native;
  type RawMeta = [readonly Signature[], readonly Signature[], boolean, boolean, readonly TsSymbol[], IndexInfoList];
  const results = file.batch<RawMeta>(missing.map((type) =>
    sync.all(
      type.getCallSignatures.gen(),
      type.getConstructSignatures.gen(),
      checker.isTupleType.gen(type),
      checker.isArrayType.gen(type),
      type.getProperties.gen(),
      checker.getIndexInfosOfType.gen(type),
    ) as TsrsRequest<RawMeta>,
  ));
  missing.forEach((type, i) => {
    const raw = results[i];
    if (raw === undefined) return;
    const [calls, constructs, isTuple, isArray, properties, indexInfos] = raw;
    cache.isArray.set(type.id, isArray);
    cache.properties.set(type.id, properties);
    cache.objectMeta.set(type.id, {
      callCount: calls.length,
      constructCount: constructs.length,
      isTuple,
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

export function ensurePropertyLookups(
  native: NativeTypes,
  cache: ZodTypeCache,
  lookups: readonly { readonly type: Type; readonly name: string }[],
): void {
  const missing: { readonly key: string; readonly type: Type; readonly name: string }[] = [];
  const seen = new Set<string>();
  for (const { type, name } of lookups) {
    const key = `${String(type.id)}\u0000${name}`;
    if (!cache.propertyLookups.has(key) && !seen.has(key)) {
      seen.add(key);
      missing.push({ key, type, name });
    }
  }
  if (missing.length === 0) return;
  const results = native.file.batch(missing.map(({ type, name }) => type.getProperty.gen(name)));
  missing.forEach((entry, i) => {
    cache.propertyLookups.set(entry.key, results[i]);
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
