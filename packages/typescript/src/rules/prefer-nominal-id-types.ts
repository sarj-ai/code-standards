/**
 * @fileoverview prefer-nominal-id-types — distinguish identifier roles at callable boundaries.
 *
 * Port of the 18.x `prefer-nominal-id-types` rule. Only the private caller check needs types.
 * The original only follows a type alias whose `typeParameters` is
 * `undefined`; Oxlint gives null there, so under Oxlint the original never
 * resolves an alias to its primitive carrier. This port accepts null and
 * undefined, which matches the original under ESLint.
 *
 * Examples: https://github.com/sarj-ai/code-standards/blob/main/packages/typescript/tests/rules/prefer-nominal-id-types.test.ts
 */

import { defineRule, type Context, type ESTree, type Node, type SourceCode } from "../types.js";
import { directArgumentCall, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { nativeTypes, type NativeTypes } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isPresent } from "../utils/is-present.js";
import { isGeneratedFile } from "../utils/paths.js";
import { exportedSymbols } from "../utils/private-scalar-consumer.js";
import { enclosingFunction, stableFunctionDeclaration } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { tsrsServices } from "../utils/tsrs-services.js";
import { findTypeBinding } from "../utils/type-binding.js";
import { existingOverloadBrandFix } from "./_existing-overload-brand-fix.js";
import { identifierRole, rawCarrier, type Carrier } from "./_nominal-id-roles.js";
import { contractUsesEstablishedId, establishedIdBrand } from "./_type-shapes-established-id.js";

const NAME = "prefer-nominal-id-types";

type Boundary = Node & { readonly params: readonly Node[] };
type Identifier = Extract<Node, { type: "Identifier" }>;
interface NamedId {
  readonly role: string;
  readonly identifier: Identifier;
}

interface PrivateHelper {
  readonly name: Identifier;
  readonly parameter: Identifier;
  readonly brand: Identifier;
  readonly inputs: readonly Identifier[];
  readonly read: Identifier;
}

function checkBoundary(node: Boundary, context: Context, helpers: PrivateHelper[]): void {
  const roles = new Map<Carrier, NamedId>();
  let id: Identifier | undefined;
  let established: { readonly node: Identifier; readonly brand: string } | undefined;
  for (const parameter of node.params) {
    const identifier = parameterIdentifier(parameter);
    if (identifier === undefined || !isPresent(identifier.typeAnnotation)) continue;
    if (identifier.name === "id") id = identifier;
    const role = identifierRole(identifier.name);
    if (role === undefined) continue;
    const carrier = parameterCarrier(identifier, context);
    if (carrier === undefined) continue;
    const previous = roles.get(carrier);
    if (previous !== undefined && previous.role !== role) {
      const fix = existingOverloadBrandFix(context.sourceCode, node);
      context.report({
        node: identifier,
        messageId: "preferNominalIds",
        ...(fix !== null && { fix }),
      });
      return;
    }
    roles.set(carrier, { role, identifier });
    established ??= establishedBrandCandidate(identifier, carrier, context);
  }
  if (id !== undefined && roles.size > 0 && forwardsDistinctIds(node, id, roles, context)) {
    context.report({ node: id, messageId: "preferNominalIds" });
    return;
  }
  if (established !== undefined) context.report({
    node: established.node,
    messageId: "useEstablishedId",
    data: { brand: established.brand },
  });
  else if (node.type === "FunctionDeclaration") {
    const parameter = roles.get("string")?.identifier;
    if (parameter !== undefined) collectHelper(node, parameter, context.sourceCode, helpers);
  }
}

function parameterCarrier(identifier: Identifier, context: Context): Carrier | undefined {
  const carrier = rawCarrier(identifier.typeAnnotation?.typeAnnotation, context);
  if (/(?:Ids|_ids)$/u.test(identifier.name) && !carrier?.endsWith("[]")) return undefined;
  return carrier;
}

