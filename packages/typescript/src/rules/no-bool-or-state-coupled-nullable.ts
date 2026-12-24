/**
 * @fileoverview no-bool-or-state-coupled-nullable — model boolean or state-coupled nullable fields as a discriminated union.
 */

import type { Type } from "tsrs/sync";

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { nativeTypes, type NativeTypes, unionMembers } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";
import { tsrsServices } from "../utils/tsrs-services.js";
import { isZodModule } from "../utils/zod.js";
import { importBinding } from "./_import-binding.js";

const NAME = "no-bool-or-state-coupled-nullable";
const MAX_SOURCE_LENGTH = 200_000;
const MIN_LIFECYCLE_FIELDS = 2;
const MIN_UNION_LITERALS = 2;

const EXEMPT_TYPE_NAME_RE =
  /(?:Props|Patch|Update|Filter|Filters|QueryParams|SearchParams|Options|Config|Settings|Draft|FormValues|FormData|Row|DbRow|TableRow|Entity|WireRow|RecordRow)$/u;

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

interface AnalyzedField {
  readonly name: string;
  readonly optional: boolean;
  readonly nullable: boolean;
  readonly isBooleanType: boolean;
  readonly isFiniteStringUnion: boolean;
  readonly unresolvedTypeNode: Node | null;
}

interface PendingStateCandidate {
  readonly reportNode: Node;
  readonly stateFieldName: string;
  readonly stateTypeNode: Node;
  readonly lifecycleFieldNames: readonly string[];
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
    let zodFiniteSchemas = new Set<string>();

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

