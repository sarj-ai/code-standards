/**
 * @fileoverview no-erased-zod-literal-union — keep a closed string domain when a Zod schema decodes a typed value.
 *
 * Typed: a parse call's argument type is compared with the schema's output type, property by
 * property through objects and arrays. A plain `string` output where the argument already holds
 * a union of string literals erases a domain the producer declared (usually a generated client).
 * An open domain (`z.union([Known, z.string().brand<"UnknownValue">()])`) decodes to the known literals plus a
 * branded string, so its output is a union rather than plain `string` and is not reported.
 */

import type { Symbol as TsSymbol, Type, UnionType } from "tsrs/sync";

import { defineRule } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { type NativeTypes, nativeTypes, type TsNode } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import type { Candidate } from "./no-zod-parse-typed-object.js";
import { type TsrsRequest, type TsrsServices, tsrsServices } from "../utils/tsrs-services.js";

const NAME = "no-erased-zod-literal-union";
const PARSE_METHODS: ReadonlySet<string> = new Set(["parse", "parseAsync", "safeParse", "safeParseAsync"]);
const NON_ZOD_GLOBALS: ReadonlySet<string> = new Set(["JSON", "Date"]);
const MAX_DEPTH = 4;
const MAX_PROPERTIES = 128;

interface Erasure {
  readonly candidate: Candidate;
  readonly path: string;
  readonly domain: string;
}

