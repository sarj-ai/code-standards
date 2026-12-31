/** @fileoverview no-open-status-comparison — Require closed domains for owned status comparisons. */

import type { BindingElement, InterfaceDeclaration } from "tsrs/ast";
import type { NodeHandle, Symbol } from "tsrs/sync";

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import {
  declarationNode,
  type NativeTypes,
  nativeTypes,
  type TsNode,
} from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isPresent } from "../utils/is-present.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";
import { type TsrsFile, tsrsServices, type TsrsType } from "../utils/tsrs-services.js";

import { closedCallerTypes, comparedParameters, type ComparedParameter, literalMembership } from "./_type-shapes-closed-callers.js";
import { closedStringGuards, closedStringMembership, closedStringSwitch } from "./_type-shapes-closed-string.js";

const NAME = "no-open-status-comparison";
const SUMMARY =
  "Use a named literal union for owned status members compared against string literals.";
const DEPENDENCY_PATH = /(?:^|[\\/])node_modules[\\/]/u;
const STATUS_NAME =
  /^(?:status|state|phase|stage|kind|mode|step|outcome)$|(?:Status|State|Phase|Stage)$/u;

const ASHBY_APPLICATION_METHODS: ReadonlyMap<string, readonly string[]> = new Map([
  ["ApplicationInfo", ["getApplicationInfo", "getApplicationInfoStrict"]],
  ["ApplicationArchiveState", ["getApplicationArchiveState"]],
]);

interface Candidate {
  readonly comparison: Node;
  readonly operand: Identifier | ESTree.MemberExpression;
  readonly name: string;
}

function comparisonOperand(node: Node): Node {
  const value = unwrapExpression(node);
  return value.type === "ChainExpression" ? value.expression : value;
}

/** `raw === "x" ? "x" : other` is the boundary check that gives an open value its closed type. */
function parsesLiteral(comparison: ESTree.BinaryExpression, value: string): boolean {
  const choice = parentOf(comparison);
  return comparison.operator === "===" && choice?.type === "ConditionalExpression" && choice.test === comparison &&
    staticString(choice.consequent) === value && constantChoice(choice.alternate);
}

/** Any other expression can pass the unchecked value on. */
function constantChoice(input: Node): boolean {
  const node = unwrapExpression(input);
  if (node.type === "ConditionalExpression") return constantChoice(node.consequent) && constantChoice(node.alternate);
  return node.type === "Literal" || staticString(node) !== null || (node.type === "Identifier" && node.name === "undefined");
}

function comparisonsToReport(
  file: TsrsFile,
  candidates: readonly Candidate[],
  cwd: string,
  sourceCode: SourceCode,
): Node[] {
  const native = nativeTypes(file);
  const types = file.typesOf(candidates.map(({ operand }) => operand));
  const unions = openStringUnions(file, types);
  const open = candidates.filter((_candidate, index) => {
    const type = types[index];
    return type !== undefined && (type.flags === file.flags.String || unions.has(type));
  });
  const symbols = file.symbolsOf(
    open.map(({ operand }) => (operand.type === "MemberExpression" ? operand.property : operand)),
  );
  const seen = new Set<string>();
  const reports: Node[] = [];
  for (const [index, candidate] of open.entries()) {
    // The native view provides concrete declaration handles for the same checker symbols.
    const symbol = symbols[index] as Symbol | undefined;
    const member = statusMember(candidate, symbol, native);
    const declarations = member?.declarations ?? [];
    const keys = declarations.map(({ path, index }) => `${path}:${index}`);
    if (
      keys.every((key) => seen.has(key)) ||
      declarations.some((handle) => {
        if (DEPENDENCY_PATH.test(handle.path) || isGeneratedFile({ filename: handle.path, cwd }))
          return true;
        const node = declarationNode(native, handle);
        if (node === undefined) return true;
        const source = node.getSourceFile();
        return (
          isGeneratedFile({ filename: source.fileName, cwd }, source.text) ||
          providerMember(node, native) ||
          (inlineStatusParameter(candidate.operand, symbol, node, sourceCode, native) &&
            projectsWireStatus(node, native, cwd))
        );
      })
    )
      continue;
    keys.forEach((key) => seen.add(key));
    reports.push(candidate.comparison);
  }
  return reports;
}

