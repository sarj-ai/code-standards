/**
 * @fileoverview no-bool-or-state-coupled-nullable — model boolean or state-coupled nullable fields as a discriminated union.
 */

import type { Type } from "tsrs/sync";

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { isErasedExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { nativeTypes, type NativeTypes, type TsNode, unionMembers } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { reactHook } from "../utils/react-prop-bindings.js";
import { isConstDeclaration, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { type TsrsFile, tsrsServices } from "../utils/tsrs-services.js";
import { importBinding } from "./_import-binding.js";
import { type RelativeModule, relativeModule, relativeModulePath } from "./_relative-module.js";
import { zodFactory, zodObjectShape, zodSchemaChain } from "./_zod-schema.js";
import {
  cachedUnionMembers,
  ensureNumberIndexTypes,
  ensureUnions,
  ensureZodContracts,
  getTypesAtLocations,
  type ZodTypeCache,
  zodTypeCache,
} from "./_zod-tsrs-cache.js";

const NAME = "no-bool-or-state-coupled-nullable";
const MAX_SOURCE_LENGTH = 200_000;
const MIN_LIFECYCLE_FIELDS = 2;
const MIN_UNION_LITERALS = 2;
const MAX_RESOLVE_DEPTH = 8;

const EXEMPT_TYPE_NAME_RE =
  /(?:Props|Patch(?:es)?|Updates?|Filters?|QueryParams|SearchParams|Options|Configs?|Settings|Drafts?|FormValues|FormData|Rows?|DbRows?|TableRows?|Entit(?:y|ies)|WireRows?|RecordRows?)$/u;
const ZOD_SCHEMA_SUFFIX_RE = /Schemas?$/u;

const OUTCOME_BOOLEAN_NAMES: ReadonlySet<string> = new Set([
  "success",
  "ok",
  "isOk",
  "isSuccess",
  "succeeded",
  "isError",
  "hasError",
  "failed",
  "isFailed",
  "isValid",
  "valid",
]);

const OUTCOME_PAYLOAD_NAMES: ReadonlySet<string> = new Set([
  "error",
  "errorMessage",
  "errorCode",
  "errors",
  "failureReason",
  "reason",
  "message",
  "detail",
  "details",
  "data",
  "result",
  "value",
  "payload",
  "output",
]);

const STATE_DISCRIMINATOR_NAMES: ReadonlySet<string> = new Set([
  "status",
  "state",
  "phase",
  "lifecycle",
  "outcome",
  "stage",
]);

const LIFECYCLE_NON_TIMESTAMP_FIELDS: ReadonlySet<string> = new Set([
  "error",
  "errorMessage",
  "errorCode",
  "error_message",
  "error_code",
  "failureReason",
  "failure_reason",
  "result",
  "output",
  "nextCursor",
  "next_cursor",
]);

const LIFECYCLE_TIMESTAMP_NAMES: ReadonlySet<string> = new Set([
  "activatedAt",
  "activated_at",
  "revokedAt",
  "revoked_at",
  "completedAt",
  "completed_at",
  "failedAt",
  "failed_at",
  "cancelledAt",
  "cancelled_at",
  "canceledAt",
  "canceled_at",
  "startedAt",
  "started_at",
  "finishedAt",
  "finished_at",
  "resolvedAt",
  "resolved_at",
  "approvedAt",
  "approved_at",
  "rejectedAt",
  "rejected_at",
  "expiredAt",
  "expired_at",
  "closedAt",
  "closed_at",
  "publishedAt",
  "published_at",
  "archivedAt",
  "archived_at",
  "processedAt",
  "processed_at",
  "verifiedAt",
  "verified_at",
  "sentAt",
  "sent_at",
  "paidAt",
  "paid_at",
  "settledAt",
  "settled_at",
  "endedAt",
  "ended_at",
  "terminatedAt",
  "terminated_at",
]);

// Generic wrappers that pass their argument through as the produced value.
const TRANSPARENT_WRAPPER_NAMES: ReadonlySet<string> = new Set([
  "Array",
  "Promise",
  "Readonly",
  "ReadonlyArray",
]);

interface ImportedValueCheck {
  readonly node: Identifier;
  readonly kind: "stringArray" | "spreadStringArray" | "stringLiteral";
}

interface AnalyzedField {
  readonly name: string;
  readonly optional: boolean;
  readonly nullable: boolean;
  readonly isBooleanType: boolean;
  readonly isFiniteStringUnion: boolean;
  readonly unresolvedTypeNode: Node | null;
  readonly unresolvedKind: "tsType" | "zodSchema";
  readonly astFallbackFinite: boolean;
  readonly importedValueNodes: readonly ImportedValueCheck[];
}

interface PendingStateCandidate {
  readonly reportNode: Node;
  readonly stateFieldName: string;
  readonly stateTypeNode: Node;
  readonly kind: "tsType" | "zodSchema";
  readonly lifecycleFieldNames: readonly string[];
  readonly astFallbackFinite: boolean;
  readonly importedValueNodes: readonly ImportedValueCheck[];
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Model boolean or state-coupled nullable fields as a discriminated union.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      boolCoupledNullable:
        "Boolean outcome field `{{flag}}` is paired with optional/nullable field(s) (`{{fields}}`), allowing illegal combinations. Replace this flat shape with a discriminated union (for example, `{ ok: true; data: T } | { ok: false; error: E }`).",
      stateCoupledNullable:
        "State field `{{state}}` is paired with multiple lifecycle-specific optional/nullable fields (`{{fields}}`), allowing states to carry fields from other phases. Replace this flat shape with a discriminated union where each variant holds only its own fields.",
    },
  },
  createOnce(context) {
    let typeAliasUnions = new Map<string, boolean>();
    let pendingStateCandidates: PendingStateCandidate[] = [];

    function evaluateShape(reportNode: Node, declaredName: string | null, fields: readonly AnalyzedField[]): void {
      if ((declaredName !== null && EXEMPT_TYPE_NAME_RE.test(declaredName)) || fields.length < 2 || fields.every((field) => field.optional)) {
        return;
      }

      const outcomeFlag = fields.find(
        (field) => !field.optional && !field.nullable && field.isBooleanType && OUTCOME_BOOLEAN_NAMES.has(field.name),
      );
      if (outcomeFlag !== undefined) {
        const coupledPayloads = fields.filter(
          (field) => (field.optional || field.nullable) && OUTCOME_PAYLOAD_NAMES.has(field.name),
        );
        if (coupledPayloads.length > 0) {
          context.report({
            node: reportNode,
            messageId: "boolCoupledNullable",
            data: {
              flag: outcomeFlag.name,
              fields: coupledPayloads.map((field) => field.name).join("`, `"),
            },
          });
          return;
        }
      }

      const lifecycleSlots = fields.filter(
        (field) =>
          (field.optional || field.nullable) &&
          (LIFECYCLE_NON_TIMESTAMP_FIELDS.has(field.name) || LIFECYCLE_TIMESTAMP_NAMES.has(field.name)),
      );
      if (lifecycleSlots.length < MIN_LIFECYCLE_FIELDS) return;

      const knownStateField = fields.find(
        (field) =>
          !field.optional &&
          !field.nullable &&
          field.isFiniteStringUnion &&
          STATE_DISCRIMINATOR_NAMES.has(field.name),
      );
      if (knownStateField !== undefined) {
        context.report({
          node: reportNode,
          messageId: "stateCoupledNullable",
          data: {
            state: knownStateField.name,
            fields: lifecycleSlots.map((field) => field.name).join("`, `"),
          },
        });
        return;
      }

      // Defer imported/referenced status types and Zod schemas to tsrs in Program:exit.
      const unresolvedStateField = fields.find(
        (field) =>
          !field.optional &&
          !field.nullable &&
          field.unresolvedTypeNode !== null &&
          STATE_DISCRIMINATOR_NAMES.has(field.name),
      );
      if (unresolvedStateField !== undefined && unresolvedStateField.unresolvedTypeNode !== null) {
        pendingStateCandidates.push({
          reportNode,
          stateFieldName: unresolvedStateField.name,
          stateTypeNode: unresolvedStateField.unresolvedTypeNode,
          kind: unresolvedStateField.unresolvedKind,
          lifecycleFieldNames: lifecycleSlots.map((field) => field.name),
          astFallbackFinite: unresolvedStateField.astFallbackFinite,
          importedValueNodes: unresolvedStateField.importedValueNodes,
        });
      }
    }

    return {
      before() {
        typeAliasUnions = new Map<string, boolean>();
        pendingStateCandidates = [];
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        if (source.text.length > MAX_SOURCE_LENGTH || isTestFile(file) || isGeneratedFile(file, source.text)) {
          return false;
        }
        collectLocalStringLiteralUnions(source.ast, typeAliasUnions);
        return true;
      },
      TSInterfaceDeclaration(node: ESTree.TSInterfaceDeclaration) {
        const fields = analyzeTypeMembers(node.body.body, typeAliasUnions);
        evaluateShape(node.id, node.id.name, fields);
      },
      TSTypeAliasDeclaration(node: ESTree.TSTypeAliasDeclaration) {
        if (node.typeAnnotation.type !== "TSTypeLiteral") return;
        const fields = analyzeTypeMembers(node.typeAnnotation.members, typeAliasUnions);
        evaluateShape(node.id, node.id.name, fields);
      },
      TSTypeLiteral(node: ESTree.TSTypeLiteral) {
        if (!isProducedInlineShape(context.sourceCode, node)) return;
        evaluateShape(node, null, analyzeTypeMembers(node.members, typeAliasUnions));
      },
      CallExpression(node: ESTree.CallExpression) {
        const zodObject = zodObjectShape(node, context.sourceCode);
        if (zodObject === null) return;
        const fields = analyzeZodObjectProperties(zodObject, context.sourceCode, context.filename);
        const rawName = enclosingDeclaredName(node);
        const declaredName = rawName === null ? null : rawName.replace(ZOD_SCHEMA_SUFFIX_RE, "");
        evaluateShape(node.callee, declaredName, fields);
      },
      "Program:exit"() {
        if (pendingStateCandidates.length === 0) return;
        const tsrs = tsrsServices(context);
        const tsrsMatched = tsrs === null ? null : tsrs.run((file) => resolvePendingCandidates(file, pendingStateCandidates));
        const matched = tsrsMatched ?? pendingStateCandidates.map((candidate) => candidate.astFallbackFinite);
        for (const [index, candidate] of pendingStateCandidates.entries()) {
          if (matched[index] !== true) continue;
          context.report({
            node: candidate.reportNode,
            messageId: "stateCoupledNullable",
            data: {
              state: candidate.stateFieldName,
              fields: candidate.lifecycleFieldNames.join("`, `"),
            },
          });
        }
      },
    };
  },
});