interface FrontierItem {
  readonly idx: number;
  readonly candidate: Candidate;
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

interface PropertyLookup {
  readonly item: FrontierItem;
  readonly origin: Type;
  readonly property: TsSymbol;
  readonly propIndex: number;
}

interface OrderedErasure {
  readonly order: readonly number[];
  readonly erasure: Erasure;
}

function resolve(native: NativeTypes, candidates: readonly Candidate[]): Erasure[] {
  let frontier = initialFrontier(native, candidates);
  if (frontier.length === 0) return [];
  const unionCache = new Map<number, readonly Type[]>();
  const rawErasures: OrderedErasure[] = [];
  for (let depth = 0; depth <= MAX_DEPTH && frontier.length > 0; depth += 1) {
    ensureUnions(native, unionCache, frontier.flatMap((item) => [item.from, item.to]));
    const objectPairs = collectObjectPairs(native, unionCache, frontier, depth, rawErasures);
    if (objectPairs.length === 0) break;
    frontier = expandObjectPairs(native, objectPairs);
  }
  rawErasures.sort(compareOrder);
  return rawErasures.map(({ erasure }) => erasure);
}

function initialFrontier(native: NativeTypes, candidates: readonly Candidate[]): FrontierItem[] {
  const { checker, file } = native;
  const located = candidates.flatMap((candidate) => {
    const value = native.outerNode(unwrapExpression(candidate.argument));
    const receiver = native.outerNode(candidate.callee.object);
    return value === undefined || receiver === undefined ? [] : [{ candidate, value, receiver }];
  });
  if (located.length === 0) return [];
  const schemas = checker.getTypeAtLocation(located.map(({ receiver }) => receiver));
  const internalsList = file.batch(schemas.map((schema) => schema.getProperty.gen("_zod")));
  const withZod = located.flatMap((entry, i) => {
    const internals = internalsList[i];
    return internals === undefined ? [] : [{ ...entry, internals }];
  });
  if (withZod.length === 0) return [];
  const zodObjects = file.batch(withZod.map(({ internals, receiver }) => checker.getTypeOfSymbolAtLocation.gen(internals, receiver)));
  const outputSyms = file.batch(zodObjects.map((zodObject) => zodObject.getProperty.gen("output")));
  const withOutput = withZod.flatMap((entry, i) => {
    const outputSym = outputSyms[i];
    return outputSym === undefined ? [] : [{ ...entry, outputSym }];
  });
  if (withOutput.length === 0) return [];
  const outputs = file.batch(withOutput.map(({ outputSym, receiver }) => checker.getTypeOfSymbolAtLocation.gen(outputSym, receiver)));
  const sources = checker.getTypeAtLocation(withOutput.map(({ value }) => value));
  return withOutput.flatMap(({ candidate, receiver }, i) => {
    const source = sources[i];
    const output = outputs[i];
    return source === undefined || output === undefined
      ? []
      : [{ idx: i, candidate, location: receiver, from: source, to: output, path: "", order: [i] }];
  });
}

function ensureUnions(native: NativeTypes, unionCache: Map<number, readonly Type[]>, types: readonly Type[]): void {
  const missing: UnionType[] = [];
  const seen = new Set<number>();
  for (const type of types) {
    if (type.isUnionType() && !unionCache.has(type.id) && !seen.has(type.id)) {
      seen.add(type.id);
      missing.push(type);
    }
  }
  if (missing.length === 0) return;
  const memberLists = native.file.batch(missing.map((type) => type.getTypes.gen() as TsrsRequest<readonly Type[] | undefined>));
  missing.forEach((type, i) => {
    unionCache.set(type.id, memberLists[i] ?? []);
  });
}

function collectObjectPairs(
  native: NativeTypes,
  unionCache: ReadonlyMap<number, readonly Type[]>,
  frontier: readonly FrontierItem[],
  depth: number,
  rawErasures: OrderedErasure[],
): ObjectPair[] {
  const flags = native.sync.TypeFlags;
  const objectPairs: ObjectPair[] = [];
  for (const item of frontier) {
    const target = presentType(native, unionCache, item.to);
    if (target === undefined) continue;
    if (target.flags === flags.String) {
      const domain = closedDomain(native, unionCache, item.from);
      if (domain !== null && item.path !== "") {
        rawErasures.push({
          order: item.order,
          erasure: { candidate: item.candidate, path: item.path, domain: domain.map((value) => JSON.stringify(value)).join(" | ") },
        });
      }
      continue;
    }
    if (depth === MAX_DEPTH) continue;
    const origin = presentType(native, unionCache, item.from);
    if (origin !== undefined && (origin.flags & flags.Object) !== 0 && (target.flags & flags.Object) !== 0) {
      objectPairs.push({ item, origin, target });
    }
  }
  return objectPairs;
}

function presentType(native: NativeTypes, unionCache: ReadonlyMap<number, readonly Type[]>, type: Type): Type | undefined {
  const members = presentMembers(native, unionCache, type);
  return members.length === 1 ? members[0] : undefined;
}

function closedDomain(native: NativeTypes, unionCache: ReadonlyMap<number, readonly Type[]>, type: Type): readonly string[] | null {
  const members = presentMembers(native, unionCache, type);
  if (members.length < 2 || !members.every((member) => member.isStringLiteralType())) return null;
  return members.map((member) => String(member.value)).toSorted();
}

function presentMembers(native: NativeTypes, unionCache: ReadonlyMap<number, readonly Type[]>, type: Type): readonly Type[] {
  const flags = native.sync.TypeFlags;
  const members = type.isUnionType() ? (unionCache.get(type.id) ?? []) : [type];
  return members.filter((member) => (member.flags & (flags.Null | flags.Undefined)) === 0);
}

function expandObjectPairs(native: NativeTypes, objectPairs: readonly ObjectPair[]): FrontierItem[] {
  const { checker, file, sync } = native;
  const infoResults = file.batch<[boolean, boolean, readonly TsSymbol[]]>(objectPairs.map(({ origin, target }) =>
    sync.all(checker.isArrayType.gen(target), checker.isArrayType.gen(origin), target.getProperties.gen()) as TsrsRequest<[boolean, boolean, readonly TsSymbol[]]>,
  ));
  const arrayPairs: ObjectPair[] = [];
  const propLookups: PropertyLookup[] = [];
  objectPairs.forEach((pair, i) => {
    const info = infoResults[i];
    if (info === undefined) return;
    const [isTargetArray, isOriginArray, properties] = info;
    if (isTargetArray) {
      if (isOriginArray) arrayPairs.push(pair);
      return;
    }
    if (properties.length === 0 || properties.length > MAX_PROPERTIES) return;
    properties.forEach((property, propIndex) => {
      propLookups.push({ item: pair.item, origin: pair.origin, property, propIndex });
    });
  });
  return [...expandArrayPairs(native, arrayPairs), ...expandPropertyLookups(native, propLookups)];
}

function expandArrayPairs(native: NativeTypes, arrayPairs: readonly ObjectPair[]): FrontierItem[] {
  if (arrayPairs.length === 0) return [];
  type NumberIndexType = Type & { readonly getNumberIndexType: { gen(): TsrsRequest<Type | undefined> } };
  const elemTypes = native.file.batch(arrayPairs.flatMap(({ origin, target }) => [
    (origin as NumberIndexType).getNumberIndexType.gen(),
    (target as NumberIndexType).getNumberIndexType.gen(),
  ]));
  const next: FrontierItem[] = [];
  arrayPairs.forEach((pair, i) => {
    const sourceElement = elemTypes[2 * i];
    const targetElement = elemTypes[2 * i + 1];
    if (sourceElement !== undefined && targetElement !== undefined) {
      next.push({
        idx: pair.item.idx,
        candidate: pair.item.candidate,
        location: pair.item.location,
        from: sourceElement,
        to: targetElement,
        path: `${pair.item.path}[]`,
        order: [...pair.item.order, 0],
      });
    }
  });
  return next;
}

function expandPropertyLookups(native: NativeTypes, propLookups: readonly PropertyLookup[]): FrontierItem[] {
  if (propLookups.length === 0) return [];
  const { checker, file } = native;
  const counterparts = file.batch(propLookups.map(({ origin, property }) => origin.getProperty.gen(property.name)));
  const matched = propLookups.flatMap((lookup, i) => {
    const counterpart = counterparts[i];
    return counterpart === undefined ? [] : [{ ...lookup, counterpart }];
  });
  if (matched.length === 0) return [];
  const propTypes = file.batch(matched.flatMap(({ item, counterpart, property }) => [
    checker.getTypeOfSymbolAtLocation.gen(counterpart, item.location),
    checker.getTypeOfSymbolAtLocation.gen(property, item.location),
  ]));
  const next: FrontierItem[] = [];
  matched.forEach((entry, i) => {
    const fromType = propTypes[2 * i];
    const toType = propTypes[2 * i + 1];
    if (fromType !== undefined && toType !== undefined) {
      next.push({
        idx: entry.item.idx,
        candidate: entry.item.candidate,
        location: entry.item.location,
        from: fromType,
        to: toType,
        path: entry.item.path === "" ? entry.property.name : `${entry.item.path}.${entry.property.name}`,
        order: [...entry.item.order, entry.propIndex],
      });
    }
  });
  return next;
}

function compareOrder(left: OrderedErasure, right: OrderedErasure): number {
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
        if ((!text.includes("parse") && !text.includes("Parse")) || isGeneratedFile(file, text) || isTestFile(file) || isStoryFile(file)) return false;
        tsrs = tsrsServices(context);
        return tsrs !== null;
      },
      CallExpression(node) {
        const callee = unwrapExpression(node.callee);
        const argument = node.arguments[0];
        if (node.optional || argument === undefined || argument.type === "SpreadElement" ||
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