/** Every reference must supply a known input at the same position. */
function collectHelper(node: ESTree.Function, parameter: Identifier, source: SourceCode, helpers: PrivateHelper[]): void {
  if (node.id === null || parentOf(node)?.type !== "Program" || isPresent(node.typeParameters) ||
    parameter.typeAnnotation?.typeAnnotation.type !== "TSStringKeyword" || parameter.optional ||
    !parameter.name.endsWith("Id") || node.params.some(p => p.type !== "Identifier" || p.name === "this")) return;
  const name = parameter.name.charAt(0).toUpperCase() + parameter.name.slice(1);
  const brand = findTypeBinding(source.getScope(parameter), name);
  const declaration = brand?.defs[0]?.node;
  if (brand?.scope.type !== "module" || brand.defs.length !== 1 ||
    (declaration?.type !== "ImportSpecifier" && declaration?.type !== "TSTypeAliasDeclaration")) return;

  const variables = source.getDeclaredVariables(node);
  const binding = variables.find(v => v.identifiers.some(id => id === node.id));
  const input = variables.find(v => v.identifiers.some(id => id === parameter));
  if (binding?.defs.length !== 1 || binding.references.length === 0 || input?.defs.length !== 1 ||
    input.references.length !== 1) return;
  const read = input.references[0]?.identifier;
  if (!read || enclosingFunction(read) !== node) return;
  const index = node.params.findIndex(p => p === parameter);
  const inputs: Identifier[] = [];
  for (const ref of binding.references) {
    const call = parentOf(ref.identifier);
    if (!ref.isReadOnly() || call?.type !== "CallExpression" || call.callee !== ref.identifier ||
      call.arguments.some(arg => arg.type === "SpreadElement")) return;
    const argument = call.arguments[index];
    if (argument?.type !== "Identifier") return;
    inputs.push(argument);
  }
  helpers.push({ name: node.id, parameter, read, brand: declaration.type === "ImportSpecifier" ? declaration.local : declaration.id, inputs });
}

function callersPreserveBrand(helper: PrivateHelper, native: NativeTypes, exports: ReadonlySet<number>): boolean {
  const { ast, checker, sync } = native;
  const [first, ...rest] = native.file.typesOf(helper.inputs);
  if (!first?.isIntersectionType() || rest.some(type => type?.id !== first.id)) return false;
  const name = native.node(helper.name);
  const brand = native.node(helper.brand);
  if (!name || !brand || !ast.isFunctionDeclaration(name.parent)) return false;
  // Both explicit and inferred predicates can be part of the caller's narrowing proof.
  const signature = checker.getSignatureFromDeclaration(name.parent);
  if (!signature || checker.getTypePredicateOfSignature(signature)) return false;
  const [binding, reference] = checker.getSymbolAtLocation([name, brand]);
  if (binding?.declarations.length !== 1 || exports.has(binding.id) || !reference) return false;
  const symbol = (reference.flags & sync.SymbolFlags.Alias) !== 0 ? checker.getAliasedSymbol(reference) : reference;
  const declaration = symbol.declarations[0]?.resolve();
  if (!declaration || !ast.isTypeAliasDeclaration(declaration) || declaration.typeParameters?.length) return false;
  const type = checker.getDeclaredTypeOfSymbol(symbol);
  if (type.id !== first.id || !type.isIntersectionType() || checker.isTypeAssignableTo(checker.getStringType(), type)) return false;
  const parts = type.getTypes();
  const marker = parts.find(p => (p.flags & sync.TypeFlags.Object) !== 0);
  if (parts.length !== 2 || !parts.some(p => p.flags === sync.TypeFlags.String) || !marker) return false;
  const [field, extra] = checker.getPropertiesOfType(marker);
  if (!field || extra || (field.flags & sync.SymbolFlags.Optional) !== 0) return false;
  // The brand can use a unique symbol as its value or as its key (Zod).
  const member = field.declarations[0]?.resolve();
  const branded = checker.getTypeOfSymbol(field).flags === sync.TypeFlags.UniqueESSymbol ||
    (member !== undefined && ast.isPropertySignatureDeclaration(member) && ast.isComputedPropertyName(member.name) &&
      checker.getTypeAtLocation(member.name.expression).flags === sync.TypeFlags.UniqueESSymbol);
  return branded && consumesString(helper.read, native);
}