function inlineStatusParameter(
  operand: Candidate["operand"],
  symbol: Symbol | undefined,
  member: TsNode,
  source: SourceCode,
  native: NativeTypes,
): boolean {
  if (operand.type !== "Identifier") return false;
  const binding = objectStatusBinding(symbol, native);
  const parameter = binding?.parent.parent;
  if (binding === undefined || binding.initializer !== undefined || parameter === undefined ||
      !native.ast.isParameterDeclaration(parameter) || parameter.initializer !== undefined ||
      parameter.type === undefined ||
      unwrapTypeParentheses(parameter.type, native.ast) !== member.parent)
    return false;
  const variable = findVariable(source.getScope(operand), operand.name);
  const identifier = variable?.defs[0]?.name;
  return variable !== null && variable.defs.length === 1 && identifier !== undefined &&
    native.node(identifier) === binding.name && stableValueBinding(variable);
}

function projectsWireStatus(member: TsNode, native: NativeTypes, cwd: string): boolean {
  const seen = new Set<string>();
  let handle = projectedStatusDeclaration(member, native);
  while (handle !== undefined) {
    if (DEPENDENCY_PATH.test(handle.path) || isGeneratedFile({ filename: handle.path, cwd }))
      return true;
    const key = `${handle.path}:${handle.index}`;
    if (seen.has(key)) return false;
    seen.add(key);
    const target = declarationNode(native, handle);
    if (target === undefined) return false;
    const source = target.getSourceFile();
    if (isGeneratedFile({ filename: source.fileName, cwd }, source.text) || providerMember(target, native))
      return true;
    handle = projectedStatusDeclaration(target, native);
  }
  return false;
}

function projectedStatusDeclaration(member: TsNode, native: NativeTypes): NodeHandle | undefined {
  const { ast, checker, sync } = native;
  if (!ast.isPropertySignatureDeclaration(member) || member.type === undefined ||
      (!ast.isIdentifier(member.name) && !ast.isStringLiteral(member.name)))
    return undefined;
  const name = member.name.text;
  if (!STATUS_NAME.test(name)) return undefined;
  const projection = stringProjection(member.type, native);
  if (!ast.isIndexedAccessTypeNode(projection)) return undefined;
  const index = unwrapTypeParentheses(projection.indexType, ast);
  if (!ast.isLiteralTypeNode(index) || !ast.isStringLiteral(index.literal) ||
      index.literal.text !== name) return undefined;

  const objectType = unwrapTypeParentheses(projection.objectType, ast);
  if (!ast.isTypeReferenceNode(objectType) || objectType.typeArguments !== undefined) return undefined;
  const reference = checker.getSymbolAtLocation(objectType.typeName);
  if (reference === undefined) return undefined;
  const owner = (reference.flags & sync.SymbolFlags.Alias) === 0 ? reference : checker.getAliasedSymbol(reference);
  const [ownerHandle, otherOwner] = owner.declarations;
  if (ownerHandle === undefined || otherOwner !== undefined) return undefined;
  const ownerDeclaration = declarationNode(native, ownerHandle);
  if (ownerDeclaration === undefined) return undefined;
  const shape = ast.isTypeAliasDeclaration(ownerDeclaration)
    ? unwrapTypeParentheses(ownerDeclaration.type, ast)
    : ownerDeclaration;
  if (!ast.isInterfaceDeclaration(shape) && !ast.isTypeLiteralNode(shape)) return undefined;

  const property = checker.getPropertyOfType(checker.getTypeAtLocation(objectType), name);
  const [handle, otherDeclaration] = property?.declarations ?? [];
  if (handle === undefined || otherDeclaration !== undefined) return undefined;
  const declaration = declarationNode(native, handle);
  return declaration?.parent === shape ? handle : undefined;
}

function stringProjection(annotation: TsNode, { ast }: NativeTypes): TsNode {
  const type = unwrapTypeParentheses(annotation, ast);
  if (!ast.isIntersectionTypeNode(type)) return type;
  const [left, right, extra] = type.types;
  if (left === undefined || right === undefined || extra !== undefined) return type;
  const first = unwrapTypeParentheses(left, ast);
  const second = unwrapTypeParentheses(right, ast);
  if (first.kind === ast.SyntaxKind.StringKeyword) return second;
  return second.kind === ast.SyntaxKind.StringKeyword ? first : type;
}

function unwrapTypeParentheses(type: TsNode, ast: NativeTypes["ast"]): TsNode {
  while (ast.isParenthesizedTypeNode(type)) type = type.type;
  return type;
}

function openStringUnions(
  file: TsrsFile,
  types: readonly (TsrsType | undefined)[],
): ReadonlySet<TsrsType> {
  const { String: string, Null: nil, Undefined: missing } = file.flags;
  const unions = [...new Set(types.filter(isPresent).filter((type) => type.isUnionType()))];
  const parts = file.batch(unions.map((type) => type.getTypes.gen()));
  return new Set(
    unions.filter((_type, index) => {
      const members = parts[index] ?? [];
      return (
        members.some((member) => member.flags === string) &&
        members.every(
          (member) => member.flags === string || member.flags === nil || member.flags === missing,
        )
      );
    }),
  );
}

