/**
 * @fileoverview prefer-readonly-component-props — Require readonly properties on exported React component prop contracts.
 */

import type { Fixer, Suggestion } from "@oxlint/plugins";

import { type Context, defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachAstChild, parentOf, unwrapExpression, type VisitorKeys } from "../utils/ast.js";
import { nativeTypes } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";
import { tsrsServices } from "../utils/tsrs-services.js";

const NAME = "prefer-readonly-component-props";
const DESCRIPTION = "Require readonly properties on exported React component prop contracts.";
const PROPS_NAME_PATTERN = /^(?:[A-Z][A-Za-z0-9]*)?Props$/u;
const PASCAL_CASE_PATTERN = /^[A-Z][A-Za-z0-9]*$/u;
const NON_TS_JS_EXT = /\.[cm]?jsx?$/i;
const NON_JSX_TS_EXT = /\.[cm]?ts$/i;
const NO_DEFAULT_LIB = /^\/\s*<reference\b[^>]*\bno-default-lib\s*=\s*["']true["']/u;
const FC_TYPE_NAMES: ReadonlySet<string> = new Set([
  "FC",
  "FunctionComponent",
  "VFC",
  "VoidFunctionComponent",
  "SFC",
  "StatelessComponent",
]);

type PropsDeclaration = ESTree.TSInterfaceDeclaration | ESTree.TSTypeAliasDeclaration;
type ComponentFunction = ESTree.Function | ESTree.ArrowFunctionExpression;

interface TopLevelPropsDecl {
  readonly decl: PropsDeclaration;
  readonly exported: boolean;
}

interface UnwrappedComponent {
  readonly fn: ComponentFunction;
  readonly forwardRefPropsType: ESTree.TSType | undefined;
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    hasSuggestions: true,
    docs: { description: DESCRIPTION, url: docsUrl(NAME) },
    schema: [{
      type: "object",
      properties: { fixStyle: { enum: ["property", "private-wrapper"] } },
      additionalProperties: false,
    }],
    messages: {
      mutableComponentProp:
        "Mark React component prop `{{name}}` as `readonly` (or wrap the props type in `Readonly<...>`) so props remain immutable.",
      wrapProps: "Wrap the whole props literal in `Readonly<...>`.",
    },
  },
  createOnce(context) {
    const declarations = new Map<string, TopLevelPropsDecl[]>();
    const exportedPropsNames = new Set<string>();
    const componentParamTypes = new Set<string>();
    const reported = new Set<ESTree.TSPropertySignature>();
    let allowJsx = false;

    function inspectStatement(statement: ESTree.Statement): void {
      if (statement.type === "ExportNamedDeclaration") {
        inspectExportNamed(statement);
        return;
      }
      if (statement.type === "ExportDefaultDeclaration") {
        inspectExportDefault(statement);
        return;
      }
      if (
        statement.type === "TSInterfaceDeclaration" ||
        statement.type === "TSTypeAliasDeclaration" ||
        statement.type === "FunctionDeclaration" ||
        statement.type === "VariableDeclaration"
      ) {
        inspectDeclaration(statement, false);
      }
    }

    function inspectExportNamed(statement: ESTree.ExportNamedDeclaration): void {
      const { declaration } = statement;
      if (declaration !== null) {
        inspectDeclaration(declaration, true);
        return;
      }
      if (statement.source !== null) return;
      for (const specifier of statement.specifiers) {
        if (specifier.local.type !== "Identifier") continue;
        const exportedAsProps =
          PROPS_NAME_PATTERN.test(specifier.local.name) ||
          (specifier.exported.type === "Identifier" && PROPS_NAME_PATTERN.test(specifier.exported.name));
        if (exportedAsProps) exportedPropsNames.add(specifier.local.name);
      }
    }

    function inspectExportDefault(statement: ESTree.ExportDefaultDeclaration): void {
      const { declaration } = statement;
      if (declaration.type === "TSInterfaceDeclaration") {
        recordDeclaration(declaration, true);
        return;
      }
      if (!allowJsx) return;
      if (declaration.type === "FunctionDeclaration") {
        inspectFunctionDeclaration(declaration, true);
        return;
      }
      if (
        declaration.type === "ArrowFunctionExpression" ||
        declaration.type === "FunctionExpression" ||
        declaration.type === "CallExpression" ||
        declaration.type === "TSAsExpression" ||
        declaration.type === "TSSatisfiesExpression" ||
        declaration.type === "TSNonNullExpression"
      ) {
        const unwrapped = unwrapComponentInit(declaration);
        if (unwrapped !== null) {
          inspectComponent(firstParamType(unwrapped.fn.params), unwrapped.forwardRefPropsType, unwrapped.fn.body);
        }
      }
    }

    function inspectDeclaration(declaration: ESTree.Declaration, exported: boolean): void {
      if (declaration.type === "TSInterfaceDeclaration" || declaration.type === "TSTypeAliasDeclaration") {
        recordDeclaration(declaration, exported);
        return;
      }
      if (!allowJsx) return;
      if (declaration.type === "FunctionDeclaration") {
        inspectFunctionDeclaration(declaration, false);
        return;
      }
      if (declaration.type === "VariableDeclaration") {
        inspectVariableDeclaration(declaration);
      }
    }

    function recordDeclaration(decl: PropsDeclaration, exported: boolean): void {
      if (decl.declare) return;
      const name = decl.id.name;
      const existing = declarations.get(name);
      if (existing === undefined) {
        declarations.set(name, [{ decl, exported }]);
        return;
      }
      existing.push({ decl, exported });
    }

    function inspectFunctionDeclaration(node: ESTree.Function, isDefaultExport: boolean): void {
      const isComponentName = node.id === null ? isDefaultExport : PASCAL_CASE_PATTERN.test(node.id.name);
      if (!isComponentName) return;
      inspectComponent(firstParamType(node.params), undefined, node.body);
    }

    function inspectVariableDeclaration(declaration: ESTree.VariableDeclaration): void {
      for (const declarator of declaration.declarations) {
        if (declarator.id.type !== "Identifier" || !PASCAL_CASE_PATTERN.test(declarator.id.name)) continue;
        const unwrapped = unwrapComponentInit(declarator.init);
        if (unwrapped === null) continue;
        const extraPropType = unwrapped.forwardRefPropsType ?? fcPropsType(declarator.id);
        inspectComponent(firstParamType(unwrapped.fn.params), extraPropType, unwrapped.fn.body);
      }
    }

    function inspectComponent(
      paramType: ESTree.TSType | undefined,
      extraPropType: ESTree.TSType | undefined,
      body: Node | null | undefined,
    ): void {
      if (
        (!hasInspectableType(paramType) && !hasInspectableType(extraPropType)) ||
        !containsJsx(body, context.sourceCode.visitorKeys)
      ) {
        return;
      }
      if (paramType !== undefined) inspectTypeNode(paramType, true);
      if (extraPropType !== undefined) inspectTypeNode(extraPropType, true);
    }

    function inspectRecordedDeclarations(): void {
      for (const [name, entries] of declarations) {
        const isNamedExport = exportedPropsNames.has(name);
        const isComponentParam = componentParamTypes.has(name);
        for (const { decl, exported } of entries) {
          if (!(exported && PROPS_NAME_PATTERN.test(name)) && !isNamedExport && !isComponentParam) continue;
          if (decl.type === "TSInterfaceDeclaration") {
            reportMutableMembers(decl.body.body);
          } else {
            inspectTypeNode(decl.typeAnnotation, false);
          }
        }
      }
    }

    function inspectTypeNode(typeNode: ESTree.TSType, collectRefs: boolean): void {
      if (isReadonlyWrapped(typeNode)) return;
      if (typeNode.type === "TSTypeLiteral") {
        reportMutableMembers(typeNode.members, typeNode);
        return;
      }
      if (typeNode.type === "TSParenthesizedType") {
        inspectTypeNode(typeNode.typeAnnotation, collectRefs);
        return;
      }
      if (typeNode.type === "TSIntersectionType" || typeNode.type === "TSUnionType") {
        for (const branch of typeNode.types) inspectTypeNode(branch, collectRefs);
        return;
      }
      if (typeNode.type !== "TSTypeReference") return;
      if (isPropsWithChildren(typeNode.typeName)) {
        const wrapped = typeNode.typeArguments?.params[0];
        if (wrapped !== undefined) inspectTypeNode(wrapped, collectRefs);
        return;
      }
      if (collectRefs && typeNode.typeName.type === "Identifier") {
        componentParamTypes.add(typeNode.typeName.name);
      }
    }

    function reportMutableMembers(members: readonly ESTree.TSSignature[], literal?: ESTree.TSTypeLiteral): void {
      const source = context.sourceCode;
      const fixOptions = context.options[0] as { readonly fixStyle?: string } | undefined;
      const preferWrapper = fixOptions?.fixStyle === "private-wrapper";
      let wrapper: Suggestion | null | undefined;
      for (const member of members) {
        if (member.type !== "TSPropertySignature" || member.readonly || member.computed || reported.has(member)) {
          continue;
        }
        reported.add(member);
        const name = member.key.type === "Identifier" ? member.key.name : source.getText(member.key);
        const firstFinding = wrapper === undefined;
        if (firstFinding) wrapper = literal === undefined ? null : readonlyWrapperSuggestion(literal, context) ?? null;
        context.report({
          node: member,
          messageId: "mutableComponentProp",
          data: { name },
          ...(!(preferWrapper && wrapper) && ({ fix: (fixer: Fixer) => fixer.insertTextBefore(member.key, "readonly ") })),
          ...(!!(firstFinding && wrapper) && ({ suggest: [wrapper] })),
        });
      }
    }

    return {
      before() {
        declarations.clear();
        exportedPropsNames.clear();
        componentParamTypes.clear();
        reported.clear();
        const text = context.sourceCode.text;
        if (isTestFile(context) || isGeneratedFile(context, text) || NON_TS_JS_EXT.test(context.filename)) {
          return false;
        }
        allowJsx = !NON_JSX_TS_EXT.test(context.filename);
        if (!allowJsx) return text.includes("Props") && text.includes("export");
        return text.includes("<") || text.includes("Props");
      },
      Program(program) {
        for (const statement of program.body) inspectStatement(statement);
        inspectRecordedDeclarations();
      },
    };
  },
});