/** Avoid inferring narrower storage, changing overloads or using the parameter in a type. */
function consumesString(read: Identifier, native: NativeTypes): boolean {
  const { checker, sync } = native;
  const usage = parentOf(read);
  if (usage?.type === "BinaryExpression" && (usage.operator === "===" || usage.operator === "!==" || usage.operator === "+")) {
    const other = native.node(usage.left === read ? usage.right : usage.left);
    return other !== undefined && checker.getTypeAtLocation(other).isStringLiteralType();
  }
  if (usage?.type !== "CallExpression" || usage.arguments.some(arg => arg.type === "SpreadElement")) return false;
  const callee = native.node(usage.callee);
  if (!callee) return false;
  const [signature, extra] = checker.getSignaturesOfType(checker.getTypeAtLocation(callee), sync.SignatureKind.Call);
  if (!signature || extra || signature.typeParameters?.length || checker.getTypePredicateOfSignature(signature)) return false;
  const parameter = signature.getParameters()[usage.arguments.findIndex(arg => arg === read)];
  return parameter !== undefined && checker.getTypeOfSymbol(parameter).flags === sync.TypeFlags.String;
}

function forwardsDistinctIds(node: Boundary, id: Identifier, roles: ReadonlyMap<Carrier, NamedId>, context: Context): boolean {
  const carrier = rawCarrier(id.typeAnnotation?.typeAnnotation, context);
  if (carrier !== "string" && carrier !== "number") return false;
  const other = roles.get(carrier);
  if (other === undefined || !exposesParameters(node, context.sourceCode)) return false;
  const variables = context.sourceCode.getDeclaredVariables(node);
  const reads = (parameter: Identifier) => {
    const variable = variables.find((item) => item.identifiers.some((name) => name === parameter));
    if (variable?.defs.length !== 1 || variable.references.some((ref) => ref.isWrite() && !ref.init)) return [];
    return variable.references.filter((ref) => ref.isRead()).map((ref) => outerExpression(ref.identifier));
  };
  const values = reads(id);
  // Comparisons and symmetric uses can mean both positions take the same kind of ID.
  const [peer, extra] = reads(other.identifier);
  if (peer === undefined || extra !== undefined || defaultsTo(other.identifier, values)) return false;
  return values.some((value) => {
    const field = parentOf(value);
    if (field?.type !== "Property" || field.value !== value) return false;
    const role = scalarFieldRole(getPropertyName(field));
    // A qualified role such as currentGroupId can still be a groupId.
    if (role === undefined || role.endsWith(other.role) || other.role.endsWith(role)) return false;
    const payload = parentOf(field);
    return payload?.type === "ObjectExpression" && directArgumentCall(payload) !== null &&
      enclosingFunction(payload) === node && forwardsPeer(payload, peer, other.role, context.sourceCode);
  });
}

/** Only infer a role when the implementation itself exposes the positional types. */
function exposesParameters(node: Boundary, source: SourceCode): boolean {
  if (node.type === "FunctionDeclaration")
    return node.id !== null && stableFunctionDeclaration(source, node.id) === node;
  if (node.type !== "FunctionExpression" && node.type !== "ArrowFunctionExpression") return false;
  const parent = parentOf(node);
  if (parent?.type === "VariableDeclarator")
    return parent.id.type === "Identifier" && !isPresent(parent.id.typeAnnotation);
  if (parent?.type !== "MethodDefinition") return false;
  const body = parentOf(parent);
  if (body?.type !== "ClassBody" || parentOf(body)?.type !== "ClassDeclaration") return false;
  return !body.body.some((member) =>
    member.type === "MethodDefinition" && member.value.type === "TSEmptyBodyFunctionExpression" &&
    member.static === parent.static && getPropertyName(member) === getPropertyName(parent));
}