function statusMember(
  candidate: Candidate,
  symbol: Symbol | undefined,
  native: NativeTypes,
): Symbol | undefined {
  const { ast, checker } = native;
  if (candidate.operand.type === "MemberExpression") {
    if (symbol !== undefined) return symbol;
    const receiver = native.outerNode(candidate.operand.object);
    if (receiver === undefined) return undefined;
    return checker.getPropertyOfType(
      checker.getNonNullableType(checker.getTypeAtLocation(receiver)),
      candidate.name,
    );
  }

  const binding = objectStatusBinding(symbol, native);
  if (binding === undefined) return undefined;
  const key = binding.propertyName ?? binding.name;
  if (key === undefined || (!ast.isIdentifier(key) && !ast.isStringLiteral(key))) return undefined;
  return checker.getPropertyOfType(checker.getTypeAtLocation(binding.parent), key.text);
}

function objectStatusBinding(symbol: Symbol | undefined, native: NativeTypes): BindingElement | undefined {
  const { ast } = native;
  const handle = symbol?.declarations[0];
  if (handle?.kind !== ast.SyntaxKind.BindingElement || symbol?.declarations.length !== 1)
    return undefined;
  const binding = declarationNode(native, handle);
  if (
    binding === undefined ||
    !ast.isBindingElement(binding) ||
    !ast.isObjectBindingPattern(binding.parent) ||
    binding.dotDotDotToken !== undefined
  )
    return undefined;
  return binding;
}

function providerMember(member: TsNode, native: NativeTypes): boolean {
  const { ast } = native;
  if (!ast.isPropertySignatureDeclaration(member) || !ast.isIdentifier(member.name)) return false;
  const name = member.name.text;
  const declaration = member.parent;
  if (
    name === "state" &&
    ast.isInterfaceDeclaration(declaration) &&
    declaration.name.text === "PullRequest"
  ) {
    return (
      hasWireFields(
        declaration,
        ["number", "baseRefOid", "headRefOid", "baseRepository"],
        native,
      ) || hasWireFields(declaration, ["number", "created_at", "base", "head", "labels"], native)
    );
  }
  if (
    name === "mode" &&
    ast.isTypeLiteralNode(declaration) &&
    ast.isParameterDeclaration(declaration.parent)
  ) {
    const consumer = declaration.parent.parent;
    return (
      ast.isFunctionDeclaration(consumer) &&
      consumer.name?.text === "isSlackSnippetFile" &&
      hasWireFields(declaration, ["filetype"], native)
    );
  }
  return name === "status" && providerStatus(declaration, native);
}

function providerStatus(declaration: TsNode, native: NativeTypes): boolean {
  const { ast } = native;
  if (
    ast.isInterfaceDeclaration(declaration) &&
    declaration.name.text === "AshbyDirectoryApplication"
  ) {
    return hasWireFields(
      declaration,
      ["candidateId", "stageId", "stageTitle", "archivedAt"],
      native,
    );
  }
  for (let owner: TsNode | undefined = declaration; owner !== undefined; owner = owner.parent) {
    if (
      ast.isPropertySignatureDeclaration(owner) &&
      ast.isIdentifier(owner.name) &&
      owner.name.text === "verification" &&
      ast.isInterfaceDeclaration(owner.parent) &&
      owner.parent.name.text === "ClerkEmailAddressLike"
    )
      return true;
    if (
      ast.isMethodSignatureDeclaration(owner) &&
      ast.isIdentifier(owner.name) &&
      owner.name.text === "getApplicationInfo" &&
      ast.isTypeLiteralNode(owner.parent) &&
      ast.isIntersectionTypeNode(owner.parent.parent)
    ) {
      const port = owner.parent.parent.parent;
      return (
        ast.isPropertySignatureDeclaration(port) &&
        ast.isIdentifier(port.name) &&
        port.name.text === "ashby"
      );
    }
    if (ast.isInterfaceDeclaration(owner)) return ashbyClientReturns(owner, native);
  }
  return false;
}

function ashbyClientReturns(contract: InterfaceDeclaration, native: NativeTypes): boolean {
  const { ast } = native;
  const methods = ASHBY_APPLICATION_METHODS.get(contract.name.text);
  if (methods === undefined) return false;
  const methodSet = new Set(methods);
  return contract
    .getSourceFile()
    .statements.some(
      (statement) =>
        ast.isInterfaceDeclaration(statement) &&
        statement.name.text === "IAshbyClient" &&
        statement.members.some(
          (member) =>
            ast.isMethodSignatureDeclaration(member) &&
            ast.isIdentifier(member.name) &&
            methodSet.has(member.name.text) &&
            returnTypeReferences(member.type, contract.name.text, native),
        ),
    );
}