// An unnamed shape is judged only where this code declares its own output: a function's return type
// or the type argument of React's `useState`. A parameter or property annotation often names just the
// fields it reads from someone else's object, such as a query result, so it is left alone.
function isProducedInlineShape(source: SourceCode, literal: ESTree.TSTypeLiteral): boolean {
  let current: Node | null = parentOf(literal);
  while (current !== null) {
    switch (current.type) {
      case "TSUnionType":
      case "TSArrayType":
      case "TSParenthesizedType":
      case "TSTypeParameterInstantiation":
        break;
      case "TSTypeOperator":
        if (current.operator !== "readonly") return false;
        break;
      case "TSTypeReference":
        if (current.typeName.type !== "Identifier" || !TRANSPARENT_WRAPPER_NAMES.has(current.typeName.name)) return false;
        break;
      case "CallExpression":
        return reactHook(source, current.callee, "useState");
      case "TSTypeAnnotation": {
        const owner = parentOf(current);
        return (
          (owner?.type === "FunctionDeclaration" ||
            owner?.type === "FunctionExpression" ||
            owner?.type === "ArrowFunctionExpression") &&
          owner.returnType === current
        );
      }
      default:
        return false;
    }
    current = parentOf(current);
  }
  return false;
}

function resolvePendingCandidates(file: TsrsFile, candidates: readonly PendingStateCandidate[]): boolean[] {
  const native = nativeTypes(file);
  const zodCandidates = candidates.filter((candidate) => candidate.kind === "zodSchema");
  const cache = zodCandidates.length > 0 ? zodTypeCache(file) : null;
  const zodTsNodes = new Map<Node, TsNode>();
  if (cache !== null) {
    const nodesToLookup: TsNode[] = [];
    for (const candidate of zodCandidates) {
      const tsNode = native.outerNode(candidate.stateTypeNode);
      if (tsNode !== undefined) {
        zodTsNodes.set(candidate.stateTypeNode, tsNode);
        nodesToLookup.push(tsNode);
      }
    }
    const resolvedTypes = getTypesAtLocations(native, cache, nodesToLookup);
    const flags = native.sync.TypeFlags;
    const contractEntries: { readonly schema: Type; readonly location: TsNode }[] = [];
    nodesToLookup.forEach((location, i) => {
      const schema = resolvedTypes[i];
      if (schema !== undefined && (schema.flags & (flags.Any | flags.Unknown | flags.Never)) === 0) {
        contractEntries.push({ schema, location });
      }
    });
    if (contractEntries.length > 0) {
      ensureZodContracts(native, cache, contractEntries);
      ensureUnions(
        native,
        cache,
        contractEntries.map(({ schema }) => cache.zodContracts.get(schema.id)?.output),
      );
    }
  }

  return candidates.map((candidate) => {
    if (candidate.kind === "tsType") {
      return isFiniteStringUnionTsrsNode(native, candidate.stateTypeNode);
    }
    return evaluatePendingZodCandidate(native, cache, zodTsNodes, candidate);
  });
}