function defaultsTo(parameter: Identifier, values: readonly Node[]): boolean {
  const parent = parentOf(parameter);
  return parent?.type === "AssignmentPattern" && values.includes(parent.right);
}

function scalarFieldRole(key: string | null): string | undefined {
  return key === null || /(?:Ids|_ids)$/u.test(key) ? undefined : identifierRole(key);
}

function forwardsPeer(payload: ESTree.ObjectExpression, peer: Node, role: string, source: SourceCode): boolean {
  return payload.properties.some((field) => {
    if (field.type === "Property") return scalarFieldRole(getPropertyName(field)) === role && field.value === peer;
    const call = unwrapExpression(field.argument);
    return call.type === "CallExpression" && call.arguments.length === 1 && call.arguments[0] === peer &&
      call.callee.type === "Identifier" && spreadsRole(call.callee, role, source);
  });
}

function spreadsRole(callee: Identifier, role: string, source: SourceCode): boolean {
  const binding = findVariable(source.getScope(callee), callee.name);
  if (binding?.defs.length !== 1) return false;
  const declaration = binding.defs[0]?.node;
  if (declaration?.type === "ImportSpecifier" && declaration.imported.type === "Identifier")
    return declaration.imported.name.split(/_|(?=[A-Z])/u).some((word) => word.toLowerCase() === role);
  if (declaration?.type !== "FunctionDeclaration" && declaration?.type !== "TSDeclareFunction") return false;
  const result = declaration.returnType?.typeAnnotation;
  return result?.type === "TSTypeLiteral" && result.members.some((member) =>
    member.type === "TSPropertySignature" && !member.computed && member.key.type === "Identifier" &&
    scalarFieldRole(member.key.name) === role);
}

function establishedBrandCandidate(identifier: Identifier, carrier: Carrier, context: Context) {
  const brand = establishedIdBrand(identifier, identifier.name, carrier, context);
  if (brand === undefined || !contractUsesEstablishedId(identifier, identifier.name, brand, context.sourceCode)) return undefined;
  return { node: identifier, brand };
}

function parameterIdentifier(parameter: Node): Identifier | undefined {
  if (parameter.type === "Identifier") return parameter;
  if (
    parameter.type === "AssignmentPattern" &&
    parameter.left.type === "Identifier"
  )
    return parameter.left;
  if (parameter.type === "TSParameterProperty")
    return parameterIdentifier(parameter.parameter);
  return undefined;
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: {
      description:
        "Distinguish identifier roles sharing primitive types at callable boundaries.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      useEstablishedId: "Use the existing {{brand}} type for this identifier parameter.",
      preferNominalIds:
        "Distinct identifier roles share an interchangeable primitive type. Use distinct branded identifier types at this callable boundary.",
    },
  },
  createOnce(context) {
    let helpers: PrivateHelper[] = [];
    const check = (node: Boundary): void => checkBoundary(node, context, helpers);
    return {
      before() {
        helpers = [];
        if (isGeneratedFile({ filename: context.filename, cwd: context.cwd }, context.sourceCode.text)) return false;
        return undefined;
      },
      ArrowFunctionExpression: check,
      FunctionDeclaration: check,
      FunctionExpression: check,
      TSDeclareFunction: check,
      TSEmptyBodyFunctionExpression: check,
      TSCallSignatureDeclaration: check,
      TSConstructSignatureDeclaration: check,
      TSConstructorType: check,
      TSFunctionType: check,
      TSMethodSignature: check,
      "Program:exit"() {
        if (helpers.length === 0) return;
        const matches = tsrsServices(context)?.run(file => {
          const native = nativeTypes(file);
          if (!native.ast.isExternalModule(native.source)) return [];
          const exports = exportedSymbols(native, native.source);
          return helpers.filter(helper => callersPreserveBrand(helper, native, exports));
        });
        for (const { parameter, brand } of matches ?? []) {
          context.report({ node: parameter, messageId: "useEstablishedId", data: { brand: brand.name } });
        }
      },
    };
  },
});
