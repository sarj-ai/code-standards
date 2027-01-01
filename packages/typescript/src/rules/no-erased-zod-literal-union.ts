/**
 * @fileoverview no-erased-zod-literal-union — keep a closed string domain when a Zod schema decodes a typed value.
 *
 * Typed: a parse call's argument type is compared with the schema's output type, property by
 * property through objects and arrays. A plain `string` output where the argument already holds
 * a union of string literals erases a domain the producer declared (usually a generated client).
 * An open domain (`z.union([Known, z.string().brand<"UnknownValue">()])`) decodes to the known literals plus a
 * branded string, so its output is a union rather than plain `string` and is not reported.
 */

import type { Symbol as TsSymbol, Type } from "tsrs/sync";

import { defineRule, type ESTree } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { type NativeTypes, nativeTypes, type TsNode } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { type TsrsServices, tsrsServices } from "../utils/tsrs-services.js";
import {
  cachedPropertyMap,
  cachedUnionMembers,
  ensureIsArray,
  ensureNumberIndexTypes,
  ensureProperties,
  ensureSymbolTypes,
  ensureUnions,
  ensureZodContracts,
  getTypesAtLocations,
  type RelativeErasure,
  type PairEdge,
  type ZodParseCandidate,
  zodParseCandidate,
  type ZodTypeCache,
  zodTypeCache,
} from "./_zod-tsrs-cache.js";

const NAME = "no-erased-zod-literal-union";
const MAX_DEPTH = 6;
const MAX_PROPERTIES = 128;
const MAX_VARIANTS = 32;

interface Erasure {
  readonly candidate: ZodParseCandidate;
  readonly path: string;
  readonly domain: string;
}

interface RootEntry {
  readonly candidate: ZodParseCandidate;
  readonly location: TsNode;
  readonly from: Type;
  readonly to: Type;
  readonly pairKey: string;
}

interface FrontierItem {
  readonly pairKey: string;
  readonly location: TsNode;
  readonly from: Type;
  readonly to: Type;
  readonly path: string;
  readonly order: readonly number[];
  readonly ancestors: ReadonlySet<string>;
  /** Pairs found inside themselves, shared by the whole walk of one root. */
  readonly recursive: Set<string>;
}

interface ObjectPair {
  readonly item: FrontierItem;
  readonly origin: Type;
  readonly target: Type;
}

interface VariantPair {
  readonly item: FrontierItem;
  readonly origins: readonly Type[];
  readonly targets: readonly Type[];
}

function resolve(native: NativeTypes, candidates: readonly ZodParseCandidate[]): Erasure[] {
  const cache = zodTypeCache(native.file);
  const roots = initialRoots(native, cache, candidates);
  if (roots.length === 0) return [];

  const uncachedByPair = new Map<string, RelativeErasure[]>();
  let frontier: FrontierItem[] = [];
  for (const root of roots) {
    if (cache.erasureResults.has(root.pairKey) || uncachedByPair.has(root.pairKey)) continue;
    uncachedByPair.set(root.pairKey, []);
    frontier.push({
      pairKey: root.pairKey,
      location: root.location,
      from: root.from,
      to: root.to,
      path: "",
      order: [],
      ancestors: new Set(),
      recursive: new Set(),
    });
  }

  for (let depth = 0; depth <= MAX_DEPTH && frontier.length > 0; depth += 1) {
    ensureUnions(native, cache, frontier.flatMap((item) => [item.from, item.to]));
    const objectPairs = collectObjectPairs(native, cache, frontier, depth, uncachedByPair);
    if (objectPairs.length === 0) break;
    frontier = expandObjectPairs(native, cache, objectPairs);
  }
  for (const [pairKey, relativeErasures] of uncachedByPair) {
    relativeErasures.sort(compareOrder);
    cache.erasureResults.set(pairKey, relativeErasures);
  }

  const erasures: Erasure[] = [];
  for (const root of roots) {
    for (const { path, domain } of cache.erasureResults.get(root.pairKey) ?? []) {
      erasures.push({ candidate: root.candidate, path, domain });
    }
  }
  return erasures;
}