function readonlyWrapperSuggestion(literal: ESTree.TSTypeLiteral, context: Context): Suggestion | undefined {
  const source = context.sourceCode;
  if (!canWrapLiteral(literal, source)) return undefined;
  const builtin = tsrsServices(context)?.run((file) => {
    const native = nativeTypes(file);
    const location = native.node(literal);
    return location !== undefined && native.ast.isExternalModule(native.source) &&
      file.program.getCompilerOptions()["noLib"] !== true &&
      file.isDefaultLibrarySymbol(native.checker.resolveName("Readonly", native.sync.SymbolFlags.Type, location, false));
  });
  if (builtin !== true) return undefined;
  return { messageId: "wrapProps", fix: (fixer) => fixer.replaceText(literal, `Readonly<${source.getText(literal)}>`) };
}

function canWrapLiteral(literal: ESTree.TSTypeLiteral, source: SourceCode): boolean {
  const { start, end } = literal.loc;
  return end.line > start.line &&
    literal.members.every((member) => {
      // Readonly<infer T> can recover existing modifiers from the wrapped input.
      if (member.type !== "TSPropertySignature" || member.readonly || member.computed ||
        member.loc.start.line <= start.line || member.loc.end.line >= end.line) return false;
      let type = member.typeAnnotation?.typeAnnotation;
      while (type?.type === "TSParenthesizedType") type = type.typeAnnotation;
      return type?.type !== "TSTypeOperator" || type.operator !== "unique";
    }) &&
    isPrivateJsxParameter(literal, source) &&
    source.getCommentsInside(literal).length === 0 &&
    source.getDisableDirectives().directives.length === 0 &&
    !source.getAllComments().some((comment) => comment.type === "Line" && NO_DEFAULT_LIB.test(comment.value));
}