function returnTypeReferences(
  type: TsNode | undefined,
  name: string,
  native: NativeTypes,
): boolean {
  const { ast } = native;
  if (type === undefined || !ast.isTypeReferenceNode(type)) return false;
  return (
    type.typeArguments?.some((argument) =>
      (ast.isUnionTypeNode(argument) ? argument.types : [argument]).some(
        (part) =>
          ast.isTypeReferenceNode(part) &&
          ast.isIdentifier(part.typeName) &&
          part.typeName.text === name,
      ),
    ) === true
  );
}

function hasWireFields(
  owner: { readonly members: readonly TsNode[] },
  fields: readonly string[],
  native: NativeTypes,
): boolean {
  const { ast } = native;
  const names = new Set(
    owner.members.flatMap((node) =>
      ast.isPropertySignatureDeclaration(node) &&
      (ast.isIdentifier(node.name) || ast.isStringLiteral(node.name))
        ? [node.name.text]
        : [],
    ),
  );
  return fields.every((name) => names.has(name));
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      noOpenStatusComparison: SUMMARY,
      closedStringDispatch: "Use a named literal union for the closed string domain of {{binding}}.",
      closedCallerUnion: "Declare {{parameter}} as {{type}} instead of string. Every caller passes this closed union.",
    },
  },
  createOnce(context) {
    let candidates: Candidate[] = [];
    let parameters: ComparedParameter[] = [];
    const reportedBindings = new Set<TsVariable>();

    function reportBinding(binding: TsVariable | null, node: Node): void {
      if (binding === null || reportedBindings.has(binding)) return;
      reportedBindings.add(binding);
      context.report({ node, messageId: "closedStringDispatch", data: { binding: binding.name } });
    }

    function collect(expression: Node, comparison: Node): void {
      const operand = comparisonOperand(expression);
      if (operand.type !== "Identifier" && operand.type !== "MemberExpression") return;
      const name = operand.type === "Identifier" ? operand.name : getPropertyName(operand);
      if (name !== null && STATUS_NAME.test(name)) candidates.push({ comparison, operand, name });
    }

    const collectParameters = (node: ESTree.Function | ESTree.ArrowFunctionExpression): void => {
      parameters.push(...comparedParameters(node, context.sourceCode));
    };

    return {
      before() {
        candidates = [];
        parameters = [];
        reportedBindings.clear();
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text);
      },
      ArrowFunctionExpression: collectParameters,
      FunctionDeclaration: collectParameters,
      FunctionExpression: collectParameters,
      BinaryExpression(node) {
        if (node.operator !== "===" && node.operator !== "!==") return;
        const left = staticString(node.left);
        const value = left ?? staticString(node.right);
        // An empty string asks whether a state is set, not which one it is.
        if (value === null || value === "" || parsesLiteral(node, value)) return;
        collect(left === null ? node.left : node.right, node);
      },
      BlockStatement(node) {
        for (const [binding, fallback] of closedStringGuards(node, context.sourceCode)) reportBinding(binding, fallback);
      },
      IfStatement(node) {
        reportBinding(closedStringMembership(node, context.sourceCode), node);
      },
      SwitchStatement(node) {
        reportBinding(closedStringSwitch(node, context.sourceCode), node.discriminant);
      },
      SwitchCase(node) {
        const statement = parentOf(node);
        const value = staticString(node.test);
        if (statement?.type === "SwitchStatement" && value !== null && value !== "")
          collect(statement.discriminant, node);
      },
      CallExpression(node) {
        const membership = literalMembership(node);
        if (membership !== null) collect(membership.argument, node);
      },
      "Program:exit"() {
        const open = parameters.filter(({ binding }) => !reportedBindings.has(binding));
        if (candidates.length === 0 && open.length === 0) return;
        const found = tsrsServices(context)?.run((file) => ({
          comparisons: comparisonsToReport(file, candidates, context.cwd, context.sourceCode),
          // Another file can call a script's functions.
          unions: file.ast.isExternalModule(nativeTypes(file).source) ? closedCallerTypes(file, open) : new Map<Identifier, string>(),
        }));
        for (const node of found?.comparisons ?? []) context.report({ node, messageId: "noOpenStatusComparison" });
        for (const [node, type] of found?.unions ?? [])
          context.report({ node, messageId: "closedCallerUnion", data: { parameter: node.name, type } });
      },
    };
  },
});
