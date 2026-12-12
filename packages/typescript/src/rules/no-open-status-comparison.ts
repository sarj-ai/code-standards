/** @fileoverview no-open-status-comparison — Require closed domains for owned status comparisons. */

import type { InterfaceDeclaration } from "tsrs/ast";
import type { Symbol } from "tsrs/sync";

import { defineRule, type ESTree, type Identifier, type Node, type TsVariable } from "../types.js";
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
import { getPropertyName, staticString } from "../utils/static-string.js";
import { type TsrsFile, tsrsServices, type TsrsType } from "../utils/tsrs-services.js";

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

function comparisonsToReport(
  file: TsrsFile,
  candidates: readonly Candidate[],
  cwd: string,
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
    const member = statusMember(candidate, symbols[index] as Symbol | undefined, native);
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
          providerMember(node, native)
        );
      })
    )
      continue;
    keys.forEach((key) => seen.add(key));
    reports.push(candidate.comparison);
  }
  return reports;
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
  const key = binding.propertyName ?? binding.name;
  if (key === undefined || (!ast.isIdentifier(key) && !ast.isStringLiteral(key))) return undefined;
  return checker.getPropertyOfType(checker.getTypeAtLocation(binding.parent), key.text);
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
    },
  },
  createOnce(context) {
    let candidates: Candidate[] = [];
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

    return {
      before() {
        candidates = [];
        reportedBindings.clear();
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text);
      },
      BinaryExpression(node) {
        if (node.operator !== "===" && node.operator !== "!==") return;
        if (staticString(node.left) !== null) collect(node.right, node);
        else if (staticString(node.right) !== null) collect(node.left, node);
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
        if (statement?.type === "SwitchStatement" && staticString(node.test) !== null)
          collect(statement.discriminant, node);
      },
      CallExpression(node) {
        const callee = comparisonOperand(node.callee);
        const argument = node.arguments[0];
        if (
          callee.type !== "MemberExpression" ||
          getPropertyName(callee) !== "includes" ||
          node.arguments.length !== 1 ||
          argument === undefined
        )
          return;
        const list = unwrapExpression(callee.object);
        if (
          list.type === "ArrayExpression" &&
          list.elements.length > 0 &&
          list.elements.every((element) => staticString(element) !== null)
        )
          collect(argument, node);
      },
      "Program:exit"() {
        if (candidates.length === 0) return;
        const reports =
          tsrsServices(context)?.run((file) =>
            comparisonsToReport(file, candidates, context.cwd),
          ) ?? [];
        for (const node of reports) context.report({ node, messageId: "noOpenStatusComparison" });
      },
    };
  },
});