function isPrivateJsxParameter(literal: ESTree.TSTypeLiteral, source: SourceCode): boolean {
  let declaration = parentOf(literal);
  while (declaration !== null && declaration.type !== "FunctionDeclaration") declaration = parentOf(declaration);
  if (declaration === null || declaration.id === null || parentOf(declaration)?.type !== "Program") return false;
  const name = declaration.id.name;
  const binding = source.getDeclaredVariables(declaration).find((variable) => variable.name === name);
  if (binding?.defs.length !== 1 || binding.references.length === 0) return false;
  return binding.references.every(({ identifier }) => {
    const tag = parentOf(identifier);
    if (
      (tag?.type !== "JSXOpeningElement" && tag?.type !== "JSXClosingElement") ||
      tag.name.type !== "JSXIdentifier" ||
      tag.name.range[0] !== identifier.range[0]
    ) return false;
    // A spread can expose the whole contextual props type through an inferred declaration.
    if (tag.type === "JSXOpeningElement") {
      if (tag.attributes.some((attribute) => attribute.type === "JSXSpreadAttribute")) return false;
      // JSX's managed attributes can make a yield infer the whole props type as a generator input.
      for (let owner = parentOf(tag); owner !== null; owner = parentOf(owner)) {
        if ((owner.type === "FunctionDeclaration" || owner.type === "FunctionExpression") && owner.generator) return false;
      }
    }
    return true;
  });
}