function evaluatePendingZodCandidate(
  native: NativeTypes,
  cache: ZodTypeCache | null,
  zodTsNodes: ReadonlyMap<Node, TsNode>,
  candidate: PendingStateCandidate,
): boolean {
  if (cache === null) return candidate.astFallbackFinite;
  const tsNode = zodTsNodes.get(candidate.stateTypeNode);
  const schemaType = tsNode === undefined ? undefined : cache.nodeTypes.get(tsNode);
  const output = schemaType === undefined ? undefined : cache.zodContracts.get(schemaType.id)?.output;
  const flags = native.sync.TypeFlags;
  if (output !== undefined && (output.flags & (flags.Any | flags.Unknown | flags.Never)) === 0) {
    if (tsNode !== undefined && schemaType !== undefined && isZodSchemaOptionalOutput(native, schemaType, tsNode)) {
      return false;
    }
    return isFiniteStringUnionMembers(native, output, cachedUnionMembers(cache, output));
  }
  if (!candidate.astFallbackFinite) return false;
  return !isRefutedByImportedTypes(native, cache, candidate.importedValueNodes);
}

/** Zod v4 `ZodOptional` and `ZodExactOptional` set `_zod.optout` strictly to `"optional"` (required schemas widen it to `"optional" | undefined`). */
function isZodSchemaOptionalOutput(native: NativeTypes, schemaType: Type, location: TsNode): boolean {
  const zodSym = schemaType.getProperty("_zod");
  if (zodSym === undefined) return false;
  const zodType = native.checker.getTypeOfSymbolAtLocation(zodSym, location);
  const optoutSym = zodType.getProperty("optout");
  if (optoutSym === undefined) return false;
  const optoutType = native.checker.getTypeOfSymbolAtLocation(optoutSym, location);
  return optoutType.isStringLiteralType() && optoutType.value === "optional";
}

function isRefutedByImportedTypes(
  native: NativeTypes,
  cache: ZodTypeCache,
  checks: readonly ImportedValueCheck[],
): boolean {
  for (const check of checks) {
    if (isSingleImportedValueRefuted(native, cache, check)) return true;
  }
  return false;
}

function isSingleImportedValueRefuted(
  native: NativeTypes,
  cache: ZodTypeCache,
  check: ImportedValueCheck,
): boolean {
  const tsNode = native.outerNode(check.node);
  if (tsNode === undefined) return false;
  const type = getTypesAtLocations(native, cache, [tsNode])[0];
  const flags = native.sync.TypeFlags;
  if (type === undefined || (type.flags & (flags.Any | flags.Unknown | flags.Never)) !== 0) return false;
  if (check.kind === "stringLiteral") return !type.isStringLiteralType();

  ensureNumberIndexTypes(native, cache, [type]);
  const elemType = cache.numberIndexTypes.get(type.id);
  if (elemType === undefined || (elemType.flags & (flags.Any | flags.Unknown | flags.Never)) !== 0) return false;
  ensureUnions(native, cache, [elemType]);
  const members = cachedUnionMembers(cache, elemType);
  const allLiterals =
    members.length > 0 &&
    members.every((member) => member.isStringLiteralType() || (member.flags & flags.EnumLiteral) !== 0);
  return !allLiterals || (check.kind === "stringArray" && members.length < MIN_UNION_LITERALS);
}

function isFiniteStringUnionTsrsNode(native: NativeTypes, node: Node): boolean {
  const tsNode = native.outerNode(node);
  if (tsNode === undefined) return false;
  const type = native.checker.getTypeAtLocation(tsNode);
  return isFiniteStringUnionMembers(native, type, unionMembers(type));
}

function isFiniteStringUnionMembers(native: NativeTypes, type: Type, members: readonly Type[]): boolean {
  const flags = native.sync.TypeFlags;
  if ((type.flags & (flags.Any | flags.Unknown | flags.Never)) !== 0 || members.length < MIN_UNION_LITERALS) return false;
  return members.every((member) => member.isStringLiteralType() || (member.flags & flags.EnumLiteral) !== 0);
}

function collectLocalStringLiteralUnions(program: ESTree.Program, map: Map<string, boolean>): void {
  for (const stmt of program.body) {
    const decl = stmt.type === "ExportNamedDeclaration" ? stmt.declaration : stmt;
    if (decl?.type === "TSTypeAliasDeclaration") {
      if (isStringLiteralUnionTypeNode(decl.typeAnnotation, map)) {
        map.set(decl.id.name, true);
      }
    }
  }
}

function analyzeTypeMembers(
  members: readonly Node[],
  localUnions: ReadonlyMap<string, boolean>,
): AnalyzedField[] {
  const fields: AnalyzedField[] = [];
  for (const member of members) {
    if (member.type !== "TSPropertySignature" || member.computed) continue;
    const name = propertySignatureName(member.key);
    if (name === null) continue;
    const annotation = member.typeAnnotation?.typeAnnotation;
    if (annotation === undefined || isAbsenceMarker(annotation)) continue;
    const isFinite = isStringLiteralUnionTypeNode(annotation, localUnions);
    fields.push({
      name,
      optional: member.optional === true,
      nullable: isNullableTypeNode(annotation),
      isBooleanType: annotation.type === "TSBooleanKeyword",
      isFiniteStringUnion: isFinite,
      unresolvedTypeNode: !isFinite && annotation.type === "TSTypeReference" ? member : null,
      unresolvedKind: "tsType",
      astFallbackFinite: false,
      importedValueNodes: [],
    });
  }
  return fields;
}

// `error?: never` and `error?: undefined` declare that the field never holds a value: the
// exclusive-or marker of a discriminated variant, not a payload that can drift from its flag.
function isAbsenceMarker(node: Node): boolean {
  return node.type === "TSNeverKeyword" || node.type === "TSUndefinedKeyword";
}

function propertySignatureName(key: Node): string | null {
  if (key.type === "Identifier") return key.name;
  if (key.type === "Literal" && typeof key.value === "string") return key.value;
  return null;
}

function isNullableTypeNode(node: Node): boolean {
  if (node.type === "TSNullKeyword" || node.type === "TSUndefinedKeyword") return true;
  if (node.type === "TSUnionType") {
    return node.types.some((member) => member.type === "TSNullKeyword" || member.type === "TSUndefinedKeyword");
  }
  return false;
}