function initialRoots(native: NativeTypes, cache: ZodTypeCache, candidates: readonly ZodParseCandidate[]): RootEntry[] {
  const located = candidates.flatMap((candidate) => {
    const value = native.outerNode(unwrapExpression(candidate.argument));
    const receiver = native.outerNode(candidate.schema);
    return value === undefined || receiver === undefined ? [] : [{ candidate, value, receiver }];
  });
  if (located.length === 0) return [];

  // At depth 0 (empty path), only a non-nullish object argument can descend into object/array properties.
  // Checking argument types first skips all schema._zod.output IPC queries for unknown/any/primitive inputs.
  const sources = getTypesAtLocations(native, cache, located.map(({ value }) => value));
  ensureUnions(native, cache, sources);
  const withObjectSource = located.flatMap((entry, i) => {
    const source = sources[i];
    if (source === undefined) return [];
    const origin = presentType(native, cache, source);
    return origin !== undefined && isObjectType(native, origin) ? [{ ...entry, source }] : [];
  });
  if (withObjectSource.length === 0) return [];

  const schemas = getTypesAtLocations(native, cache, withObjectSource.map(({ receiver }) => receiver));
  const withSchema = withObjectSource.flatMap((entry, i) => {
    const schema = schemas[i];
    return schema === undefined ? [] : [{ ...entry, schema }];
  });
  if (withSchema.length === 0) return [];

  ensureZodContracts(native, cache, withSchema.map(({ schema, receiver }) => ({ schema, location: receiver })));
  const roots: RootEntry[] = [];
  for (const { candidate, receiver, source, schema } of withSchema) {
    const output = cache.zodContracts.get(schema.id)?.v4Output;
    if (output !== undefined && source.id !== output.id) {
      roots.push({
        candidate,
        location: receiver,
        from: source,
        to: output,
        pairKey: `${String(source.id)}:${String(output.id)}`,
      });
    }
  }
  return roots;
}

function collectObjectPairs(
  native: NativeTypes,
  cache: ZodTypeCache,
  frontier: readonly FrontierItem[],
  depth: number,
  uncachedByPair: Map<string, RelativeErasure[]>,
): ObjectPair[] {
  const flags = native.sync.TypeFlags;
  const objectPairs: ObjectPair[] = [];
  const variantPairs: VariantPair[] = [];
  for (const item of frontier) {
    if (item.from.id === item.to.id) continue;
    const targets = presentMembers(native, cache, item.to);
    const [target] = targets;
    if (target === undefined) continue;
    if (targets.length === 1 && target.flags === flags.String) {
      recordErasure(native, cache, item, uncachedByPair);
      continue;
    }
    if (depth === MAX_DEPTH) continue;
    const origins = presentMembers(native, cache, item.from);
    const [origin] = origins;
    if (origin === undefined || !areObjectVariants(native, origins) || !areObjectVariants(native, targets)) continue;
    if (origins.length > 1 || targets.length > 1) variantPairs.push({ item, origins, targets });
    else if (origin.id !== target.id) objectPairs.push({ item, origin, target });
  }
  return variantPairs.length === 0 ? objectPairs : [...objectPairs, ...matchVariants(native, cache, variantPairs)];
}

function areObjectVariants(native: NativeTypes, members: readonly Type[]): boolean {
  return members.length <= MAX_VARIANTS && members.every((member) => isObjectType(native, member));
}

function isObjectType(native: NativeTypes, type: Type): boolean {
  const parts = type.isIntersectionType() ? type.getTypes() : [type];
  return parts.every((part) => (part.flags & native.sync.TypeFlags.Object) !== 0);
}

function recordErasure(
  native: NativeTypes,
  cache: ZodTypeCache,
  item: FrontierItem,
  uncachedByPair: Map<string, RelativeErasure[]>,
): void {
  const domain = closedDomain(native, cache, item.from);
  if (domain === null || item.path === "") return;
  uncachedByPair.get(item.pairKey)?.push({
    order: item.order,
    path: item.path,
    domain: domain.map((value) => JSON.stringify(value)).join(" | "),
  });
}

function matchVariants(native: NativeTypes, cache: ZodTypeCache, pairs: readonly VariantPair[]): ObjectPair[] {
  ensureProperties(native, cache, pairs.flatMap(({ origins, targets }) => [...origins, ...targets]));
  const shared = pairs.map((pair) => {
    const maps = [...pair.origins, ...pair.targets].map((type) => cachedPropertyMap(cache, type));
    return { ...pair, maps, names: [...(maps[0]?.keys() ?? [])].filter((name) => maps.every((map) => map.has(name))) };
  });
  const symbols = shared.flatMap(({ item, maps, names }) =>
    names.flatMap((name) => maps.flatMap((map) => {
      const symbol = map.get(name);
      return symbol === undefined ? [] : [{ symbol, location: item.location }];
    })),
  );
  ensureSymbolTypes(native, cache, symbols);
  ensureUnions(native, cache, symbols.map(({ symbol }) => cache.symbolTypes.get(symbol.id)));

  const tag = (type: Type, name: string): ReadonlySet<unknown> | null => {
    const symbol = cachedPropertyMap(cache, type).get(name);
    const property = symbol === undefined ? undefined : cache.symbolTypes.get(symbol.id);
    const members = property === undefined ? [] : cachedUnionMembers(cache, property);
    return members.length > 0 && members.every((member) => member.isStringLiteralType())
      ? new Set(members.map((member) => member.value))
      : null;
  };
  return shared.flatMap(({ item, origins, targets, names }) =>
    targets.flatMap((target) => {
      const matches = origins.filter((origin) => names.every((name) => {
        const left = tag(origin, name);
        const right = tag(target, name);
        return left === null || right === null || !left.isDisjointFrom(right);
      }));
      const [origin] = matches;
      return matches.length === 1 && origin !== undefined && origin.id !== target.id ? [{ item, origin, target }] : [];
    }),
  );
}