function firstParamType(params: readonly ESTree.ParamPattern[]): ESTree.TSType | undefined {
  const firstParam = params[0];
  if (firstParam === undefined) return undefined;
  const target = firstParam.type === "AssignmentPattern" ? firstParam.left : firstParam;
  if (target.type === "Identifier" || target.type === "ObjectPattern") {
    return target.typeAnnotation?.typeAnnotation;
  }
  return undefined;
}

function fcPropsType(id: ESTree.BindingIdentifier): ESTree.TSType | undefined {
  const typeNode = id.typeAnnotation?.typeAnnotation;
  if (
    typeNode === undefined ||
    typeNode.type !== "TSTypeReference" ||
    !isReactTypeName(typeNode.typeName, (name) => FC_TYPE_NAMES.has(name))
  ) {
    return undefined;
  }
  return typeNode.typeArguments?.params[0];
}

function unwrapComponentInit(init: ESTree.Expression | null): UnwrappedComponent | null {
  let current: Node | null = init;
  let forwardRefPropsType: ESTree.TSType | undefined;
  while (current !== null) {
    current = unwrapExpression(current);
    if (current.type === "ArrowFunctionExpression" || current.type === "FunctionExpression") {
      return { fn: current, forwardRefPropsType };
    }
    if (current.type !== "CallExpression") return null;
    const kind = callWrapperKind(current.callee);
    if (kind === null) return null;
    if (kind === "forwardRef" && forwardRefPropsType === undefined) {
      forwardRefPropsType = current.typeArguments?.params[1];
    }
    const firstArg = current.arguments[0];
    if (firstArg === undefined || firstArg.type === "SpreadElement") return null;
    current = firstArg;
  }
  return null;
}

function callWrapperKind(callee: Node): "memo" | "forwardRef" | null {
  const target = unwrapExpression(callee);
  if (target.type === "Identifier") {
    return target.name === "memo" || target.name === "forwardRef" ? target.name : null;
  }
  if (target.type === "MemberExpression") {
    const object = unwrapExpression(target.object);
    const property = getPropertyName(target);
    if (object.type === "Identifier" && object.name === "React" && (property === "memo" || property === "forwardRef")) {
      return property;
    }
  }
  return null;
}

function hasInspectableType(typeNode: ESTree.TSType | undefined): boolean {
  if (typeNode === undefined || isReadonlyWrapped(typeNode)) return false;
  if (typeNode.type === "TSTypeLiteral") return typeNode.members.length > 0;
  if (typeNode.type === "TSParenthesizedType") return hasInspectableType(typeNode.typeAnnotation);
  if (typeNode.type === "TSIntersectionType" || typeNode.type === "TSUnionType") {
    return typeNode.types.some(hasInspectableType);
  }
  if (typeNode.type !== "TSTypeReference") return false;
  if (isPropsWithChildren(typeNode.typeName)) {
    return hasInspectableType(typeNode.typeArguments?.params[0]);
  }
  return typeNode.typeName.type === "Identifier";
}

function containsJsx(node: Node | null | undefined, visitorKeys: VisitorKeys): boolean {
  if (node === null || node === undefined) return false;
  if (node.type === "JSXElement" || node.type === "JSXFragment") return true;
  return forEachAstChild(node, visitorKeys, (child) => containsJsx(child, visitorKeys));
}

function isReadonlyWrapped(typeNode: ESTree.TSType): boolean {
  return (
    typeNode.type === "TSTypeReference" &&
    typeNode.typeName.type === "Identifier" &&
    typeNode.typeName.name === "Readonly"
  );
}

function isPropsWithChildren(typeName: ESTree.TSTypeName): boolean {
  return isReactTypeName(typeName, (name) => name === "PropsWithChildren");
}

function isReactTypeName(typeName: ESTree.TSTypeName, matches: (name: string) => boolean): boolean {
  if (typeName.type === "Identifier") return matches(typeName.name);
  return (
    typeName.type === "TSQualifiedName" &&
    typeName.left.type === "Identifier" &&
    typeName.left.name === "React" &&
    matches(typeName.right.name)
  );
}
