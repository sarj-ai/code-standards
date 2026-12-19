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

import { defineRule } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { type NativeTypes, nativeTypes, type TsNode } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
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
  isSyntacticallyPrimitive,
  type RelativeErasure,
  type PairEdge,
  type ZodTypeCache,
  zodTypeCache,
} from "./_zod-tsrs-cache.js";
import type { Candidate } from "./no-zod-parse-typed-object.js";

const NAME = "no-erased-zod-literal-union";
const PARSE_METHODS: ReadonlySet<string> = new Set(["parse", "parseAsync", "safeParse", "safeParseAsync", "spa"]);
const NON_ZOD_GLOBALS: ReadonlySet<string> = new Set(["JSON", "Date"]);
const MAX_DEPTH = 4;
const MAX_PROPERTIES = 128;

interface Erasure {
  readonly candidate: Candidate;
  readonly path: string;
  readonly domain: string;
}

interface RootEntry {
  readonly candidate: Candidate;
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
}

interface ObjectPair {
  readonly item: FrontierItem;
  readonly origin: Type;
  readonly target: Type;
}

function resolve(native: NativeTypes, candidates: readonly Candidate[]): Erasure[] {
  const cache = zodTypeCache(native.file);
  const roots = initialRoots(native, cache, candidates);
  if (roots.length === 0) return [];

  const uncachedByPair = new Map<string, RelativeErasure[]>();
  let frontier: FrontierItem[] = [];
  for (const root of roots) {
    if (cache.erasureResults.has(root.pairKey) || uncachedByPair.has(root.pairKey)) continue;
    uncachedByPair.set(root.pairKey, []);
    frontier.push({ pairKey: root.pairKey, location: root.location, from: root.from, to: root.to, path: "", order: [] });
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

function initialRoots(native: NativeTypes, cache: ZodTypeCache, candidates: readonly Candidate[]): RootEntry[] {
  const flags = native.sync.TypeFlags;
  const located = candidates.flatMap((candidate) => {
    const value = native.outerNode(unwrapExpression(candidate.argument));
    const receiver = native.outerNode(candidate.callee.object);
    return value === undefined || receiver === undefined ? [] : [{ candidate, value, receiver }];
  });
  if (located.length === 0) return [];

  // At depth 0 (empty path), only a non-nullish Object argument can descend into object/array properties.
  // Checking argument types first skips all schema._zod.output IPC queries for unknown/any/primitive inputs.
  const sources = getTypesAtLocations(native, cache, located.map(({ value }) => value));
  ensureUnions(native, cache, sources);
  const withObjectSource = located.flatMap((entry, i) => {
    const source = sources[i];
    if (source === undefined) return [];
    const origin = presentType(native, cache, source);
    return origin !== undefined && (origin.flags & flags.Object) !== 0 ? [{ ...entry, source }] : [];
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
  for (const item of frontier) {
    if (item.from.id === item.to.id) continue;
    const target = presentType(native, cache, item.to);
    if (target === undefined) continue;
    if (target.flags === flags.String) {
      const domain = closedDomain(native, cache, item.from);
      if (domain !== null && item.path !== "") {
        uncachedByPair.get(item.pairKey)?.push({
          order: item.order,
          path: item.path,
          domain: domain.map((value) => JSON.stringify(value)).join(" | "),
        });
      }
      continue;
    }
    if (depth === MAX_DEPTH) continue;
    const origin = presentType(native, cache, item.from);
    if (origin !== undefined && origin.id !== target.id && (origin.flags & flags.Object) !== 0 && (target.flags & flags.Object) !== 0) {
      objectPairs.push({ item, origin, target });
    }
  }
  return objectPairs;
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
    for (const edge of edges) {
      next.push({
        pairKey: pair.item.pairKey,
        location: pair.item.location,
        from: edge.from,
        to: edge.to,
        path: edge.isArray ? `${pair.item.path}[]` : pair.item.path === "" ? edge.name : `${pair.item.path}.${edge.name}`,
        order: [...pair.item.order, edge.propIndex],
      });
    }
  }
  return next;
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
    let candidates: Candidate[] = [];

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
      CallExpression(node) {
        const callee = unwrapExpression(node.callee);
        const argument = node.arguments[0];
        if (node.optional || argument === undefined || argument.type === "SpreadElement" ||
          isSyntacticallyPrimitive(unwrapExpression(argument)) ||
          callee.type !== "MemberExpression" || callee.optional || !PARSE_METHODS.has(getPropertyName(callee) ?? "")) return;
        const receiver = unwrapExpression(callee.object);
        if (receiver.type === "Identifier" && NON_ZOD_GLOBALS.has(receiver.name) &&
          (findVariable(context.sourceCode.getScope(receiver), receiver.name)?.defs.length ?? 0) === 0) return;
        candidates.push({ node, callee, argument });
      },
      "Program:exit"() {
        if (candidates.length === 0 || tsrs === null) return;
        const options = tsrs.compilerOptions;
        if (!(options.strictNullChecks ?? options.strict ?? false)) return;
        const erasures = tsrs.run((file) => resolve(nativeTypes(file), candidates));
        if (erasures === null) return;
        const seen = new Set<string>();
        for (const { candidate, path, domain } of erasures) {
          const key = `${context.sourceCode.getText(candidate.callee.object)}\u0000${path}`;
          if (seen.has(key)) continue;
          seen.add(key);
          context.report({ node: candidate.node, messageId: "erased", data: { path, domain } });
        }
      },
    };
  },
});