function isStringLiteralUnionTypeNode(
  node: Node,
  localUnions: ReadonlyMap<string, boolean>,
): boolean {
  if (node.type === "TSUnionType") {
    if (node.types.length < MIN_UNION_LITERALS) return false;
    return node.types.every(
      (member) =>
        member.type === "TSLiteralType" &&
        member.literal.type === "Literal" &&
        typeof member.literal.value === "string",
    );
  }
  if (node.type === "TSTypeReference" && node.typeName.type === "Identifier") {
    return localUnions.get(node.typeName.name) === true;
  }
  return false;
}

function enclosingDeclaredName(node: Node): string | null {
  let current: Node | null = parentOf(node);
  while (current !== null) {
    if (current.type === "VariableDeclarator" && current.id.type === "Identifier") {
      return current.id.name;
    }
    if (current.type === "CallExpression" || current.type === "MemberExpression" || isErasedExpression(current)) {
      current = parentOf(current);
      continue;
    }
    break;
  }
  return null;
}

function analyzeZodObjectProperties(
  objectExpr: ESTree.ObjectExpression,
  source: SourceCode,
  filename: string,
): AnalyzedField[] {
  const fields: AnalyzedField[] = [];
  for (const prop of objectExpr.properties) {
    if (prop.type !== "Property" || prop.computed || prop.kind !== "init") continue;
    const name = getPropertyName(prop);
    if (name === null) continue;
    fields.push(analyzeZodSchemaExpr(name, prop.value, source, filename));
  }
  return fields;
}

interface LocalResolveContext {
  readonly source: SourceCode;
  readonly filename: string;
  readonly importedChecks: ImportedValueCheck[];
  usedRelativeImport: boolean;
}

type ZodWrapper =
  | { readonly kind: "optional" }
  | { readonly kind: "nullable" }
  | { readonly kind: "nullish" }
  | { readonly kind: "nonoptional" }
  | { readonly kind: "default"; readonly defaultArg: Node | null }
  | { readonly kind: "passthrough" };

type FiniteStateResolution = "finite" | "not_finite" | "unresolved";

// `.prefault()` preserves `undefined` in Zod 4's `z.output<this>` (accepts `core.input<this>`),
// so it must not clear `optional` the way `.default()` does.
const ZOD_PASSTHROUGH_METHODS: ReadonlySet<string> = new Set([
  "brand",
  "catch",
  "describe",
  "meta",
  "prefault",
  "readonly",
]);

const NON_FINITE_ZOD_FACTORIES: ReadonlySet<string> = new Set([
  "any",
  "array",
  "base64",
  "base64url",
  "bigint",
  "boolean",
  "cidrv4",
  "cidrv6",
  "cuid",
  "cuid2",
  "date",
  "e164",
  "email",
  "emoji",
  "file",
  "float32",
  "float64",
  "guid",
  "hash",
  "hex",
  "hostname",
  "httpUrl",
  "int",
  "int32",
  "int64",
  "ipv4",
  "ipv6",
  "json",
  "jwt",
  "ksuid",
  "looseObject",
  "looseRecord",
  "mac",
  "map",
  "nan",
  "nanoid",
  "never",
  "null",
  "number",
  "object",
  "partialRecord",
  "promise",
  "record",
  "set",
  "strictObject",
  "string",
  "stringFormat",
  "stringbool",
  "symbol",
  "tuple",
  "uint32",
  "uint64",
  "ulid",
  "undefined",
  "unknown",
  "url",
  "uuid",
  "uuidv4",
  "uuidv6",
  "uuidv7",
  "void",
  "xid",
  "coerce.bigint",
  "coerce.boolean",
  "coerce.date",
  "coerce.number",
  "coerce.string",
  "iso.date",
  "iso.datetime",
  "iso.duration",
  "iso.time",
]);

function analyzeZodSchemaExpr(
  name: string,
  node: Node,
  source: SourceCode,
  filename: string,
): AnalyzedField {
  const { leaf, wrappers } = peelZodWrappers(node, (call) => zodFactory(call.callee, source));
  const { optional, nullable, clearedOptional } = evaluateZodWrappers(wrappers);
  const isBooleanType =
    leaf.type === "CallExpression" && !leaf.optional && zodFactory(leaf.callee, source) === "boolean";

  if (isBooleanType || !STATE_DISCRIMINATOR_NAMES.has(name) || optional || nullable) {
    return {
      name,
      optional,
      nullable,
      isBooleanType,
      isFiniteStringUnion: false,
      unresolvedTypeNode: null,
      unresolvedKind: "zodSchema",
      astFallbackFinite: false,
      importedValueNodes: [],
    };
  }

  const ctx: LocalResolveContext = { source, filename, importedChecks: [], usedRelativeImport: false };
  const state = resolveLocalZodFiniteState(leaf, ctx, clearedOptional, new Set());
  const localFinite = state === "finite" && !ctx.usedRelativeImport;
  const importedFinite = state === "finite" && ctx.usedRelativeImport;
  return {
    name,
    optional,
    nullable,
    isBooleanType: false,
    isFiniteStringUnion: localFinite,
    unresolvedTypeNode: state === "unresolved" || importedFinite ? node : null,
    unresolvedKind: "zodSchema",
    astFallbackFinite: importedFinite,
    importedValueNodes: importedFinite ? ctx.importedChecks : [],
  };
}

function peelZodWrappers(
  node: Node,
  resolveFactory: (call: ESTree.CallExpression) => string | null,
): { readonly leaf: Node; readonly wrappers: readonly ZodWrapper[] } {
  let current = unwrapNonWidening(node);
  const wrappers: ZodWrapper[] = [];

  while (current.type === "CallExpression" && !current.optional) {
    const peeled = peelSingleZodWrapper(current, resolveFactory);
    if (peeled === null) break;
    wrappers.push(peeled.wrapper);
    current = peeled.inner;
  }

  return { leaf: current, wrappers };
}

function peelSingleZodWrapper(
  call: ESTree.CallExpression,
  resolveFactory: (call: ESTree.CallExpression) => string | null,
): { readonly wrapper: ZodWrapper; readonly inner: Node } | null {
  const factory = resolveFactory(call);
  if (factory !== null) {
    const wrapper = standaloneZodWrapper(factory, call);
    if (wrapper === null) return null;
    const first = call.arguments[0];
    if (first === undefined || first.type === "SpreadElement") return null;
    return { wrapper, inner: unwrapNonWidening(first) };
  }

  const method = memberMethodName(call.callee);
  if (method === null) return null;
  const wrapper = methodZodWrapper(method, call);
  if (wrapper === null) return null;
  const callee = unwrapExpression(call.callee) as ESTree.MemberExpression;
  return { wrapper, inner: unwrapNonWidening(callee.object) };
}

function standaloneZodWrapper(factory: string, call: ESTree.CallExpression): ZodWrapper | null {
  switch (factory) {
    case "optional":
    case "exactOptional":
      return { kind: "optional" };
    case "nullable":
      return { kind: "nullable" };
    case "nullish":
      return { kind: "nullish" };
    case "nonoptional":
      return { kind: "nonoptional" };
    case "_default": {
      const arg = call.arguments[1];
      return { kind: "default", defaultArg: arg !== undefined && arg.type !== "SpreadElement" ? arg : null };
    }
    case "prefault":
    case "readonly":
    case "catch":
      return { kind: "passthrough" };
    default:
      return null;
  }
}