function presentType(native: NativeTypes, cache: ZodTypeCache, type: Type): Type | undefined {
  const members = presentMembers(native, cache, type);
  return members.length === 1 ? members[0] : undefined;
}

function closedDomain(native: NativeTypes, cache: ZodTypeCache, type: Type): readonly string[] | null {
  const members = presentMembers(native, cache, type);
  if (members.length < 2 || !members.every((member) => member.isStringLiteralType())) return null;
  return members.map((member) => String(member.value)).toSorted();
}

function presentMembers(native: NativeTypes, cache: ZodTypeCache, type: Type): readonly Type[] {
  const flags = native.sync.TypeFlags;
  const members = cachedUnionMembers(cache, type);
  return members.filter((member) => (member.flags & (flags.Null | flags.Undefined)) === 0);
}

function expandObjectPairs(
  native: NativeTypes,
  cache: ZodTypeCache,
  objectPairs: readonly ObjectPair[],
): FrontierItem[] {
  const missingPairs = new Map<string, { readonly origin: Type; readonly target: Type; readonly location: TsNode }>();
  for (const pair of objectPairs) {
    const key = `${String(pair.origin.id)}:${String(pair.target.id)}`;
    if (!cache.pairEdges.has(key) && !missingPairs.has(key)) {
      missingPairs.set(key, { origin: pair.origin, target: pair.target, location: pair.item.location });
    }
  }
  if (missingPairs.size > 0) populatePairEdges(native, cache, missingPairs);

  const next: FrontierItem[] = [];
  for (const pair of objectPairs) {
    const edges = cache.pairEdges.get(`${String(pair.origin.id)}:${String(pair.target.id)}`) ?? [];
    const ancestors = new Set(pair.item.ancestors).add(`${String(pair.item.from.id)}:${String(pair.item.to.id)}`);
    for (const edge of edges) {
      // A pair inside itself is a recursive type, whose fields the outer pair already reports.
      const key = `${String(edge.from.id)}:${String(edge.to.id)}`;
      if (ancestors.has(key)) pair.item.recursive.add(key);
      if (pair.item.recursive.has(key)) continue;
      next.push({
        pairKey: pair.item.pairKey,
        location: pair.item.location,
        from: edge.from,
        to: edge.to,
        path: edgePath(pair.item.path, edge),
        order: [...pair.item.order, edge.propIndex],
        ancestors,
        recursive: pair.item.recursive,
      });
    }
  }
  return next;
}

function edgePath(parent: string, edge: PairEdge): string {
  if (edge.isArray) return `${parent}[]`;
  return parent === "" ? edge.name : `${parent}.${edge.name}`;
}

interface MissingPairEntry {
  readonly key: string;
  readonly origin: Type;
  readonly target: Type;
  readonly location: TsNode;
}

function populatePairEdges(
  native: NativeTypes,
  cache: ZodTypeCache,
  missingPairs: ReadonlyMap<string, { readonly origin: Type; readonly target: Type; readonly location: TsNode }>,
): void {
  const allTypes: Type[] = [];
  for (const { origin, target } of missingPairs.values()) allTypes.push(origin, target);
  ensureIsArray(native, cache, allTypes);

  const arrayEntries: MissingPairEntry[] = [];
  const nonArrayPairs: MissingPairEntry[] = [];
  for (const [key, entry] of missingPairs) {
    const isTargetArray = cache.isArray.get(entry.target.id) === true;
    if (isTargetArray) {
      if (cache.isArray.get(entry.origin.id) === true) arrayEntries.push({ key, ...entry });
      else cache.pairEdges.set(key, []);
    } else {
      nonArrayPairs.push({ key, ...entry });
    }
  }

  if (arrayEntries.length > 0) populateArrayPairEdges(native, cache, arrayEntries);
  if (nonArrayPairs.length > 0) populatePropertyPairEdges(native, cache, nonArrayPairs);
}

