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
import { type NativeTypes, nativeTypes, type TsNode, unionMembers } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";
import type { Candidate } from "./no-zod-parse-typed-object.js";
import { type TsrsServices, tsrsServices } from "../utils/tsrs-services.js";

const NAME = "no-erased-zod-literal-union";
const PARSE_METHODS: ReadonlySet<string> = new Set(["parse", "parseAsync", "safeParse", "safeParseAsync"]);
const MAX_DEPTH = 4;
const MAX_PROPERTIES = 128;

interface Erasure {
  readonly candidate: Candidate;
  readonly path: string;
  readonly domain: string;
}

function resolve(native: NativeTypes, candidates: readonly Candidate[]): Erasure[] {
  const erasures: Erasure[] = [];
  for (const candidate of candidates) {
    const value = native.outerNode(unwrapExpression(candidate.argument));
    const receiver = native.outerNode(candidate.callee.object);
    if (value === undefined || receiver === undefined) continue;
    const output = schemaOutput(native, receiver);
    if (output === undefined) continue;
    const source = native.checker.getTypeAtLocation(value);
    for (const erasure of findErasures(native, source, output, receiver)) erasures.push({ candidate, ...erasure });
  }
  return erasures;
}

function schemaOutput(native: NativeTypes, receiver: TsNode): Type | undefined {
  const { checker } = native;
  const schema = checker.getTypeAtLocation(receiver);
  const internals = schema.getProperty("_zod");
  if (internals === undefined) return undefined;
  const output = checker.getTypeOfSymbolAtLocation(internals, receiver).getProperty("output");
  return output === undefined ? undefined : checker.getTypeOfSymbolAtLocation(output, receiver);
}

function findErasures(native: NativeTypes, source: Type, output: Type, location: TsNode): { path: string; domain: string }[] {
  const { checker, sync } = native;
  const flags = sync.TypeFlags;
  const found: { path: string; domain: string }[] = [];
  const visit = (from: Type, to: Type, path: string, depth: number): void => {
    const target = present(native, to);
    if (target === undefined || depth > MAX_DEPTH) return;
    if (target.flags === flags.String) {
      const domain = closedDomain(native, from);
      if (domain !== null && path !== "") found.push({ path, domain: domain.map((value) => JSON.stringify(value)).join(" | ") });
      return;
    }
    const origin = present(native, from);
    if (origin === undefined || (origin.flags & flags.Object) === 0 || (target.flags & flags.Object) === 0) return;
    if (checker.isArrayType(target)) {
      const element = target.getNumberIndexType();
      const sourceElement = checker.isArrayType(origin) ? origin.getNumberIndexType() : undefined;
      if (element !== undefined && sourceElement !== undefined) visit(sourceElement, element, `${path}[]`, depth + 1);
      return;
    }
    const properties: readonly TsSymbol[] = target.getProperties();
    if (properties.length > MAX_PROPERTIES) return;
    for (const property of properties) {
      const counterpart = origin.getProperty(property.name);
      if (counterpart === undefined) continue;
      visit(
        checker.getTypeOfSymbolAtLocation(counterpart, location),
        checker.getTypeOfSymbolAtLocation(property, location),
        path === "" ? property.name : `${path}.${property.name}`,
        depth + 1,
      );
    }
  };
  visit(source, output, "", 0);
  return found;
}

/** The single non-nullish member, or undefined for none or several. */
function present(native: NativeTypes, type: Type): Type | undefined {
  const members = presentMembers(native, type);
  return members.length === 1 ? members[0] : undefined;
}

/** The literal values of a closed string domain with at least two members, or null. */
function closedDomain(native: NativeTypes, type: Type): readonly string[] | null {
  const members = presentMembers(native, type);
  if (members.length < 2 || !members.every((member) => member.isStringLiteralType())) return null;
  return members.map((member) => String(member.value)).toSorted();
}

function presentMembers(native: NativeTypes, type: Type): readonly Type[] {
  const flags = native.sync.TypeFlags;
  return unionMembers(type).filter((member) => (member.flags & (flags.Null | flags.Undefined)) === 0);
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
        if (isGeneratedFile(file, context.sourceCode.text) || isTestFile(file) || isStoryFile(file)) return false;
        tsrs = tsrsServices(context);
        const options = tsrs?.compilerOptions;
        return options !== undefined && Boolean(options.strictNullChecks ?? options.strict ?? false);
      },
      CallExpression(node) {
        const callee = unwrapExpression(node.callee);
        const argument = node.arguments[0];
        if (node.optional || argument === undefined || argument.type === "SpreadElement" ||
          callee.type !== "MemberExpression" || callee.optional || !PARSE_METHODS.has(getPropertyName(callee) ?? "")) return;
        candidates.push({ node, callee, argument });
      },
      "Program:exit"() {
        if (candidates.length === 0 || tsrs === null) return;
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