function methodZodWrapper(method: string, call: ESTree.CallExpression): ZodWrapper | null {
  switch (method) {
    case "optional":
    case "exactOptional":
      return { kind: "optional" };
    case "nullable":
      return { kind: "nullable" };
    case "nullish":
      return { kind: "nullish" };
    case "nonoptional":
      return { kind: "nonoptional" };
    case "default": {
      const arg = call.arguments[0];
      return { kind: "default", defaultArg: arg !== undefined && arg.type !== "SpreadElement" ? arg : null };
    }
    default:
      return ZOD_PASSTHROUGH_METHODS.has(method) ? { kind: "passthrough" } : null;
  }
}

interface ZodWrapperState {
  readonly optional: boolean;
  readonly nullable: boolean;
  readonly clearedOptional: boolean;
}

function evaluateZodWrappers(wrappers: readonly ZodWrapper[]): ZodWrapperState {
  let optional = false;
  let nullable = false;
  let clearedOptional = false;

  for (let i = wrappers.length - 1; i >= 0; i--) {
    const wrapper = wrappers[i];
    if (wrapper === undefined) continue;
    switch (wrapper.kind) {
      case "optional":
        optional = true;
        break;
      case "nullable":
        nullable = true;
        break;
      case "nullish":
        optional = true;
        nullable = true;
        break;
      case "nonoptional":
        optional = false;
        clearedOptional = true;
        break;
      case "default":
        if (!isUndefinedDefaultArg(wrapper.defaultArg)) {
          optional = false;
          clearedOptional = true;
          if (isNullDefaultArg(wrapper.defaultArg)) nullable = true;
        }
        break;
      case "passthrough":
        break;
    }
  }

  return { optional, nullable, clearedOptional };
}

function isUndefinedDefaultArg(arg: Node | null): boolean {
  if (arg === null) return true;
  const expr = unwrapExpression(arg);
  if (isUndefinedExpression(expr)) return true;
  if (expr.type === "ArrowFunctionExpression") {
    return expr.body.type === "BlockStatement" ? blockOnlyReturnsUndefined(expr.body) : isUndefinedExpression(expr.body);
  }
  if (expr.type === "FunctionExpression") {
    return expr.body !== null && blockOnlyReturnsUndefined(expr.body);
  }
  return false;
}

function isUndefinedExpression(node: Node): boolean {
  const expr = unwrapExpression(node);
  return (expr.type === "Identifier" && expr.name === "undefined") || (expr.type === "UnaryExpression" && expr.operator === "void");
}

function blockOnlyReturnsUndefined(block: ESTree.BlockStatement): boolean {
  if (block.body.length === 0) return true;
  return block.body.every((stmt) => stmt.type === "ReturnStatement" && (stmt.argument === null || isUndefinedExpression(stmt.argument)));
}

function isNullDefaultArg(arg: Node | null): boolean {
  if (arg === null) return false;
  const expr = unwrapExpression(arg);
  if (expr.type === "Literal" && expr.value === null) return true;
  if (expr.type === "ArrowFunctionExpression" && expr.body.type !== "BlockStatement") {
    const body = unwrapExpression(expr.body);
    return body.type === "Literal" && body.value === null;
  }
  return false;
}

function memberMethodName(callee: Node): string | null {
  const expr = unwrapExpression(callee);
  return expr.type === "MemberExpression" && !expr.computed ? getPropertyName(expr) : null;
}

function resolveLocalZodFiniteState(
  node: Node,
  ctx: LocalResolveContext,
  outerClearedOptional: boolean,
  visited: Set<Node>,
): FiniteStateResolution {
  const target = unwrapNonWidening(node);
  if (target.type === "CallExpression" && !target.optional) {
    return resolveLocalZodFiniteCall(target, ctx, outerClearedOptional, visited);
  }
  if (target.type !== "Identifier") return "unresolved";

  const localDecl = resolveLocalConstDecl(ctx.source, target);
  if (localDecl !== null) {
    if (localDecl.hasTypeAnnotation) return "unresolved";
    return resolveLocalConstFiniteState(localDecl.init, ctx, outerClearedOptional, visited);
  }

  const binding = importBinding(ctx.source, target);
  if (binding === null || binding.imported === "*" || binding.imported === "default") return "unresolved";
  const targetPath = relativeModulePath(ctx.filename, binding.source);
  if (targetPath === null) return "unresolved";
  const resolved = resolveRelativeExport(targetPath, binding.imported, new Set());
  if (resolved === null || resolved.hasTypeAnnotation) return "unresolved";
  ctx.usedRelativeImport = true;
  return resolveModuleZodFiniteState(resolved.module, resolved.init, outerClearedOptional, new Set());
}

function resolveLocalZodFiniteCall(
  call: ESTree.CallExpression,
  ctx: LocalResolveContext,
  outerClearedOptional: boolean,
  visited: Set<Node>,
): FiniteStateResolution {
  const factory = zodFactory(call.callee, ctx.source);
  switch (factory) {
    case "enum":
      return resolveLocalZodEnumArg(call, ctx);
    case "nativeEnum":
      return resolveLocalNativeEnumArg(call, ctx.source);
    case "literal":
      return resolveLocalZodLiteralArg(call, ctx);
    case "union":
      return resolveZodStringLiteralUnion(call, (item) => zodFactory(item.callee, ctx.source) === "literal");
    case "pipe":
      return call.arguments.length === 2
        ? resolveLocalPipeOutput(call.arguments[1], ctx, outerClearedOptional, visited)
        : "unresolved";
    case null:
      return isLocalZodMethodPipe(call, ctx.source)
        ? resolveLocalPipeOutput(call.arguments[0], ctx, outerClearedOptional, visited)
        : "unresolved";
    default:
      return NON_FINITE_ZOD_FACTORIES.has(factory) ? "not_finite" : "unresolved";
  }
}

function isLocalZodMethodPipe(call: ESTree.CallExpression, source: SourceCode): boolean {
  if (call.arguments.length !== 1 || memberMethodName(call.callee) !== "pipe") return false;
  const callee = unwrapExpression(call.callee) as ESTree.MemberExpression;
  return zodSchemaChain(callee.object, source) !== null;
}

function resolveLocalPipeOutput(
  outputArg: ESTree.Argument | undefined,
  ctx: LocalResolveContext,
  outerClearedOptional: boolean,
  visited: Set<Node>,
): FiniteStateResolution {
  if (outputArg === undefined || outputArg.type === "SpreadElement") return "unresolved";
  const result = resolveLocalConstFiniteState(outputArg, ctx, outerClearedOptional, visited);
  return result === "finite" ? "finite" : "unresolved";
}