function populateArrayPairEdges(
  native: NativeTypes,
  cache: ZodTypeCache,
  arrayEntries: readonly MissingPairEntry[],
): void {
  ensureNumberIndexTypes(native, cache, arrayEntries.flatMap(({ origin, target }) => [origin, target]));
  for (const { key, origin, target } of arrayEntries) {
    const sourceElement = cache.numberIndexTypes.get(origin.id);
    const targetElement = cache.numberIndexTypes.get(target.id);
    cache.pairEdges.set(
      key,
      sourceElement !== undefined && targetElement !== undefined && sourceElement.id !== targetElement.id
        ? [{ isArray: true, name: "", from: sourceElement, to: targetElement, propIndex: 0 }]
        : [],
    );
  }
}

function populatePropertyPairEdges(
  native: NativeTypes,
  cache: ZodTypeCache,
  nonArrayPairs: readonly MissingPairEntry[],
): void {
  ensureProperties(native, cache, nonArrayPairs.flatMap(({ origin, target }) => [origin, target]));
  const propEntries: { readonly key: string; readonly origin: Type; readonly location: TsNode; readonly properties: readonly TsSymbol[] }[] = [];
  for (const { key, origin, target, location } of nonArrayPairs) {
    const properties = cache.properties.get(target.id) ?? [];
    if (properties.length === 0 || properties.length > MAX_PROPERTIES) {
      cache.pairEdges.set(key, []);
    } else {
      propEntries.push({ key, origin, location, properties });
    }
  }
  if (propEntries.length === 0) return;

  ensureSymbolTypes(
    native,
    cache,
    propEntries.flatMap(({ origin, location, properties }) => {
      const originProps = cachedPropertyMap(cache, origin);
      return properties.flatMap((property) => {
        const counterpart = originProps.get(property.name);
        return counterpart !== undefined && counterpart.id !== property.id
          ? [{ symbol: counterpart, location }, { symbol: property, location }]
          : [];
      });
    }),
  );

  for (const { key, origin, properties } of propEntries) {
    cache.pairEdges.set(key, buildPropertyEdges(cache, origin, properties));
  }
}

function buildPropertyEdges(cache: ZodTypeCache, origin: Type, properties: readonly TsSymbol[]): PairEdge[] {
  const originProps = cachedPropertyMap(cache, origin);
  const edges: PairEdge[] = [];
  properties.forEach((property, propIndex) => {
    const counterpart = originProps.get(property.name);
    if (counterpart === undefined || counterpart.id === property.id) return;
    const fromType = cache.symbolTypes.get(counterpart.id);
    const toType = cache.symbolTypes.get(property.id);
    if (fromType !== undefined && toType !== undefined && fromType.id !== toType.id) {
      edges.push({ isArray: false, name: property.name, from: fromType, to: toType, propIndex });
    }
  });
  return edges;
}

function compareOrder(left: RelativeErasure, right: RelativeErasure): number {
  const len = Math.min(left.order.length, right.order.length);
  for (let i = 0; i < len; i += 1) {
    const diff = (left.order[i] ?? 0) - (right.order[i] ?? 0);
    if (diff !== 0) return diff;
  }
  return left.order.length - right.order.length;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Keep a closed string domain when a Zod schema decodes an already-typed value.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      erased:
        "`{{path}}` is decoded as a plain string, but the parsed value already declares the closed domain {{domain}}. Use the matching enum or literal schema so the decoded type keeps that domain; for a deliberately open domain, union that schema with a branded string.",
    },
  },
  createOnce(context) {
    let tsrs: TsrsServices | null = null;
    let candidates: ZodParseCandidate[] = [];

    return {
      before() {
        tsrs = null;
        candidates = [];
        const file = { filename: context.filename, cwd: context.cwd };
        const text = context.sourceCode.text;
        if ((!text.includes("parse") && !text.includes("Parse") && !text.includes(".spa") && !text.includes("[\"spa\"]")) || isGeneratedFile(file, text) || isTestFile(file) || isStoryFile(file)) return false;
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
        const erasures = tsrs.run((file) => resolve(nativeTypes(file), candidates));
        if (erasures === null) return;
        const seen = new Set<string>();
        for (const { candidate, path, domain } of erasures) {
          const key = `${context.sourceCode.getText(candidate.schema)}\u0000${path}`;
          if (seen.has(key)) continue;
          seen.add(key);
          context.report({ node: candidate.node, messageId: "erased", data: { path, domain } });
        }
      },
    };
  },
});
