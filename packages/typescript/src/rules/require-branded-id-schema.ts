/** @fileoverview require-branded-id-schema — preserve identifier roles at Zod parse boundaries. */

import type { IntersectionType, Type } from "tsrs/sync";

import { defineRule, type Context, type ESTree, type Identifier, type Node, type ObjectPropertyNode, type SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { type NativeTypes, nativeTypes, type TsNode } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { hasSideEffect } from "../utils/has-side-effect.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isGeneratedFile } from "../utils/paths.js";
import { stableConstInitializer, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { type TsrsRequest, tsrsServices } from "../utils/tsrs-services.js";
import { identifierRole } from "./_nominal-id-roles.js";
import { type ModuleImport, type RelativeModule, relativeModule, relativeModulePath } from "./_relative-module.js";
import { zodExtensionShape, zodFactory, zodImportName, zodObjectFields, zodObjectShape } from "./_zod-schema.js";
import {
  cachedIsAssignable,
  cachedPropertyMap,
  cachedUnionMembers,
  ensureProperties,
  ensureSymbolTypes,
  ensureUnions,
  ensureZodContracts,
  getTypesAtLocations,
  zodTypeCache,
} from "./_zod-tsrs-cache.js";

const NAME = "require-branded-id-schema";
const DESCRIPTION = "Brand Zod identifier schemas so validated identifiers retain their domain.";
const SCHEMA_SUFFIX = "Schema";
const PLURAL_ID_NAME = /(?:Ids|_ids)$/u;
const MAX_ALIAS_DEPTH = 8;
const NUMBER_FACTORIES: ReadonlySet<string> = new Set([
  "number", "coerce.number", "int", "int32", "uint32", "int64", "uint64",
]);
const STRING_FACTORIES: ReadonlySet<string> = new Set([
  "string", "coerce.string", "uuid", "guid", "uuidv4", "uuidv6", "uuidv7",
  "nanoid", "cuid", "cuid2", "ulid", "xid", "ksuid",
]);
const NON_SCALAR_FACTORIES: ReadonlySet<string> = new Set([
  "object", "strictObject", "looseObject",
  "bigint", "coerce.bigint",
  "boolean", "coerce.boolean", "stringbool",
  "date", "coerce.date", "instanceof",
  "array", "tuple", "record", "looseRecord", "partialRecord", "map", "set",
  "enum", "nativeEnum", "literal", "templateLiteral", "discriminatedUnion",
  "file", "symbol", "null", "undefined", "void", "never", "nan",
]);
const RAW_ZOD_WRAPPER_TYPES: ReadonlySet<string> = new Set([
  "ZodOptional", "ZodNullable", "ZodDefault", "ZodReadonly", "ZodCatch", "ZodNonOptional", "ZodPrefault",
]);
const WRAPPER_FACTORIES: ReadonlySet<string> = new Set([
  "_default", "catch", "default", "nonoptional", "nullable", "nullish", "optional", "prefault", "readonly",
]);
const SCALAR_METHODS: ReadonlySet<string> = new Set([
  ...STRING_FACTORIES,
  "min", "max", "length", "nonempty", "regex", "includes", "startsWith", "endsWith",
  "lowercase", "uppercase", "trim", "normalize", "toLowerCase", "toUpperCase",
  "int", "gt", "gte", "lt", "lte", "positive", "nonnegative", "negative",
  "nonpositive", "multipleOf", "step", "finite", "safe",
  "optional", "nonoptional", "nullable", "nullish", "default", "prefault", "catch", "readonly",
  "refine", "superRefine", "check", "describe", "meta", "overwrite",
]);
const STRING_TRANSFORM_METHODS: ReadonlySet<string> = new Set([
  "trim", "trimStart", "trimEnd", "toLowerCase", "toUpperCase",
  "toLocaleLowerCase", "toLocaleUpperCase", "normalize",
]);
const RAW_ZOD_SCALAR_TYPES: ReadonlySet<string> = new Set([
  "ZodString", "ZodUUID", "ZodGUID", "ZodNumber", "ZodInt",
]);

type Carrier = "string" | "number";
type BrandedCarrier = Carrier | "unknown" | "non-scalar";

type SchemaClassification =
  | { readonly kind: "raw"; readonly carrier: Carrier }
  | { readonly kind: "branded"; readonly carrier: BrandedCarrier }
  | { readonly kind: "non-scalar" }
  | { readonly kind: "pending-transform"; readonly node: Node; readonly branded: boolean };

interface RawField {
  readonly carrier: Carrier;
  readonly key: Node;
  readonly role: string;
}

interface BrandedField {
  readonly carrier: BrandedCarrier;
  readonly node: Node;
  readonly role: string;
}

type ShapeField =
  | { readonly kind: "raw"; readonly field: RawField }
  | { readonly kind: "branded"; readonly name: string; readonly field: BrandedField }
  | { readonly kind: "pending-transform"; readonly key: Node; readonly node: Node; readonly role: string; readonly branded: boolean };

interface PendingDeclarator {
  readonly id: Identifier;
  readonly init: Node;
}

function schemaRole(name: string): string | undefined {
  if (!name.endsWith(SCHEMA_SUFFIX)) return undefined;
  const stem = name.slice(0, -SCHEMA_SUFFIX.length);
  return PLURAL_ID_NAME.test(stem) ? undefined : identifierRole(stem);
}

function scalarSchema(input: Node, context: Context, aliasDepth = 0): SchemaClassification | undefined {
  const source = context.sourceCode;
  let node = unwrapExpression(input);
  let branded = false;
  while (node.type === "CallExpression" && !node.optional) {
    const callee = unwrapExpression(node.callee);
    const factory = zodFactory(callee, source);
    if (factory !== null) {
      const scalar = classifyScalarFactory(node, factory, branded);
      if (scalar !== undefined) return scalar;
      const unwrapped = unwrapWrapperArgument(node, factory);
      if (unwrapped === undefined) return undefined;
      node = unwrapped;
      continue;
    }
    const step = stepScalarMethodCall(node, callee, input, context, branded, aliasDepth);
    if (step.kind === "done") return step.classification;
    branded = step.branded;
    node = step.receiver;
  }
  return node.type === "Identifier"
    ? classifyScalarReference(node, context, { branded, aliasDepth, root: input })
    : undefined;
}

function stepScalarMethodCall(
  call: ESTree.CallExpression,
  callee: Node,
  root: Node,
  context: Context,
  branded: boolean,
  aliasDepth: number,
): { readonly kind: "done"; readonly classification: SchemaClassification | undefined } | { readonly kind: "continue"; readonly receiver: Node; readonly branded: boolean } {
  if (callee.type !== "MemberExpression" || callee.optional) return { kind: "done", classification: undefined };
  const method = getPropertyName(callee);
  switch (method) {
    case "brand":
      return { kind: "continue", receiver: unwrapExpression(callee.object), branded: true };
    case "array":
      return { kind: "done", classification: { kind: "non-scalar" } };
    case "pipe":
      return { kind: "done", classification: classifyPipe(call, root, context, branded, aliasDepth) };
    case "transform":
      return { kind: "done", classification: classifyTransform(call, callee.object, root, context, branded, aliasDepth) };
    default:
      if (method === null || !SCALAR_METHODS.has(method)) return { kind: "done", classification: undefined };
      return { kind: "continue", receiver: unwrapExpression(callee.object), branded };
  }
}

function classifyPipe(
  call: ESTree.CallExpression,
  root: Node,
  context: Context,
  branded: boolean,
  aliasDepth: number,
): SchemaClassification | undefined {
  const [target] = call.arguments;
  if (target === undefined || target.type === "SpreadElement") return undefined;
  const piped = scalarSchema(target, context, aliasDepth);
  if (piped === undefined || piped.kind === "branded") return undefined;
  if (piped.kind === "non-scalar") return piped;
  if (piped.kind === "pending-transform") {
    return { kind: "pending-transform", node: root, branded: branded || piped.branded };
  }
  return branded ? { kind: "branded", carrier: piped.carrier } : piped;
}

function classifyTransform(
  call: ESTree.CallExpression,
  receiver: Node,
  root: Node,
  context: Context,
  branded: boolean,
  aliasDepth: number,
): SchemaClassification | undefined {
  const base = scalarSchema(receiver, context, aliasDepth);
  if (base === undefined) return undefined;
  if (
    base.kind !== "pending-transform" &&
    base.kind !== "non-scalar" &&
    base.carrier === "string" &&
    isStringMethodTransform(call)
  ) {
    return branded ? { kind: "branded", carrier: "string" } : { kind: "raw", carrier: "string" };
  }
  const projected = projectedObjectFieldCarrier(call, receiver, context, aliasDepth);
  if (projected !== undefined) {
    return branded ? { kind: "branded", carrier: projected } : { kind: "raw", carrier: projected };
  }
  if (isNonScalarTransform(call)) return { kind: "non-scalar" };
  return { kind: "pending-transform", node: root, branded };
}

function projectedObjectFieldCarrier(
  call: ESTree.CallExpression,
  receiver: Node,
  context: Context,
  aliasDepth: number,
): Carrier | undefined {
  const unwrapped = unwrapExpression(receiver);
  if (unwrapped.type !== "CallExpression") return undefined;
  const shape = zodObjectShape(unwrapped, context.sourceCode);
  if (shape === null) return undefined;
  const [callback] = call.arguments;
  if (
    callback === undefined ||
    (callback.type !== "ArrowFunctionExpression" && callback.type !== "FunctionExpression") ||
    callback.async ||
    callback.generator ||
    callback.body === null
  ) {
    return undefined;
  }
  const [param] = callback.params;
  if (param?.type !== "Identifier") return undefined;
  const expr = transformReturnExpression(callback.body);
  if (
    expr?.type !== "MemberExpression" ||
    expr.optional ||
    expr.object.type !== "Identifier" ||
    expr.object.name !== param.name
  ) {
    return undefined;
  }
  const propName = getPropertyName(expr);
  if (propName === null) return undefined;
  for (const { name, property } of zodObjectFields(shape)) {
    if (name === propName) {
      const field = scalarSchema(property.value, context, aliasDepth);
      return field?.kind === "raw" ? field.carrier : undefined;
    }
  }
  return undefined;
}

function isNonScalarTransform(call: ESTree.CallExpression): boolean {
  const [callback] = call.arguments;
  if (
    callback === undefined ||
    (callback.type !== "ArrowFunctionExpression" && callback.type !== "FunctionExpression") ||
    callback.async ||
    callback.generator ||
    callback.body === null
  ) {
    return false;
  }
  if (callback.body.type !== "BlockStatement") {
    return isNonScalarExpression(callback.body);
  }
  const returns = collectReturnExpressions(callback.body.body);
  return returns.length > 0 && returns.every((expr) => expr !== null && isNonScalarExpression(expr));
}

function isNonScalarExpression(expr: Node): boolean {
  if (expr.type === "ObjectExpression" || expr.type === "ArrayExpression" || expr.type === "NewExpression") {
    return true;
  }
  return expr.type === "Literal" && typeof expr.value !== "string" && typeof expr.value !== "number";
}

function collectReturnExpressions(statements: readonly Node[]): readonly (Node | null)[] {
  const results: (Node | null)[] = [];
  const stack: Node[] = [...statements];
  while (stack.length > 0) {
    const current = stack.pop();
    if (current === undefined) continue;
    if (current.type === "ReturnStatement") {
      results.push(current.argument);
      continue;
    }
    pushNestedStatements(current, stack);
  }
  return results;
}

function pushNestedStatements(node: Node, stack: Node[]): void {
  switch (node.type) {
    case "BlockStatement":
      stack.push(...node.body);
      break;
    case "IfStatement":
      stack.push(node.consequent);
      if (node.alternate !== null) stack.push(node.alternate);
      break;
    case "TryStatement":
      stack.push(node.block);
      if (node.handler !== null) stack.push(node.handler.body);
      if (node.finalizer !== null) stack.push(node.finalizer);
      break;
    case "SwitchStatement":
      for (const switchCase of node.cases) stack.push(...switchCase.consequent);
      break;
    case "ForStatement":
    case "ForInStatement":
    case "ForOfStatement":
    case "WhileStatement":
    case "DoWhileStatement":
    case "LabeledStatement":
      stack.push(node.body);
      break;
    default:
      break;
  }
}

function isStringMethodTransform(call: ESTree.CallExpression): boolean {
  const [callback] = call.arguments;
  if (
    callback === undefined ||
    (callback.type !== "ArrowFunctionExpression" && callback.type !== "FunctionExpression") ||
    callback.async ||
    callback.generator ||
    callback.body === null
  ) {
    return false;
  }
  const [param] = callback.params;
  if (param?.type !== "Identifier") return false;
  let expr = transformReturnExpression(callback.body);
  if (expr === undefined) return false;
  let calls = 0;
  while (expr.type === "CallExpression" && !expr.optional) {
    if (expr.callee.type !== "MemberExpression" || expr.callee.optional) return false;
    const method = getPropertyName(expr.callee);
    if (method === null || !STRING_TRANSFORM_METHODS.has(method)) return false;
    calls += 1;
    expr = expr.callee.object;
  }
  return calls > 0 && expr.type === "Identifier" && expr.name === param.name;
}

function transformReturnExpression(body: ESTree.BlockStatement | ESTree.Expression): Node | undefined {
  if (body.type !== "BlockStatement") return body;
  const [statement, extra] = body.body;
  return extra === undefined && statement?.type === "ReturnStatement" && statement.argument !== null
    ? statement.argument
    : undefined;
}

function classifyScalarReference(
  node: Identifier,
  context: Context,
  { branded, aliasDepth, root }: { readonly branded: boolean; readonly aliasDepth: number; readonly root: Node },
): SchemaClassification | undefined {
  const alias = aliasDepth < MAX_ALIAS_DEPTH ? localScalarAlias(node, context.sourceCode) : undefined;
  const scalar = alias === undefined ? undefined : scalarSchema(alias, context, aliasDepth + 1);
  if (scalar !== undefined) {
    switch (scalar.kind) {
      case "non-scalar":
        return scalar;
      case "pending-transform":
        return { kind: "pending-transform", node: root, branded: branded || scalar.branded };
      case "branded":
      case "raw":
        return branded ? { kind: "branded", carrier: scalar.carrier } : scalar;
      default:
        return assertNever(scalar);
    }
  }
  if (schemaRole(node.name) === undefined) return undefined;
  const local = stableConstInitializer(context.sourceCode, node);
  if (local !== null) {
    const rawAnnotated = rawAnnotatedLocalSchema(local, context, aliasDepth, branded);
    if (rawAnnotated !== undefined) return rawAnnotated;
    const carrier = localBrandedSchemaCarrier(local.value, context, aliasDepth + 1);
    return carrier === "non-scalar" ? { kind: "non-scalar" } : { kind: "branded", carrier };
  }
  const carrier = importedBrandedCarrier(node, context);
  return carrier === "non-scalar" ? { kind: "non-scalar" } : { kind: "branded", carrier };
}

function rawAnnotatedLocalSchema(
  local: NonNullable<ReturnType<typeof stableConstInitializer>>,
  context: Context,
  aliasDepth: number,
  branded: boolean,
): SchemaClassification | undefined {
  if (
    aliasDepth >= MAX_ALIAS_DEPTH ||
    local.declaration.id.type !== "Identifier" ||
    local.declaration.id.typeAnnotation == null ||
    !isRawZodWrapperType(local.declaration.id.typeAnnotation.typeAnnotation)
  ) {
    return undefined;
  }
  const inner = scalarSchema(local.value, context, aliasDepth + 1);
  if (inner?.kind !== "raw") return undefined;
  return branded ? { kind: "branded", carrier: inner.carrier } : inner;
}

function isRawZodWrapperType(node: Node, depth = 0): boolean {
  if (depth > MAX_ALIAS_DEPTH || node.type !== "TSTypeReference") return false;
  const name = node.typeName.type === "TSQualifiedName" ? node.typeName.right : node.typeName;
  if (name.type !== "Identifier") return false;
  const params = node.typeArguments?.params ?? [];
  if (RAW_ZOD_SCALAR_TYPES.has(name.name) && params.length === 0) return true;
  const [inner] = params;
  return RAW_ZOD_WRAPPER_TYPES.has(name.name) && params.length === 1 && inner !== undefined && isRawZodWrapperType(inner, depth + 1);
}

function localBrandedSchemaCarrier(input: Node, context: Context, depth: number): BrandedCarrier {
  if (depth > MAX_ALIAS_DEPTH) return "unknown";
  const source = context.sourceCode;
  let node = unwrapExpression(input);
  while (node.type === "CallExpression" && !node.optional) {
    const callee = unwrapExpression(node.callee);
    const factory = zodFactory(callee, source);
    if (factory !== null) {
      const factoryCarrier = classifyFactoryCallCarrier(node, factory, (member) => localBrandedSchemaCarrier(member, context, depth + 1));
      if (factoryCarrier !== undefined) return factoryCarrier;
      const unwrapped = unwrapWrapperArgument(node, factory);
      if (unwrapped === undefined) return "unknown";
      node = unwrapped;
      continue;
    }
    const next = stepLocalMethodCall(node, callee, context, depth);
    if (next.kind === "done") return next.carrier;
    node = next.receiver;
  }
  if (node.type !== "Identifier") return "unknown";
  const alias = stableConstInitializer(source, node);
  return alias !== null
    ? localBrandedSchemaCarrier(alias.value, context, depth + 1)
    : importedBrandedCarrier(node, context);
}

function stepLocalMethodCall(
  call: ESTree.CallExpression,
  callee: Node,
  context: Context,
  depth: number,
): { readonly kind: "done"; readonly carrier: BrandedCarrier } | { readonly kind: "continue"; readonly receiver: Node } {
  if (callee.type !== "MemberExpression" || callee.optional) return { kind: "done", carrier: "unknown" };
  const method = getPropertyName(callee);
  if (method === "array") return { kind: "done", carrier: "non-scalar" };
  if (method === "pipe") {
    const [target] = call.arguments;
    const carrier = target === undefined || target.type === "SpreadElement"
      ? "unknown"
      : localBrandedSchemaCarrier(target, context, depth + 1);
    return { kind: "done", carrier };
  }
  if (method === "transform") {
    if (isStringMethodTransform(call) && localBrandedSchemaCarrier(callee.object, context, depth + 1) === "string") {
      return { kind: "done", carrier: "string" };
    }
    return { kind: "done", carrier: isNonScalarTransform(call) ? "non-scalar" : "unknown" };
  }
  if (method !== "brand" && (method === null || !SCALAR_METHODS.has(method))) {
    return { kind: "done", carrier: "unknown" };
  }
  return { kind: "continue", receiver: unwrapExpression(callee.object) };
}

function importedBrandedCarrier(node: Identifier, context: Context): BrandedCarrier {
  const binding = importedBinding(node, context);
  return binding === undefined ? "unknown" : exportedScalarCarrier(binding.path, binding.imported, 0) ?? "unknown";
}

function importedBinding(node: Identifier, context: Context): ModuleImport | undefined {
  const variable = findVariable(context.sourceCode.getScope(node), node.name);
  const definition = variable?.defs[0]?.node;
  if (
    variable?.defs.length !== 1 ||
    definition?.type !== "ImportSpecifier" ||
    definition.importKind === "type" ||
    !stableValueBinding(variable)
  ) {
    return undefined;
  }
  const declaration = parentOf(definition);
  if (declaration?.type !== "ImportDeclaration" || declaration.importKind === "type") return undefined;
  const target = relativeModulePath(context.filename, declaration.source.value);
  return target === null ? undefined : { path: target, imported: importSpecifierName(definition) };
}

function exportedScalarCarrier(path: string, name: string, depth: number): BrandedCarrier | undefined {
  if (depth > MAX_ALIAS_DEPTH) return undefined;
  const module = relativeModule(path);
  const local = module?.exports.get(name);
  if (module == null || local === undefined) return undefined;
  return typeof local === "string"
    ? moduleBindingCarrier(module, local, depth + 1)
    : exportedScalarCarrier(local.path, local.imported, depth + 1);
}

function moduleBindingCarrier(module: RelativeModule, name: string, depth: number): BrandedCarrier | undefined {
  if (depth > MAX_ALIAS_DEPTH) return undefined;
  const init = module.constants.get(name);
  if (init !== undefined) return moduleExpressionCarrier(init, module, depth);
  const imported = module.imports.get(name);
  return imported === undefined ? undefined : exportedScalarCarrier(imported.path, imported.imported, depth + 1);
}

function moduleExpressionCarrier(input: Node, module: RelativeModule, depth: number): BrandedCarrier | undefined {
  let node = unwrapExpression(input);
  while (node.type === "CallExpression" && !node.optional) {
    const callee = unwrapExpression(node.callee);
    const factory = moduleZodFactory(callee, module);
    if (factory !== null) {
      const factoryCarrier = classifyFactoryCallCarrier(
        node,
        factory,
        (member) => moduleExpressionCarrier(member, module, depth + 1) ?? "unknown",
      );
      if (factoryCarrier !== undefined) return factoryCarrier;
      const unwrapped = unwrapWrapperArgument(node, factory);
      if (unwrapped === undefined) return undefined;
      node = unwrapped;
      continue;
    }
    const next = stepModuleMethodCall(node, callee, module, depth);
    if (next.kind === "done") return next.carrier;
    node = next.receiver;
  }
  return node.type === "Identifier" ? moduleBindingCarrier(module, node.name, depth + 1) : undefined;
}

function classifyFactoryCallCarrier(
  call: ESTree.CallExpression,
  factory: string,
  memberCarrier: (member: Node) => BrandedCarrier,
): BrandedCarrier | undefined {
  if (NUMBER_FACTORIES.has(factory)) return "number";
  if (STRING_FACTORIES.has(factory)) return "string";
  if (NON_SCALAR_FACTORIES.has(factory)) return "non-scalar";
  if (factory === "custom") return customSchemaTypeCarrier(call);
  if (factory === "union" || factory === "xor") return unionSchemaCarrier(call, memberCarrier);
  return undefined;
}

function customSchemaTypeCarrier(call: ESTree.CallExpression): BrandedCarrier | undefined {
  const typeArg = call.typeArguments?.params[0];
  if (typeArg === undefined) return undefined;
  switch (typeArg.type) {
    case "TSTypeLiteral":
    case "TSTupleType":
    case "TSArrayType":
    case "TSBigIntKeyword":
    case "TSBooleanKeyword":
    case "TSObjectKeyword":
    case "TSSymbolKeyword":
    case "TSNullKeyword":
    case "TSUndefinedKeyword":
    case "TSVoidKeyword":
    case "TSNeverKeyword":
    case "TSFunctionType":
    case "TSConstructorType":
      return "non-scalar";
    default:
      return undefined;
  }
}

function unionSchemaCarrier(
  call: ESTree.CallExpression,
  memberCarrier: (member: Node) => BrandedCarrier,
): BrandedCarrier {
  const [list] = call.arguments;
  if (list?.type !== "ArrayExpression" || list.elements.length === 0) return "unknown";
  const carriers: BrandedCarrier[] = [];
  for (const element of list.elements) {
    if (element === null || element.type === "SpreadElement") return "unknown";
    carriers.push(memberCarrier(element));
  }
  return combineBrandedCarriers(carriers);
}

function combineBrandedCarriers(carriers: readonly BrandedCarrier[]): BrandedCarrier {
  if (carriers.length === 0) return "unknown";
  let hasString = false;
  let hasNumber = false;
  for (const carrier of carriers) {
    switch (carrier) {
      case "unknown":
        return "unknown";
      case "string":
        hasString = true;
        break;
      case "number":
        hasNumber = true;
        break;
      case "non-scalar":
        break;
      default:
        assertNever(carrier);
    }
  }
  if (hasString && hasNumber) return "unknown";
  if (hasString) return "string";
  return hasNumber ? "number" : "non-scalar";
}

function stepModuleMethodCall(
  call: ESTree.CallExpression,
  callee: Node,
  module: RelativeModule,
  depth: number,
): { readonly kind: "done"; readonly carrier: BrandedCarrier | undefined } | { readonly kind: "continue"; readonly receiver: Node } {
  if (callee.type !== "MemberExpression" || callee.optional) return { kind: "done", carrier: undefined };
  const method = getPropertyName(callee);
  if (method === "array") return { kind: "done", carrier: "non-scalar" };
  if (method === "pipe") {
    const [target] = call.arguments;
    const carrier = target === undefined || target.type === "SpreadElement"
      ? undefined
      : moduleExpressionCarrier(target, module, depth);
    return { kind: "done", carrier };
  }
  if (method === "transform") {
    if (isStringMethodTransform(call) && moduleExpressionCarrier(callee.object, module, depth) === "string") {
      return { kind: "done", carrier: "string" };
    }
    return { kind: "done", carrier: isNonScalarTransform(call) ? "non-scalar" : undefined };
  }
  if (method !== "brand" && (method === null || !SCALAR_METHODS.has(method))) {
    return { kind: "done", carrier: undefined };
  }
  return { kind: "continue", receiver: unwrapExpression(callee.object) };
}

function moduleZodFactory(callee: Node, module: RelativeModule): string | null {
  const value = unwrapExpression(callee);
  if (value.type !== "MemberExpression" || value.optional) return null;
  const method = getPropertyName(value);
  if (method === null) return null;
  const receiver = unwrapExpression(value.object);
  if (receiver.type === "Identifier" && module.zodNames.has(receiver.name)) return method;
  if (receiver.type === "MemberExpression" && !receiver.optional) {
    const root = unwrapExpression(receiver.object);
    const namespace = getPropertyName(receiver);
    if (root.type === "Identifier" && module.zodNames.has(root.name) && namespace === "coerce") {
      return `coerce.${method}`;
    }
  }
  return null;
}

function localScalarAlias(node: Identifier, source: SourceCode): Node | undefined {
  const alias = stableConstInitializer(source, node);
  if (
    alias === null ||
    alias.declaration.id.type !== "Identifier" ||
    (alias.declaration.id.typeAnnotation != null && !isRawZodScalarType(alias.declaration.id.typeAnnotation.typeAnnotation))
  ) {
    return undefined;
  }
  return alias.value;
}

function isRawZodScalarType(node: Node): boolean {
  if (node.type !== "TSTypeReference" || (node.typeArguments?.params.length ?? 0) > 0) return false;
  const name = node.typeName.type === "TSQualifiedName" ? node.typeName.right : node.typeName;
  return name.type === "Identifier" && RAW_ZOD_SCALAR_TYPES.has(name.name);
}

function classifyScalarFactory(call: ESTree.CallExpression, factory: string, branded: boolean): SchemaClassification | undefined {
  if (NUMBER_FACTORIES.has(factory)) {
    return branded ? { kind: "branded", carrier: "number" } : { kind: "raw", carrier: "number" };
  }
  if (STRING_FACTORIES.has(factory)) {
    return branded ? { kind: "branded", carrier: "string" } : { kind: "raw", carrier: "string" };
  }
  if (NON_SCALAR_FACTORIES.has(factory) || (factory === "custom" && customSchemaTypeCarrier(call) === "non-scalar")) {
    return { kind: "non-scalar" };
  }
  return undefined;
}

function unwrapWrapperArgument(call: ESTree.CallExpression, factory: string): Node | undefined {
  if (!WRAPPER_FACTORIES.has(factory)) return undefined;
  const [inner] = call.arguments;
  return inner === undefined || inner.type === "SpreadElement" ? undefined : unwrapExpression(inner);
}

function moduleConst(node: ESTree.VariableDeclarator): boolean {
  const declaration = parentOf(node);
  if (declaration?.type !== "VariableDeclaration" || declaration.kind !== "const") return false;
  const owner = parentOf(declaration);
  return (owner?.type === "ExportNamedDeclaration" ? parentOf(owner) : owner)?.type === "Program";
}

function primitive(node: Node): boolean {
  return node.type === "TSStringKeyword" || node.type === "TSNumberKeyword";
}

function checkAlias(node: ESTree.TSTypeAliasDeclaration, context: Context): void {
  if (!/(?:Id|_id)$/u.test(node.id.name) || identifierRole(node.id.name) === undefined) return;
  const type = node.typeAnnotation;
  if (primitive(type) || (type.type === "TSUnionType" && type.types.every(primitive))) {
    context.report({ node: node.id, messageId: "unbrandedIdSchema" });
  }
}

type ShapeMessageId = "mixedBrandedIds" | "interchangeableIdSchemas";

interface ShapeFinding {
  readonly node: Node;
  readonly messageId: ShapeMessageId;
}

function evaluateShape(
  raw: readonly RawField[],
  branded: readonly BrandedField[],
): ShapeFinding | undefined {
  const mixed = raw.find(({ role, carrier }) =>
    branded.some((field) => field.role !== role && (field.carrier === "unknown" || field.carrier === carrier)),
  );
  if (mixed !== undefined) {
    return { node: mixed.key, messageId: "mixedBrandedIds" };
  }
  const firstRoles = new Map<Carrier, string>();
  for (const { key, role, carrier } of raw) {
    const previous = firstRoles.get(carrier);
    if (previous !== undefined && previous !== role) {
      return { node: key, messageId: "interchangeableIdSchemas" };
    }
    firstRoles.set(carrier, role);
  }
  return undefined;
}

function collectShapeFields(properties: ReadonlyMap<string, ObjectPropertyNode>, context: Context): readonly ShapeField[] {
  const fields: ShapeField[] = [];
  for (const [name, property] of properties) {
    const role = identifierRole(name);
    if (role === undefined || PLURAL_ID_NAME.test(name)) continue;
    const { key, value } = property;
    const schema = scalarSchema(value, context);
    if (schema === undefined) continue;
    switch (schema.kind) {
      case "branded":
        if (schema.carrier !== "non-scalar") {
          fields.push({ kind: "branded", name, field: { role, carrier: schema.carrier, node: value } });
        }
        break;
      case "raw":
        fields.push({ kind: "raw", field: { key, role, carrier: schema.carrier } });
        break;
      case "non-scalar":
        break;
      case "pending-transform":
        fields.push({ kind: "pending-transform", key, role, node: schema.node, branded: schema.branded });
        break;
      default:
        assertNever(schema);
    }
  }
  return fields;
}

function assertNever(value: never): never {
  throw new Error(`Unexpected classification: ${String(value)}`);
}

function shapeNeedsTypeResolution(fields: readonly ShapeField[]): boolean {
  let hasPendingTransform = false;
  const raw: RawField[] = [];
  const unknownBranded: BrandedField[] = [];
  for (const entry of fields) {
    switch (entry.kind) {
      case "pending-transform":
        hasPendingTransform = true;
        break;
      case "raw":
        raw.push(entry.field);
        break;
      case "branded":
        if (entry.field.carrier === "unknown") unknownBranded.push(entry.field);
        break;
      default:
        assertNever(entry);
    }
  }
  if (hasPendingTransform && fields.length >= 2) return true;
  return raw.some((rawField) => unknownBranded.some((brandedField) => brandedField.role !== rawField.role));
}

interface PrimaryId {
  readonly key: Node;
  readonly schemas: readonly Node[];
  readonly peers: readonly { readonly name: string; readonly role: string }[];
}

interface PendingShape {
  readonly fields: readonly ShapeField[];
  readonly call: ESTree.CallExpression;
  readonly shape: ESTree.ObjectExpression;
  readonly primary: PrimaryId | undefined;
}

/** A bare id has no role of its own. Require two independent named domains in the parsed record. */
function primaryIdCandidate(
  call: ESTree.CallExpression,
  property: ObjectPropertyNode | undefined,
  fields: readonly ShapeField[],
  context: Context,
): PrimaryId | undefined {
  if (property === undefined || call.typeArguments != null || fields.length < 2) return undefined;
  const declaration = parentOf(call);
  if (declaration?.type !== "VariableDeclarator" || declaration.id.type !== "Identifier" || !moduleConst(declaration)) return undefined;
  const peers = fields.flatMap((entry) => entry.kind === "branded" ? [{ name: entry.name, role: entry.field.role }] : []);
  if (new Set(peers.map(({ role }) => role)).size < 2 || scalarSchema(property.value, context)?.kind !== "raw") return undefined;
  const binding = findVariable(context.sourceCode.getScope(declaration), declaration.id.name);
  const schemas = [exportedSchema(call)];
  for (const ref of binding?.references ?? []) schemas.push(publicRecord(ref.identifier, context.sourceCode));
  const exposed = schemas.filter((schema) => schema !== undefined);
  return exposed.length === 0 ? undefined : { key: property.key, schemas: exposed, peers };
}

/** An export inside a namespace can be private to this module. */
function moduleNamedExport(node: Node): ESTree.ExportNamedDeclaration | undefined {
  const owner = parentOf(node);
  return owner?.type === "ExportNamedDeclaration" && parentOf(owner)?.type === "Program" ? owner : undefined;
}

/** Resolve the declared type, which may hide fields present in the initializer. */
function exportedSchema(node: Node): Node | undefined {
  const declaration = parentOf(node);
  if (declaration?.type === "ExportDefaultDeclaration") return node;
  if (declaration?.type !== "VariableDeclarator" || declaration.init !== node || declaration.id.type !== "Identifier") return undefined;
  const variable = parentOf(declaration);
  if (variable?.type !== "VariableDeclaration" || variable.kind !== "const" || moduleNamedExport(variable) === undefined) return undefined;
  return declaration.id.typeAnnotation?.typeAnnotation ?? node;
}

/** Parsing a private wire schema alone does not expose its id. Require an exported output. */
function publicRecord(node: Node, source: SourceCode): Node | undefined {
  const parent = parentOf(node);
  if (parent?.type === "ExportSpecifier") {
    const owner = moduleNamedExport(parent);
    return owner !== undefined && owner.exportKind !== "type" && parent.exportKind !== "type" ? node : undefined;
  }
  if (parent?.type === "TSTypeQuery") {
    const args = parentOf(parent);
    const type = args === null ? null : parentOf(args);
    if (type?.type !== "TSTypeReference" || type.typeName.type !== "TSQualifiedName" ||
      zodImportName(type.typeName.left, source) !== "z" || !["infer", "output"].includes(type.typeName.right.name)) return undefined;
    const alias = parentOf(type);
    return alias?.type === "TSTypeAliasDeclaration" && moduleNamedExport(alias) !== undefined ? node : undefined;
  }
  if (parent?.type === "CallExpression" && parent.arguments[0] === node && zodFactory(parent.callee, source) === "array") {
    return exportedSchema(parent);
  }
  if (parent?.type !== "MemberExpression" || parent.object !== node || getPropertyName(parent) !== "transform") return exportedSchema(node);
  const call = parentOf(parent);
  return call?.type === "CallExpression" && call.callee === parent && spreadsRecord(call, source) ? exportedSchema(call) : undefined;
}

function spreadsRecord(call: ESTree.CallExpression, source: SourceCode): boolean {
  const [callback] = call.arguments;
  if (callback?.type !== "ArrowFunctionExpression" || callback.params[0]?.type !== "Identifier") return false;
  const result = transformReturnExpression(callback.body);
  if (result?.type !== "ObjectExpression" || hasSideEffect(result, source)) return false;
  const [spread, ...rest] = result.properties;
  return spread?.type === "SpreadElement" && spread.argument.type === "Identifier" &&
    spread.argument.name === callback.params[0].name && rest.every((field) => {
      if (field.type !== "Property" || field.computed) return false;
      const name = getPropertyName(field);
      return name !== null && name !== "id" && identifierRole(name) === undefined;
    });
}

interface ResolvedCarriers {
  readonly primaryKeys: ReadonlySet<Node>;
  readonly brandedCarriers: ReadonlyMap<Node, BrandedCarrier>;
  readonly transformCarriers: ReadonlyMap<Node, Carrier | undefined>;
}

function resolveWithTypes(
  native: NativeTypes,
  pendingShapes: readonly PendingShape[],
  pendingDeclarators: readonly PendingDeclarator[],
): ResolvedCarriers {
  const { brandedNodes, transformNodes } = collectPendingNodes(pendingShapes, pendingDeclarators);
  const schemas = pendingShapes.flatMap(({ primary }) => primary?.schemas ?? []);
  const located = locateAstNodes(native, [...brandedNodes, ...transformNodes, ...schemas]);
  if (located.length === 0) {
    return { brandedCarriers: new Map(), transformCarriers: new Map(), primaryKeys: new Set() };
  }

  const cache = zodTypeCache(native.file);
  const nodeOutputs = resolveSchemaOutputs(native, cache, located);
  const flags = native.sync.TypeFlags;
  const intersectionParts = resolveBrandedIntersections(native, cache, brandedNodes.map((node) => nodeOutputs.get(node)), flags);

  const brandedCarriers = new Map<Node, BrandedCarrier>();
  for (const node of brandedNodes) {
    brandedCarriers.set(node, classifyBrandedOutput(nodeOutputs.get(node), cache, intersectionParts, flags));
  }
  const transformCarriers = new Map<Node, Carrier | undefined>();
  for (const node of transformNodes) {
    transformCarriers.set(node, classifyPlainOutput(nodeOutputs.get(node), cache, flags));
  }
  const primaryKeys = new Set<Node>();
  for (const { primary } of pendingShapes) {
    if (primary?.schemas.some((node) => exposesRawId(native, cache, primary, nodeOutputs.get(node)))) primaryKeys.add(primary.key);
  }
  return { brandedCarriers, transformCarriers, primaryKeys };
}

function exposesRawId(
  native: NativeTypes,
  cache: ReturnType<typeof zodTypeCache>,
  primary: PrimaryId,
  output: Type | undefined,
): boolean {
  if (output === undefined) return false;
  const record = native.checker.isArrayType(output) ? output.getNumberIndexType() : output;
  if (record === undefined) return false;
  ensureProperties(native, cache, [record]);
  const properties = cachedPropertyMap(cache, record);
  const id = properties.get("id");
  if (id === undefined) return false;
  const peers = primary.peers.flatMap(({ name, role }) => {
    const symbol = properties.get(name);
    return symbol === undefined ? [] : [{ symbol, role }];
  });
  ensureSymbolTypes(native, cache, [id, ...peers.map(({ symbol }) => symbol)].map((symbol) => ({ symbol, location: native.source })));
  const raw = cache.symbolTypes.get(id.id);
  const types = peers.map(({ symbol }) => cache.symbolTypes.get(symbol.id));
  ensureUnions(native, cache, [raw, ...types]);
  const flags = native.sync.TypeFlags;
  const carrier = classifyPlainOutput(raw, cache, flags);
  if (carrier === undefined) return false;
  const intersections = resolveBrandedIntersections(native, cache, types, flags);
  const primitive = carrier === "string" ? flags.String : flags.Number;
  const brands = peers.flatMap(({ role }, index) => {
    const peer = types[index];
    if (peer === undefined) return [];
    const [type, extra] = cachedUnionMembers(cache, peer).filter((member) => (member.flags & (flags.Null | flags.Undefined)) === 0);
    if (type === undefined || extra !== undefined) return [];
    const parts = intersections.get(type.id);
    return parts?.length === 2 && parts.some((part) => (part.flags & primitive) !== 0) &&
      parts.some((part) => (part.flags & flags.Object) !== 0) ? [{ role, type }] : [];
  });
  // Aliases and stronger versions of the same brand need not be independent domains.
  return brands.some((left, index) => brands.slice(index + 1).some((right) => left.role !== right.role &&
    !cachedIsAssignable(native, cache, left.type, right.type) && !cachedIsAssignable(native, cache, right.type, left.type)));
}

function collectPendingNodes(
  pendingShapes: readonly PendingShape[],
  pendingDeclarators: readonly PendingDeclarator[],
): { readonly brandedNodes: readonly Node[]; readonly transformNodes: readonly Node[] } {
  const brandedNodes: Node[] = [];
  const transformNodes: Node[] = pendingDeclarators.map((declarator) => declarator.init);
  for (const { fields } of pendingShapes) {
    for (const entry of fields) {
      if (entry.kind === "branded" && entry.field.carrier === "unknown") {
        brandedNodes.push(entry.field.node);
      } else if (entry.kind === "pending-transform") {
        (entry.branded ? brandedNodes : transformNodes).push(entry.node);
      }
    }
  }
  return { brandedNodes, transformNodes };
}

function locateAstNodes(native: NativeTypes, nodes: readonly Node[]): readonly { readonly node: Node; readonly tsNode: TsNode }[] {
  const located: { readonly node: Node; readonly tsNode: TsNode }[] = [];
  for (const node of nodes) {
    const tsNode = native.outerNode(node);
    if (tsNode !== undefined) located.push({ node, tsNode });
  }
  return located;
}

function resolveSchemaOutputs(
  native: NativeTypes,
  cache: ReturnType<typeof zodTypeCache>,
  located: readonly { readonly node: Node; readonly tsNode: TsNode }[],
): ReadonlyMap<Node, Type> {
  const schemaTypes = getTypesAtLocations(native, cache, located.map((item) => item.tsNode));
  const contractEntries: { readonly schema: Type; readonly location: TsNode }[] = [];
  const nodeSchemas = new Map<Node, Type>();
  located.forEach(({ node, tsNode }, index) => {
    const schema = schemaTypes[index];
    if (schema !== undefined) {
      nodeSchemas.set(node, schema);
      contractEntries.push({ schema, location: tsNode });
    }
  });
  ensureZodContracts(native, cache, contractEntries);

  const outputs: Type[] = [];
  const nodeOutputs = new Map<Node, Type>();
  for (const [node, schema] of nodeSchemas) {
    const output = cache.zodContracts.get(schema.id)?.output;
    if (output !== undefined) {
      nodeOutputs.set(node, output);
      outputs.push(output);
    }
  }
  ensureUnions(native, cache, outputs);
  return nodeOutputs;
}

function resolveBrandedIntersections(
  native: NativeTypes,
  cache: ReturnType<typeof zodTypeCache>,
  outputs: readonly (Type | undefined)[],
  flags: NativeTypes["sync"]["TypeFlags"],
): ReadonlyMap<number, readonly Type[]> {
  const nullishFlags = flags.Null | flags.Undefined | flags.Void;
  const opaqueFlags = flags.Any | flags.Unknown | flags.Never;
  const intersections: IntersectionType[] = [];
  const seen = new Set<number>();
  for (const output of outputs) {
    if (output === undefined || (output.flags & opaqueFlags) !== 0) continue;
    for (const member of cachedUnionMembers(cache, output)) {
      if ((member.flags & nullishFlags) === 0 && member.isIntersectionType() && !seen.has(member.id)) {
        seen.add(member.id);
        intersections.push(member);
      }
    }
  }
  const parts = new Map<number, readonly Type[]>();
  if (intersections.length === 0) return parts;
  const resolved = native.file.batch(
    intersections.map((type) => type.getTypes.gen() as TsrsRequest<readonly Type[] | undefined>),
  );
  intersections.forEach((type, index) => {
    parts.set(type.id, resolved[index] ?? []);
  });
  return parts;
}

function opaqueTypeFlags(flags: NativeTypes["sync"]["TypeFlags"]): number {
  return flags.Any | flags.Unknown | flags.Never | flags.TypeParameter |
    flags.IndexedAccess | flags.Conditional | flags.Substitution;
}

function classifyBrandedOutput(
  output: Type | undefined,
  cache: ReturnType<typeof zodTypeCache>,
  intersectionParts: ReadonlyMap<number, readonly Type[]>,
  flags: NativeTypes["sync"]["TypeFlags"],
): BrandedCarrier {
  const nullishFlags = flags.Null | flags.Undefined | flags.Void;
  const opaqueFlags = opaqueTypeFlags(flags);
  if (output === undefined || (output.flags & opaqueFlags) !== 0) return "unknown";
  const members = cachedUnionMembers(cache, output).filter((member) => (member.flags & nullishFlags) === 0);
  if (members.length === 0) return "unknown";

  return combineBrandedCarriers(
    members.map((member) => classifyBrandedMember(member, intersectionParts, flags)),
  );
}

function classifyBrandedMember(
  member: Type,
  intersectionParts: ReadonlyMap<number, readonly Type[]>,
  flags: NativeTypes["sync"]["TypeFlags"],
): BrandedCarrier {
  const opaqueFlags = opaqueTypeFlags(flags);
  if ((member.flags & opaqueFlags) !== 0) return "unknown";
  if ((member.flags & flags.String) !== 0) return "string";
  if ((member.flags & flags.Number) !== 0) return "number";
  if (!member.isIntersectionType()) return "non-scalar";
  const parts = intersectionParts.get(member.id) ?? [];
  if (parts.length === 0 || parts.some((part) => (part.flags & opaqueFlags) !== 0)) return "unknown";
  const hasString = parts.some((part) => (part.flags & flags.StringLike) !== 0);
  const hasNumber = parts.some((part) => (part.flags & flags.NumberLike) !== 0);
  if (hasString && !hasNumber) return "string";
  if (hasNumber && !hasString) return "number";
  return !hasString && !hasNumber ? "non-scalar" : "unknown";
}

function classifyPlainOutput(
  output: Type | undefined,
  cache: ReturnType<typeof zodTypeCache>,
  flags: NativeTypes["sync"]["TypeFlags"],
): Carrier | undefined {
  const nullishFlags = flags.Null | flags.Undefined | flags.Void;
  const opaqueFlags = flags.Any | flags.Unknown | flags.Never;
  if (output === undefined || (output.flags & opaqueFlags) !== 0) return undefined;
  const members = cachedUnionMembers(cache, output).filter((member) => (member.flags & nullishFlags) === 0);
  if (members.length === 0) return undefined;
  if (members.every((member) => (member.flags & flags.String) !== 0)) return "string";
  if (members.every((member) => (member.flags & flags.Number) !== 0)) return "number";
  return undefined;
}

function evaluatePendingShape(
  fields: readonly ShapeField[],
  resolved: ResolvedCarriers | null,
): ShapeFinding | undefined {
  const raw: RawField[] = [];
  const branded: BrandedField[] = [];
  for (const entry of fields) {
    switch (entry.kind) {
      case "raw":
        raw.push(entry.field);
        break;
      case "branded": {
        const carrier = entry.field.carrier === "unknown"
          ? (resolved?.brandedCarriers.get(entry.field.node) ?? "unknown")
          : entry.field.carrier;
        if (carrier !== "non-scalar") branded.push({ ...entry.field, carrier });
        break;
      }
      case "pending-transform":
        applyPendingTransform(entry, resolved, raw, branded);
        break;
      default:
        assertNever(entry);
    }
  }
  return evaluateShape(raw, branded);
}

function applyPendingTransform(
  entry: Extract<ShapeField, { readonly kind: "pending-transform" }>,
  resolved: ResolvedCarriers | null,
  raw: RawField[],
  branded: BrandedField[],
): void {
  if (entry.branded) {
    const carrier = resolved?.brandedCarriers.get(entry.node);
    if (carrier === "string" || carrier === "number") {
      branded.push({ role: entry.role, carrier, node: entry.node });
    }
    return;
  }
  const carrier = resolved?.transformCarriers.get(entry.node);
  if (carrier !== undefined) raw.push({ key: entry.key, role: entry.role, carrier });
}

/** A spread or unknown computed key can replace fields declared before it. */
function directFields(shape: ESTree.ObjectExpression): ReadonlyMap<string, ObjectPropertyNode> {
  const fields = new Map<string, ObjectPropertyNode>();
  for (const property of shape.properties) {
    const key = property.type === "Property" ? getPropertyName(property) : null;
    if (property.type !== "Property" || key === null) {
      fields.clear();
      continue;
    }
    fields.delete(key);
    if (!property.computed && property.kind === "init" && !property.method && (key === "id" || identifierRole(key) !== undefined)) {
      fields.set(key, property);
    }
  }
  return fields;
}

type SchemaScope = Context | RelativeModule;

interface LocatedSchema {
  readonly node: Node;
  readonly scope: SchemaScope;
}

interface ExtensionId {
  readonly role: string;
  readonly carrier: BrandedCarrier;
  readonly branded: boolean;
}

/** Compare only across the extension boundary. Each shape has its own direct check. */
function extensionFinding(call: ESTree.CallExpression, shape: ESTree.ObjectExpression, context: Context): ShapeFinding | undefined {
  if (call.callee.type !== "MemberExpression" || call.typeArguments != null || zodExtensionShape(call) === null) return undefined;
  const added = mergeFields(new Map(), shape, context);
  if (added === undefined || ![...added.keys()].some((key) => identifierRole(key) !== undefined)) return undefined;
  const base = baseFields({ node: call.callee.object, scope: context });
  if (base === undefined) return undefined;
  const inherited = inheritedIds(base, added);
  for (const [name, property] of directFields(shape)) {
    const field = extensionId(name, { node: property.value, scope: context });
    if (field === undefined) continue;
    const other = inherited.find((id) =>
      id.role !== field.role && id.carrier === field.carrier && !(id.branded && field.branded));
    if (other !== undefined) {
      return {
        node: field.branded ? call.callee.object : property.key,
        messageId: other.branded || field.branded ? "mixedBrandedIds" : "interchangeableIdSchemas",
      };
    }
  }
  return undefined;
}

function inheritedIds(base: ReadonlyMap<string, LocatedSchema>, added: ReadonlyMap<string, LocatedSchema>): readonly ExtensionId[] {
  const inherited: ExtensionId[] = [];
  for (const [name, binding] of base) {
    if (added.has(name)) continue;
    const id = extensionId(name, binding);
    if (id !== undefined) inherited.push(id);
  }
  return inherited;
}

function extensionId(name: string, binding: LocatedSchema): ExtensionId | undefined {
  const role = identifierRole(name);
  if (role === undefined || PLURAL_ID_NAME.test(name)) return undefined;
  const field = extensionScalar(binding);
  if (field?.kind !== "raw" && field?.kind !== "branded") return undefined;
  return { role, carrier: field.carrier, branded: field.kind === "branded" };
}

/** Cross-file comparisons need a proven brand and carrier, never an inferred role from an alias name. */
function extensionScalar(
  { node, scope }: LocatedSchema,
  depth = 0,
  branded = false,
): SchemaClassification | undefined {
  if (depth > MAX_ALIAS_DEPTH) return undefined;
  if (node.type === "Identifier") {
    const binding = schemaBinding(node, scope);
    return binding === undefined ? undefined : extensionScalar(binding, depth + 1, branded);
  }
  if (node.type !== "CallExpression" || node.optional) return undefined;
  const factory = scopedFactory(node, scope);
  if (factory !== null) {
    if (opaqueExtensionOutput(node, factory)) return undefined;
    const inner = unwrapWrapperArgument(node, factory);
    return inner === undefined
      ? classifyScalarFactory(node, factory, branded)
      : extensionScalar({ node: inner, scope }, depth + 1, branded);
  }
  const { callee } = node;
  if (callee.type !== "MemberExpression" || callee.optional) return undefined;
  const method = getPropertyName(callee);
  // A refinement can narrow the output with an explicit or inferred type predicate.
  if (method === null || method === "refine" || method === "superRefine" ||
    (method !== "brand" && !SCALAR_METHODS.has(method))) return undefined;
  const outputBrand = method === "brand" && brandsOutput(node);
  if (outputBrand === undefined) return undefined;
  return extensionScalar({ node: callee.object, scope }, depth + 1, branded || outputBrand);
}

/** The 64-bit factories produce bigint. Explicit generics can specialize the
 * output (e.g. z.string<UserId>()), except for input-only coercion parameters. */
function opaqueExtensionOutput(node: ESTree.CallExpression, factory: string): boolean {
  return factory === "int64" || factory === "uint64" || (node.typeArguments != null && !factory.startsWith("coerce."));
}

/** Bare brand() has different output semantics in Zod 3 and 4. */
function brandsOutput(node: ESTree.CallExpression): boolean | undefined {
  const [tag, direction] = node.typeArguments?.params ?? [];
  if (tag === undefined) return node.arguments.length > 0 ? true : undefined;
  return direction?.type !== "TSLiteralType" || direction.literal.type !== "Literal" || direction.literal.value !== "in";
}

function baseFields({ node, scope }: LocatedSchema, depth = 0): Map<string, LocatedSchema> | undefined {
  if (depth > MAX_ALIAS_DEPTH) return undefined;
  if (node.type === "Identifier") {
    const binding = schemaBinding(node, scope);
    return binding === undefined ? undefined : baseFields(binding, depth + 1);
  }
  if (node.type !== "CallExpression" || node.optional || node.typeArguments != null) return undefined;
  const [shape] = node.arguments;
  if (shape?.type !== "ObjectExpression") return undefined;
  const factory = scopedFactory(node, scope);
  if (factory === "object" || factory === "strictObject" || factory === "looseObject") {
    return mergeFields(new Map(), shape, scope);
  }
  if (node.callee.type !== "MemberExpression" || zodExtensionShape(node) === null) return undefined;
  const base = baseFields({ node: node.callee.object, scope }, depth + 1);
  return base === undefined ? undefined : mergeFields(base, shape, scope);
}

function mergeFields(
  fields: Map<string, LocatedSchema>,
  shape: ESTree.ObjectExpression,
  scope: SchemaScope,
): Map<string, LocatedSchema> | undefined {
  for (const property of shape.properties) {
    if (property.type !== "Property" || property.computed || property.kind !== "init" || property.method) return undefined;
    const name = getPropertyName(property);
    if (name === null) return undefined;
    fields.set(name, { node: property.value, scope });
  }
  return fields;
}

function schemaBinding(node: Identifier, scope: SchemaScope): LocatedSchema | undefined {
  if ("zodNames" in scope) return moduleSchemaBinding(scope, node.name, 0);
  const local = stableConstInitializer(scope.sourceCode, node);
  if (local !== null) {
    return local.declaration.id.type === "Identifier" && local.declaration.id.typeAnnotation == null
      ? { node: local.value, scope }
      : undefined;
  }
  return exportedSchemaBinding(importedBinding(node, scope), 0);
}

function moduleSchemaBinding(scope: RelativeModule, name: string, depth: number): LocatedSchema | undefined {
  if (scope.annotatedConstants.has(name)) return undefined;
  const node = scope.constants.get(name);
  return node === undefined ? exportedSchemaBinding(scope.imports.get(name), depth + 1) : { node, scope };
}

function exportedSchemaBinding(binding: ModuleImport | undefined, depth: number): LocatedSchema | undefined {
  if (binding === undefined || depth > MAX_ALIAS_DEPTH) return undefined;
  const scope = relativeModule(binding.path);
  const local = scope?.exports.get(binding.imported);
  if (scope == null || local === undefined) return undefined;
  return typeof local === "string"
    ? moduleSchemaBinding(scope, local, depth)
    : exportedSchemaBinding(local, depth + 1);
}

function scopedFactory(call: ESTree.CallExpression, scope: SchemaScope): string | null {
  return "zodNames" in scope ? moduleZodFactory(call.callee, scope) : zodFactory(call.callee, scope.sourceCode);
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: DESCRIPTION, url: docsUrl(NAME) },
    schema: [],
    messages: {
      unbrandedIdSchema: "Use a branded Zod schema to preserve this identifier domain after parsing.",
      mixedBrandedIds: "This object has branded and unbranded identifier fields. Use a branded Zod schema for the unbranded role.",
      interchangeableIdSchemas: "Distinct identifier roles share a primitive output type. Use distinct branded Zod schemas.",
    },
  },
  createOnce(context) {
    let pendingShapes: PendingShape[] = [];
    let pendingDeclarators: PendingDeclarator[] = [];

    return {
      before() {
        pendingShapes = [];
        pendingDeclarators = [];
        if (isGeneratedFile({ filename: context.filename, cwd: context.cwd }, context.sourceCode.text)) return false;
        return undefined;
      },
      VariableDeclarator(node: ESTree.VariableDeclarator) {
        if (node.id.type !== "Identifier" || node.init === null || schemaRole(node.id.name) === undefined || !moduleConst(node)) return;
        const schema = scalarSchema(node.init, context);
        if (schema?.kind === "raw") {
          context.report({ node: node.id, messageId: "unbrandedIdSchema" });
        } else if (schema?.kind === "pending-transform" && !schema.branded) {
          pendingDeclarators.push({ id: node.id, init: node.init });
        }
      },
      TSTypeAliasDeclaration(node: ESTree.TSTypeAliasDeclaration) {
        checkAlias(node, context);
      },
      CallExpression(node: ESTree.CallExpression) {
        const direct = zodObjectShape(node, context.sourceCode);
        const shape = direct ?? zodExtensionShape(node);
        if (shape === null) return;
        const properties = directFields(shape);
        const fields = collectShapeFields(properties, context);
        const primary = direct === null ? undefined : primaryIdCandidate(node, properties.get("id"), fields, context);
        if (primary !== undefined || shapeNeedsTypeResolution(fields)) {
          pendingShapes.push({ fields, call: node, shape, primary });
          return;
        }
        const raw: RawField[] = [];
        const branded: BrandedField[] = [];
        for (const entry of fields) {
          if (entry.kind === "raw") raw.push(entry.field);
          else if (entry.kind === "branded") branded.push(entry.field);
        }
        const finding = evaluateShape(raw, branded) ?? extensionFinding(node, shape, context);
        if (finding !== undefined) context.report(finding);
      },
      "Program:exit"() {
        if (pendingShapes.length === 0 && pendingDeclarators.length === 0) return;
        const shapes = pendingShapes;
        const declarators = pendingDeclarators;
        pendingShapes = [];
        pendingDeclarators = [];
        const tsrs = tsrsServices(context);
        const resolved = tsrs?.run((file) => resolveWithTypes(nativeTypes(file), shapes, declarators)) ?? null;
        for (const declarator of declarators) {
          if (resolved?.transformCarriers.get(declarator.init) !== undefined) {
            context.report({ node: declarator.id, messageId: "unbrandedIdSchema" });
          }
        }
        for (const { fields, call, shape, primary } of shapes) {
          const finding = evaluatePendingShape(fields, resolved) ?? extensionFinding(call, shape, context);
          if (finding !== undefined) context.report(finding);
          else if (primary !== undefined && resolved?.primaryKeys.has(primary.key)) {
            context.report({ node: primary.key, messageId: "mixedBrandedIds" });
          }
        }
      },
    };
  },
});
