/** @fileoverview inline-single-use-local — Inline a local used only by the next statement. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable } from "../utils/static-string.js";
import { hasIdentifierNamed } from "../utils/unused-private-binding.js";

const NAME = "inline-single-use-local";
const SUMMARY = "Inline a local used only by the next statement.";
const MAX_EXPRESSION_LENGTH = 80;
const MAX_LINE_LENGTH = 120;
const INITIALIZERS: ReadonlySet<string> = new Set(["AwaitExpression", "CallExpression", "MemberExpression", "NewExpression"]);

function explicitReturnFix(source: Readonly<SourceCode>, block: ESTree.BlockStatement, consumer: ESTree.Statement, read: Node): boolean {
  if (consumer.type !== "ReturnStatement" || consumer.argument !== read) return false;
  const owner = parentOf(block);
  if (owner?.type !== "FunctionDeclaration" || owner.id === null || owner.returnType != null || owner.generator ||
    parentOf(owner)?.type !== "Program" || source.ast.sourceType !== "module" ||
    source.getCommentsInside(owner).length !== 0 || !source.ast.body.some(statement =>
    statement.type === "ImportDeclaration" || statement.type === "ExportNamedDeclaration" ||
    statement.type === "ExportDefaultDeclaration" || statement.type === "ExportAllDeclaration")) return false;
  const binding = source.getDeclaredVariables(owner).find(variable => variable.name === owner.id?.name);
  return binding?.defs.length === 1 && binding.references.every(reference => {
    const callee = outerExpression(reference.identifier);
    const call = parentOf(callee);
    return call?.type === "CallExpression" && !call.optional && call.callee === callee;
  });
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: { inline: "This local only feeds the next statement. Inline its initializer at the single use." },
  },
  createOnce(context) {
    return {
      before() {
        const path = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(path) || isGeneratedFile(path, context.sourceCode.text) || hasIdentifierNamed(context.sourceCode, "eval")) return false;
        return undefined;
      },
      VariableDeclaration(declaration) {
        const candidate = declaration.declarations[0];
        if (declaration.kind !== "const" || declaration.declarations.length !== 1 || candidate?.id.type !== "Identifier" ||
          candidate.id.typeAnnotation != null || candidate.init === null || !INITIALIZERS.has(candidate.init.type) ||
          declaration.loc.start.line !== declaration.loc.end.line) return;
        const block = parentOf(declaration);
        if (block?.type !== "BlockStatement") return;
        const consumer = block.body[block.body.indexOf(declaration) + 1];
        if (consumer?.type !== "ReturnStatement" || consumer.loc.start.line !== declaration.loc.end.line + 1) return;
        const read = consumer.argument;
        if (read?.type !== "Identifier" || read.name !== candidate.id.name) return;
        const source = context.sourceCode;
        const declarationScope = source.getScope(candidate.id);
        const scope = declarationScope.variableScope;
        if (scope.type !== "function") return;
        const binding = findVariable(declarationScope, candidate.id.name);
        if (binding?.defs.length !== 1 || binding.defs[0]?.node !== candidate ||
          binding.references.some(reference => reference.isTypeReference || reference.isWrite() && !reference.init)) return;
        const reads = binding.references.filter(reference => reference.isRead());
        if (reads.length !== 1 || reads[0]?.identifier !== read || reads[0].from.variableScope !== scope ||
          source.getCommentsInside(declaration).length > 0 || source.text.slice(declaration.range[1], consumer.range[0]).trim() !== "") return;
        const value = source.getText(candidate.init);
        const line = source.lines[read.loc.start.line - 1];
        if (value.length > MAX_EXPRESSION_LENGTH || line === undefined || line.length - candidate.id.name.length + value.length > MAX_LINE_LENGTH) return;
        const start = declaration.range[0] - declaration.loc.start.column;
        const end = declaration.range[1];
        const isolatedLine = source.text.slice(start, declaration.range[0]).trim() === "";
        const joinsLineEndings = source.text[start - 1] === "\r" && source.text[end] === "\n";
        if (!isolatedLine || joinsLineEndings || !explicitReturnFix(source, block, consumer, read)) {
          context.report({ node: declaration, messageId: "inline" });
          return;
        }
        context.report({
          node: declaration,
          messageId: "inline",
          fix: fixer => [fixer.removeRange([start, end]), fixer.replaceText(read, value)],
        });
      },
    };
  },
});