      // Defer imported/referenced status types to tsrs in Program:exit.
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
          lifecycleFieldNames: lifecycleSlots.map((field) => field.name),
        });
      }
    }

    return {
      before() {
        typeAliasUnions = new Map<string, boolean>();
        zodFiniteSchemas = new Set<string>();
        pendingStateCandidates = [];
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        if (source.text.length > MAX_SOURCE_LENGTH || isTestFile(file) || isGeneratedFile(file, source.text)) {
          return false;
        }
        collectLocalStringLiteralUnions(source.ast, typeAliasUnions);
        collectLocalZodFiniteSchemas(source, zodFiniteSchemas);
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
        if (!isProducedInlineShape(node)) return;
        evaluateShape(node, null, analyzeTypeMembers(node.members, typeAliasUnions));
      },
      CallExpression(node: ESTree.CallExpression) {
        const zodObject = extractZodObjectCall(node, context.sourceCode);
        if (zodObject === null) return;
        const fields = analyzeZodObjectProperties(zodObject, zodFiniteSchemas);
        evaluateShape(node.callee, enclosingDeclaredName(node), fields);
      },
      "Program:exit"() {
        if (pendingStateCandidates.length === 0) return;
        const tsrs = tsrsServices(context);
        if (tsrs === null) return;
        const matched = tsrs.run((file) => {
          const native = nativeTypes(file);
          return pendingStateCandidates.map((candidate) =>
            isFiniteStringUnionTsrsNode(native, candidate.stateTypeNode),
          );
        });
        if (matched === null) return;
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

// An unnamed shape is judged only where this code produces the value: a function's own return type
// or the type argument of `useState`. A parameter or property annotation often names just the
// fields it reads from someone else's object, such as a query result, so it is left alone.
function isProducedInlineShape(literal: ESTree.TSTypeLiteral): boolean {
  let current: Node | null = parentOf(literal);
  while (current !== null) {
    switch (current.type) {
      case "TSUnionType":
      case "TSArrayType":
      case "TSParenthesizedType":
      case "TSTypeOperator":
      case "TSTypeParameterInstantiation":
        break;
      case "TSTypeReference":
        if (current.typeName.type !== "Identifier" || !TRANSPARENT_WRAPPER_NAMES.has(current.typeName.name)) return false;
        break;
      case "CallExpression":
        return isUseStateCallee(current.callee);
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

function isUseStateCallee(callee: Node): boolean {
  const target = unwrapExpression(callee);
  if (target.type === "Identifier") return target.name === "useState";
  return target.type === "MemberExpression" && !target.computed && getPropertyName(target) === "useState";
}

function isFiniteStringUnionTsrsNode(native: NativeTypes, node: Node): boolean {
  const tsNode = native.outerNode(node);
  if (tsNode === undefined) return false;
  const type = native.checker.getTypeAtLocation(tsNode);
  return isFiniteStringUnionType(native, type);
}

function isFiniteStringUnionType(native: NativeTypes, type: Type): boolean {
  const flags = native.sync.TypeFlags;
  if ((type.flags & (flags.Any | flags.Unknown | flags.Never)) !== 0) return false;
  const members = unionMembers(type);
  if (members.length < MIN_UNION_LITERALS) return false;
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

function extractZodObjectCall(call: ESTree.CallExpression, source: SourceCode): ESTree.ObjectExpression | null {
  if (call.optional || call.arguments.length < 1) return null;
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || callee.computed) return null;
  const method = getPropertyName(callee);
  if (method !== "object" && method !== "strictObject" && method !== "looseObject") return null;
  const receiver = unwrapExpression(callee.object);
  if (receiver.type !== "Identifier") return null;
  const binding = importBinding(source, receiver);
  if (binding === null || !isZodModule(binding.source)) return null;
  const firstArg = call.arguments[0];
  if (firstArg === undefined || firstArg.type === "SpreadElement") return null;
  const shape = unwrapExpression(firstArg);
  return shape.type === "ObjectExpression" ? shape : null;
}

function enclosingDeclaredName(node: Node): string | null {
  let current: Node | null = parentOf(node);
  while (current !== null) {
    if (current.type === "VariableDeclarator" && current.id.type === "Identifier") {
      return current.id.name;
    }
    if (current.type === "CallExpression" || current.type === "MemberExpression") {
      current = parentOf(current);
      continue;
    }
    break;
  }
  return null;
}

function collectLocalZodFiniteSchemas(source: SourceCode, names: Set<string>): void {
  for (const stmt of source.ast.body) {
    const decl = stmt.type === "ExportNamedDeclaration" ? stmt.declaration : stmt;
    if (decl?.type !== "VariableDeclaration" || decl.kind !== "const") continue;
    for (const declarator of decl.declarations) {
      if (declarator.id.type === "Identifier" && declarator.init !== null && isZodFiniteSchemaCall(declarator.init, source)) {
        names.add(declarator.id.name);
      }
    }
  }
}

function isZodFiniteSchemaCall(node: Node, source: SourceCode): boolean {
  const call = unwrapExpression(node);
  if (call.type !== "CallExpression") return false;
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || callee.computed) return false;
  const method = getPropertyName(callee);
  const finite = (method === "enum" && isZodEnumWithMultipleLiterals(call)) || (method === "union" && isZodStringLiteralUnion(call));
  if (!finite) return false;
  const receiver = unwrapExpression(callee.object);
  if (receiver.type !== "Identifier") return false;
  const binding = importBinding(source, receiver);
  return binding !== null && isZodModule(binding.source);
}

function analyzeZodObjectProperties(objectExpr: ESTree.ObjectExpression, localFinite: ReadonlySet<string>): AnalyzedField[] {
  const fields: AnalyzedField[] = [];
  for (const prop of objectExpr.properties) {
    if (prop.type !== "Property" || prop.computed || prop.kind !== "init") continue;
    const name = getPropertyName(prop);
    if (name === null) continue;
    const summary = analyzeZodSchemaExpr(prop.value, localFinite);
    fields.push({ name, ...summary, unresolvedTypeNode: null });
  }
  return fields;
}

interface ZodFieldSummary {
  readonly optional: boolean;
  readonly nullable: boolean;
  readonly isBooleanType: boolean;
  readonly isFiniteStringUnion: boolean;
}

const ZOD_PASSTHROUGH_METHODS: ReadonlySet<string> = new Set(["default", "describe", "meta", "readonly"]);

function analyzeZodSchemaExpr(node: Node, localFinite: ReadonlySet<string>): ZodFieldSummary {
  let current = unwrapExpression(node);
  let optional = false;
  let nullable = false;

  while (current.type === "CallExpression") {
    const method = memberMethodName(current.callee);
    if (method === null) break;
    if (isZodNullabilityWrapper(method)) {
      if (method === "optional" || method === "nullish") optional = true;
      if (method === "nullable" || method === "nullish") nullable = true;
      current = unwrapExpression((unwrapExpression(current.callee) as ESTree.MemberExpression).object);
      continue;
    }
    return classifyZodLeafMethod(method, current, { optional, nullable });
  }

  const isFiniteStringUnion = current.type === "Identifier" && localFinite.has(current.name);
  return { optional, nullable, isBooleanType: false, isFiniteStringUnion };
}

function memberMethodName(callee: Node): string | null {
  const expr = unwrapExpression(callee);
  return expr.type === "MemberExpression" && !expr.computed ? getPropertyName(expr) : null;
}

function isZodNullabilityWrapper(method: string): boolean {
  return method === "optional" || method === "nullable" || method === "nullish" || ZOD_PASSTHROUGH_METHODS.has(method);
}

function classifyZodLeafMethod(
  method: string,
  call: ESTree.CallExpression,
  nullability: { readonly optional: boolean; readonly nullable: boolean },
): ZodFieldSummary {
  const { optional, nullable } = nullability;
  if (method === "boolean") {
    return { optional, nullable, isBooleanType: true, isFiniteStringUnion: false };
  }
  const isFiniteStringUnion =
    (method === "enum" && isZodEnumWithMultipleLiterals(call)) ||
    (method === "union" && isZodStringLiteralUnion(call));
  return { optional, nullable, isBooleanType: false, isFiniteStringUnion };
}

function isZodEnumWithMultipleLiterals(call: ESTree.CallExpression): boolean {
  const first = call.arguments[0];
  if (first === undefined || first.type === "SpreadElement") return false;
  const arg = unwrapExpression(first);
  return arg.type === "ArrayExpression" && arg.elements.length >= MIN_UNION_LITERALS;
}

function isZodStringLiteralUnion(call: ESTree.CallExpression): boolean {
  const first = call.arguments[0];
  if (first === undefined || first.type === "SpreadElement") return false;
  const arg = unwrapExpression(first);
  if (arg.type !== "ArrayExpression" || arg.elements.length < MIN_UNION_LITERALS) return false;
  return arg.elements.every((el) => {
    if (el === null || el.type === "SpreadElement") return false;
    const item = unwrapExpression(el);
    if (item.type !== "CallExpression") return false;
    const callee = unwrapExpression(item.callee);
    if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "literal") return false;
    const litArg = item.arguments[0];
    return litArg !== undefined && litArg.type === "Literal" && typeof litArg.value === "string";
  });
}