function resolveLocalConstFiniteState(
  localInit: Node,
  ctx: LocalResolveContext,
  outerClearedOptional: boolean,
  visited: Set<Node>,
): FiniteStateResolution {
  if (visited.has(localInit)) return "unresolved";
  visited.add(localInit);
  const { leaf, wrappers } = peelZodWrappers(localInit, (call) => zodFactory(call.callee, ctx.source));
  const inner = evaluateZodWrappers(wrappers);
  if (inner.nullable || (inner.optional && !outerClearedOptional)) return "not_finite";
  return resolveLocalZodFiniteState(leaf, ctx, outerClearedOptional || inner.clearedOptional, visited);
}

function resolveLocalNativeEnumArg(call: ESTree.CallExpression, source: SourceCode): FiniteStateResolution {
  const first = call.arguments[0];
  if (first === undefined || first.type === "SpreadElement") return "unresolved";
  const arg = unwrapNonWidening(first);
  return arg.type === "Identifier" ? resolveLocalTsEnum(source, arg) : "unresolved";
}

function resolveLocalTsEnum(source: SourceCode, identifier: Identifier): FiniteStateResolution {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  const definition = variable?.defs.length === 1 ? variable.defs[0]?.node : undefined;
  if (definition?.type !== "TSEnumDeclaration") return "unresolved";

  const distinctValues = new Set<string | number>();
  let nextNumeric: number | null = 0;

  for (const member of definition.body.members) {
    const init = member.initializer;
    if (init == null) {
      if (nextNumeric === null) return "unresolved";
      distinctValues.add(nextNumeric);
      nextNumeric += 1;
      continue;
    }
    const staticVal = staticEnumMemberValue(init);
    if (staticVal === null) return "unresolved";
    distinctValues.add(staticVal);
    nextNumeric = typeof staticVal === "number" ? staticVal + 1 : null;
  }

  return distinctValues.size >= MIN_UNION_LITERALS ? "finite" : "not_finite";
}

function staticEnumMemberValue(node: Node): string | number | null {
  const expr = unwrapNonWidening(node);
  if (expr.type === "Literal" && (typeof expr.value === "string" || typeof expr.value === "number")) {
    return expr.value;
  }
  if (
    expr.type === "UnaryExpression" &&
    (expr.operator === "-" || expr.operator === "+") &&
    expr.argument.type === "Literal" &&
    typeof expr.argument.value === "number"
  ) {
    return expr.operator === "-" ? -expr.argument.value : expr.argument.value;
  }
  return null;
}

function resolveLocalZodLiteralArg(call: ESTree.CallExpression, ctx: LocalResolveContext): FiniteStateResolution {
  const first = call.arguments[0];
  if (first === undefined || first.type === "SpreadElement") return "unresolved";
  const arg = unwrapNonWidening(first);
  if (arg.type === "Literal") return "not_finite";
  return resolveLocalStringCollectionArg(arg, ctx);
}

function resolveLocalZodEnumArg(call: ESTree.CallExpression, ctx: LocalResolveContext): FiniteStateResolution {
  const first = call.arguments[0];
  if (first === undefined || first.type === "SpreadElement") return "unresolved";
  const arg = unwrapNonWidening(first);
  const collection = resolveLocalStringCollectionArg(arg, ctx);
  if (collection !== "unresolved") return collection;
  return arg.type === "Identifier" ? resolveLocalTsEnum(ctx.source, arg) : "unresolved";
}

function resolveLocalStringCollectionArg(arg: Node, ctx: LocalResolveContext): FiniteStateResolution {
  if (arg.type === "ArrayExpression") {
    const values = new Set<string>();
    return classifyDistinctStrings(collectLocalArrayStrings(arg, ctx, values, 0), values);
  }
  if (arg.type !== "Identifier") return "unresolved";
  return resolveLocalConstArrayIdentifier(arg, ctx, 0);
}

function resolveLocalConstArrayIdentifier(
  ident: Identifier,
  ctx: LocalResolveContext,
  depth: number,
): FiniteStateResolution {
  if (depth >= MAX_RESOLVE_DEPTH) return "unresolved";
  const localDecl = resolveLocalConstDecl(ctx.source, ident);
  if (localDecl !== null) {
    if (localDecl.hasTypeAnnotation || !hasConstAssertion(localDecl.init)) return "unresolved";
    const unwrapped = unwrapNonWidening(localDecl.init);
    if (unwrapped.type !== "ArrayExpression") return "unresolved";
    const values = new Set<string>();
    return classifyDistinctStrings(collectLocalArrayStrings(unwrapped, ctx, values, depth + 1), values);
  }

  const binding = importBinding(ctx.source, ident);
  if (binding === null || binding.imported === "*" || binding.imported === "default") return "unresolved";
  const targetPath = relativeModulePath(ctx.filename, binding.source);
  if (targetPath === null) return "unresolved";
  const resolved = resolveRelativeExport(targetPath, binding.imported, new Set());
  if (resolved === null || resolved.hasTypeAnnotation || !hasConstAssertion(resolved.init)) return "unresolved";
  const unwrapped = unwrapNonWidening(resolved.init);
  if (unwrapped.type !== "ArrayExpression") return "unresolved";
  ctx.usedRelativeImport = true;
  ctx.importedChecks.push({ node: ident, kind: "stringArray" });
  const values = new Set<string>();
  return classifyDistinctStrings(collectModuleArrayStrings(resolved.module, unwrapped, values, new Set(), depth + 1), values);
}

function collectLocalArrayStrings(
  array: ESTree.ArrayExpression,
  ctx: LocalResolveContext,
  values: Set<string>,
  depth: number,
): boolean {
  if (depth >= MAX_RESOLVE_DEPTH) return false;
  for (const el of array.elements) {
    if (el === null) return false;
    const ok = el.type === "SpreadElement"
      ? collectLocalSpreadStrings(el.argument, ctx, values, depth + 1)
      : collectLocalSingleString(el, ctx, values);
    if (!ok) return false;
  }
  return true;
}

