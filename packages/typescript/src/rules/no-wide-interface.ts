/** @fileoverview no-wide-interface — split broad contracts into smaller roles. */

import { defineRule, type ESTree, type Identifier } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";

const NAME = "no-wide-interface";
const MAX_OPERATIONS = 12;

function isCopyCatalog(body: ESTree.TSInterfaceBody): boolean {
  return body.body.every(member => {
    if (member.type !== "TSPropertySignature") return false;
    const annotation = member.typeAnnotation?.typeAnnotation;
    return annotation?.type === "TSStringKeyword" ||
      annotation?.type === "TSFunctionType" && annotation.returnType?.typeAnnotation.type === "TSStringKeyword";
  });
}

function interfaceMethods(body: ESTree.TSInterfaceBody): ReadonlySet<string> {
  const names = new Set<string>();
  for (const member of body.body) {
    const callable = member.type === "TSMethodSignature" && member.kind === "method" ||
      member.type === "TSPropertySignature" && member.typeAnnotation?.typeAnnotation.type === "TSFunctionType";
    if (callable && !member.computed && member.key.type === "Identifier") names.add(member.key.name);
  }
  return names;
}

function abstractMethods(body: ESTree.ClassBody): ReadonlySet<string> {
  const names = new Set<string>();
  for (const member of body.body) {
    if (member.type === "TSAbstractMethodDefinition" && member.kind === "method" && !member.static && !member.computed &&
      member.accessibility !== "private" && member.accessibility !== "protected" && member.key.type === "Identifier") {
      names.add(member.key.name);
    }
  }
  return names;
}

function operationCount(names: ReadonlySet<string>): number {
  let width = names.size;
  for (const name of names) {
    if (name.endsWith("Many") && names.has(name.slice(0, -"Many".length))) width -= 1;
  }
  if (names.has("get") && names.has("getByIds") && !names.has("getMany")) width -= 1;
  return width;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Split contracts that declare more than twelve operations.", url: docsUrl(NAME) },
    schema: [],
    messages: { narrow: "This contract declares {{count}} operations. Split it into roles with at most {{limit}} operations each." },
  },
  createOnce(context) {
    function check(node: Identifier, operations: ReadonlySet<string>): void {
      const count = operationCount(operations);
      if (count > MAX_OPERATIONS) context.report({ node, messageId: "narrow", data: {
        count: String(count), limit: String(MAX_OPERATIONS),
      } });
    }
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text) && !/\.d\.[cm]?ts$/u.test(file.filename);
      },
      TSInterfaceDeclaration(node) {
        if (!isCopyCatalog(node.body)) check(node.id, interfaceMethods(node.body));
      },
      ClassDeclaration(node) {
        if (node.abstract && node.id !== null) check(node.id, abstractMethods(node.body));
      },
    };
  },
});