function collectLocalSpreadStrings(
  argument: Node,
  ctx: LocalResolveContext,
  values: Set<string>,
  depth: number,
): boolean {
  const target = unwrapNonWidening(argument);
  if (target.type === "ArrayExpression") return collectLocalArrayStrings(target, ctx, values, depth);
  if (target.type !== "Identifier") return false;
  const localDecl = resolveLocalConstDecl(ctx.source, target);
  if (localDecl !== null) {
    if (localDecl.hasTypeAnnotation || !hasConstAssertion(localDecl.init)) return false;
    const unwrapped = unwrapNonWidening(localDecl.init);
    return unwrapped.type === "ArrayExpression" && collectLocalArrayStrings(unwrapped, ctx, values, depth);
  }
  const binding = importBinding(ctx.source, target);
  if (binding === null || binding.imported === "*" || binding.imported === "default") return false;
  const targetPath = relativeModulePath(ctx.filename, binding.source);
  if (targetPath === null) return false;
  const resolved = resolveRelativeExport(targetPath, binding.imported, new Set());
  if (resolved === null || resolved.hasTypeAnnotation || !hasConstAssertion(resolved.init)) return false;
  const unwrapped = unwrapNonWidening(resolved.init);
  if (unwrapped.type !== "ArrayExpression") return false;
  ctx.usedRelativeImport = true;
  ctx.importedChecks.push({ node: target, kind: "spreadStringArray" });
  return collectModuleArrayStrings(resolved.module, unwrapped, values, new Set(), depth);
}

function collectLocalSingleString(element: Node, ctx: LocalResolveContext, values: Set<string>): boolean {
  const item = unwrapNonWidening(element);
  if (item.type === "Literal" && typeof item.value === "string") {
    values.add(item.value);
    return true;
  }
  if (item.type !== "Identifier") return false;
  const localDecl = resolveLocalConstDecl(ctx.source, item);
  if (localDecl !== null) {
    if (localDecl.hasTypeAnnotation) return false;
    const unwrapped = unwrapNonWidening(localDecl.init);
    if (unwrapped.type !== "Literal" || typeof unwrapped.value !== "string") return false;
    values.add(unwrapped.value);
    return true;
  }
  const binding = importBinding(ctx.source, item);
  if (binding === null || binding.imported === "*" || binding.imported === "default") return false;
  const targetPath = relativeModulePath(ctx.filename, binding.source);
  if (targetPath === null) return false;
  const resolved = resolveRelativeExport(targetPath, binding.imported, new Set());
  if (resolved === null || resolved.hasTypeAnnotation) return false;
  const unwrapped = unwrapNonWidening(resolved.init);
  if (unwrapped.type !== "Literal" || typeof unwrapped.value !== "string") return false;
  ctx.usedRelativeImport = true;
  ctx.importedChecks.push({ node: item, kind: "stringLiteral" });
  values.add(unwrapped.value);
  return true;
}

interface LocalConstDecl {
  readonly init: Node;
  readonly hasTypeAnnotation: boolean;
}

function resolveLocalConstDecl(source: SourceCode, identifier: Identifier): LocalConstDecl | null {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable === null || variable.defs.length !== 1) return null;
  const declaration = variable.defs[0]?.node;
  if (
    declaration?.type !== "VariableDeclarator" ||
    declaration.id.type !== "Identifier" ||
    !isConstDeclaration(parentOf(declaration)) ||
    declaration.init === null ||
    !stableValueBinding(variable)
  ) {
    return null;
  }
  return { init: declaration.init, hasTypeAnnotation: declaration.id.typeAnnotation != null };
}

function constAssertionExpression(node: Node): Node | null {
  if (
    (node.type === "TSAsExpression" || node.type === "TSTypeAssertion") &&
    node.typeAnnotation.type === "TSTypeReference" &&
    node.typeAnnotation.typeName.type === "Identifier" &&
    node.typeAnnotation.typeName.name === "const"
  ) {
    return node.expression;
  }
  return null;
}

/** Peel only `satisfies` and `as const` — never strip widening `as T` / `<T>` casts. */
function unwrapNonWidening(node: Node): Node {
  let current = node;
  for (;;) {
    if (current.type === "TSSatisfiesExpression") {
      current = current.expression;
      continue;
    }
    const inner = constAssertionExpression(current);
    if (inner !== null) {
      current = inner;
      continue;
    }
    return current;
  }
}

/** Whether the expression's outermost assertion (ignoring `satisfies`) is `as const`. */
function hasConstAssertion(node: Node): boolean {
  let current = node;
  while (current.type === "TSSatisfiesExpression") {
    current = current.expression;
  }
  return constAssertionExpression(current) !== null;
}

function classifyDistinctStrings(resolved: boolean, values: ReadonlySet<string>): FiniteStateResolution {
  if (!resolved) return "unresolved";
  return values.size >= MIN_UNION_LITERALS ? "finite" : "not_finite";
}

interface ResolvedModuleBinding {
  readonly module: RelativeModule;
  readonly init: Node;
  readonly hasTypeAnnotation: boolean;
}

function resolveRelativeExport(
  modulePath: string,
  exportName: string,
  visited: Set<string>,
): ResolvedModuleBinding | null {
  if (visited.size >= MAX_RESOLVE_DEPTH) return null;
  const key = `${modulePath}#${exportName}`;
  if (visited.has(key)) return null;
  visited.add(key);

  const mod = relativeModule(modulePath);
  if (mod === null) return null;
  const exported = mod.exports.get(exportName);
  if (exported === undefined) return null;
  if (typeof exported !== "string") {
    return resolveRelativeExport(exported.path, exported.imported, visited);
  }
  return resolveModuleLocalBinding(mod, exported, visited);
}

function resolveModuleLocalBinding(
  mod: RelativeModule,
  localName: string,
  visited: Set<string>,
): ResolvedModuleBinding | null {
  if (visited.size >= MAX_RESOLVE_DEPTH) return null;
  const key = `${mod.path}@${localName}`;
  if (visited.has(key)) return null;
  visited.add(key);

  const init = mod.constants.get(localName);
  if (init !== undefined) {
    const hasTypeAnnotation = mod.annotatedConstants.has(localName);
    if (hasTypeAnnotation) return { module: mod, init, hasTypeAnnotation: true };
    const unwrapped = unwrapNonWidening(init);
    if (unwrapped.type === "Identifier") {
      const chained = resolveModuleLocalBinding(mod, unwrapped.name, visited);
      if (chained !== null) return chained;
    }
    return { module: mod, init, hasTypeAnnotation: false };
  }
  const imp = mod.imports.get(localName);
  if (imp !== undefined) {
    return resolveRelativeExport(imp.path, imp.imported, visited);
  }
  return null;
}

function moduleZodFactory(call: ESTree.CallExpression, zodNames: ReadonlySet<string>): string | null {
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || callee.computed || callee.optional) return null;
  const receiver = unwrapExpression(callee.object);
  if (receiver.type !== "Identifier" || !zodNames.has(receiver.name)) return null;
  return getPropertyName(callee);
}

function resolveModuleZodFiniteState(
  mod: RelativeModule,
  init: Node,
  outerClearedOptional: boolean,
  visited: Set<string>,
): FiniteStateResolution {
  const { leaf, wrappers } = peelZodWrappers(init, (call) => moduleZodFactory(call, mod.zodNames));
  const inner = evaluateZodWrappers(wrappers);
  if (inner.nullable || (inner.optional && !outerClearedOptional)) return "not_finite";
  if (leaf.type !== "CallExpression" || leaf.optional) return "unresolved";

  const factory = moduleZodFactory(leaf, mod.zodNames);
  const cleared = outerClearedOptional || inner.clearedOptional;
  switch (factory) {
    case "enum":
      return resolveModuleZodEnumArg(mod, leaf, visited);
    case "literal":
      return resolveModuleZodLiteralArg(mod, leaf, visited);
    case "union":
      return resolveZodStringLiteralUnion(leaf, (item) => moduleZodFactory(item, mod.zodNames) === "literal");
    case "pipe":
      return leaf.arguments.length === 2 ? resolveModulePipeOutput(mod, leaf.arguments[1], cleared, visited) : "unresolved";
    case null:
      return isModuleZodMethodPipe(leaf, mod.zodNames)
        ? resolveModulePipeOutput(mod, leaf.arguments[0], cleared, visited)
        : "unresolved";
    default:
      return NON_FINITE_ZOD_FACTORIES.has(factory) ? "not_finite" : "unresolved";
  }
}

function isModuleZodMethodPipe(call: ESTree.CallExpression, zodNames: ReadonlySet<string>): boolean {
  if (call.arguments.length !== 1 || memberMethodName(call.callee) !== "pipe") return false;
  let current = unwrapNonWidening((unwrapExpression(call.callee) as ESTree.MemberExpression).object);
  while (current.type === "CallExpression" && !current.optional) {
    if (moduleZodFactory(current, zodNames) !== null) return true;
    const callee = unwrapExpression(current.callee);
    if (callee.type !== "MemberExpression" || callee.optional) return false;
    current = unwrapNonWidening(callee.object);
  }
  return false;
}

function resolveModulePipeOutput(
  mod: RelativeModule,
  outArg: ESTree.Argument | undefined,
  clearedOptional: boolean,
  visited: Set<string>,
): FiniteStateResolution {
  if (outArg === undefined || outArg.type === "SpreadElement") return "unresolved";
  const result = resolveModuleZodFiniteState(mod, outArg, clearedOptional, visited);
  return result === "finite" ? "finite" : "unresolved";
}

function resolveModuleZodLiteralArg(
  mod: RelativeModule,
  call: ESTree.CallExpression,
  visited: Set<string>,
): FiniteStateResolution {
  const first = call.arguments[0];
  if (first === undefined || first.type === "SpreadElement") return "unresolved";
  const arg = unwrapNonWidening(first);
  if (arg.type === "Literal") return "not_finite";
  return resolveModuleZodEnumArg(mod, call, visited);
}

function resolveModuleZodEnumArg(
  mod: RelativeModule,
  call: ESTree.CallExpression,
  visited: Set<string>,
): FiniteStateResolution {
  const first = call.arguments[0];
  if (first === undefined || first.type === "SpreadElement") return "unresolved";
  const arg = unwrapNonWidening(first);
  if (arg.type === "ArrayExpression") {
    const values = new Set<string>();
    return classifyDistinctStrings(collectModuleArrayStrings(mod, arg, values, visited, 0), values);
  }
  if (arg.type !== "Identifier") return "unresolved";

  const resolvedArg = resolveModuleLocalBinding(mod, arg.name, visited);
  if (resolvedArg === null || resolvedArg.hasTypeAnnotation || !hasConstAssertion(resolvedArg.init)) return "unresolved";
  const unwrappedArg = unwrapNonWidening(resolvedArg.init);
  if (unwrappedArg.type !== "ArrayExpression") return "unresolved";
  const values = new Set<string>();
  return classifyDistinctStrings(
    collectModuleArrayStrings(resolvedArg.module, unwrappedArg, values, visited, 1),
    values,
  );
}

function collectModuleArrayStrings(
  mod: RelativeModule,
  array: ESTree.ArrayExpression,
  values: Set<string>,
  visited: Set<string>,
  depth: number,
): boolean {
  if (depth >= MAX_RESOLVE_DEPTH) return false;
  for (const el of array.elements) {
    if (el === null) return false;
    const ok = el.type === "SpreadElement"
      ? collectModuleSpreadStrings(mod, el.argument, values, visited, depth + 1)
      : collectModuleSingleString(mod, el, values, visited);
    if (!ok) return false;
  }
  return true;
}

function collectModuleSpreadStrings(
  mod: RelativeModule,
  argument: Node,
  values: Set<string>,
  visited: Set<string>,
  depth: number,
): boolean {
  const target = unwrapNonWidening(argument);
  if (target.type === "ArrayExpression") return collectModuleArrayStrings(mod, target, values, visited, depth);
  if (target.type !== "Identifier") return false;
  const resolved = resolveModuleLocalBinding(mod, target.name, new Set(visited));
  if (resolved === null || resolved.hasTypeAnnotation || !hasConstAssertion(resolved.init)) return false;
  const unwrapped = unwrapNonWidening(resolved.init);
  return unwrapped.type === "ArrayExpression" && collectModuleArrayStrings(resolved.module, unwrapped, values, visited, depth);
}

function collectModuleSingleString(
  mod: RelativeModule,
  element: Node,
  values: Set<string>,
  visited: Set<string>,
): boolean {
  const item = unwrapNonWidening(element);
  if (item.type === "Literal" && typeof item.value === "string") {
    values.add(item.value);
    return true;
  }
  if (item.type !== "Identifier") return false;
  const resolved = resolveModuleLocalBinding(mod, item.name, new Set(visited));
  if (resolved === null || resolved.hasTypeAnnotation) return false;
  const unwrapped = unwrapNonWidening(resolved.init);
  if (unwrapped.type !== "Literal" || typeof unwrapped.value !== "string") return false;
  values.add(unwrapped.value);
  return true;
}

function resolveZodStringLiteralUnion(
  call: ESTree.CallExpression,
  isLiteralCall: (item: ESTree.CallExpression) => boolean,
): FiniteStateResolution {
  const first = call.arguments[0];
  if (first === undefined || first.type === "SpreadElement") return "unresolved";
  const arg = unwrapNonWidening(first);
  if (arg.type !== "ArrayExpression") return "unresolved";
  const values = new Set<string>();
  for (const el of arg.elements) {
    if (el === null || el.type === "SpreadElement") return "unresolved";
    const item = unwrapNonWidening(el);
    if (item.type !== "CallExpression" || !isLiteralCall(item)) return "unresolved";
    const litArg = item.arguments[0];
    if (litArg === undefined || litArg.type === "SpreadElement") return "unresolved";
    const unwrappedLit = unwrapNonWidening(litArg);
    if (unwrappedLit.type !== "Literal" || typeof unwrappedLit.value !== "string") return "unresolved";
    values.add(unwrappedLit.value);
  }
  return values.size >= MIN_UNION_LITERALS ? "finite" : "not_finite";
}
