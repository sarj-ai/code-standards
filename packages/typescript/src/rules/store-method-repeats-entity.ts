/** @fileoverview store-method-repeats-entity — reserve store method names for actions and qualifiers. */

import { split } from "change-case";

import { defineRule, type ESTree } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";

const NAME = "store-method-repeats-entity";
const OWNER_SUFFIX = /(?:Store|Repository)$/u;
const ACTIONS: ReadonlySet<string> = new Set(["add", "count", "create", "delete", "export", "find", "get", "insert",
  "list", "load", "read", "remove", "save", "update", "upsert", "write"]);
const QUALIFIERS: ReadonlySet<string> = new Set(["after", "before", "by", "for", "from", "in", "of", "on", "to", "with", "without"]);

function roleWords(name: string): string[] {
  return split(name).map(word => word.toLowerCase());
}

function suggestedName(method: string, entity: readonly string[]): string | null {
  const [action, ...objects] = roleWords(method);
  if (action === undefined || !ACTIONS.has(action)) return null;
  for (let start = 0; start < entity.length; start += 1) {
    const repeated = entity.slice(start);
    const noun = repeated.at(-1);
    const lastWord = objects[repeated.length - 1];
    if (noun === undefined || lastWord === undefined || !pluralMatch(lastWord, noun)) continue;
    const qualifier = objects[repeated.length];
    if ((qualifier === undefined || QUALIFIERS.has(qualifier)) &&
      repeated.slice(0, -1).every((word, index) => objects[index] === word)) {
      return action + objects.slice(repeated.length).map(word => word.charAt(0).toUpperCase() + word.slice(1)).join("");
    }
  }
  return null;
}

function pluralMatch(actual: string, entity: string): boolean {
  return actual === entity || actual === `${entity}s` ||
    (/(?:s|x|ch|sh)$/u.test(entity) && actual === `${entity}es`) ||
    (entity.endsWith("y") && actual === `${entity.slice(0, -1)}ies`);
}

type Member = ESTree.TSInterfaceBody["body"][number] | ESTree.ClassBody["body"][number];

function publicMethod(member: Member) {
  if ((member.type !== "TSMethodSignature" && member.type !== "MethodDefinition" && member.type !== "TSAbstractMethodDefinition") ||
    member.kind !== "method" || member.computed || member.key.type !== "Identifier" ||
    (member.type !== "TSMethodSignature" &&
      (member.static || member.accessibility === "private" || member.accessibility === "protected" || member.override))) return null;
  return member.key;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Keep store method names focused on their action and qualifier.", url: docsUrl(NAME) },
    schema: [],
    messages: { repeated: "This method repeats the store's entity. Use `{{name}}` and update its callers and implementations." },
  },
  createOnce(context) {
    function check(name: string, members: readonly Member[]): void {
      const stem = name.replace(OWNER_SUFFIX, "");
      if (stem === name || stem.length === 0) return;
      const entity = roleWords(stem);
      const reported = new Set<string>();
      for (const member of members) {
        const method = publicMethod(member);
        if (method === null || reported.has(method.name)) continue;
        const suggested = suggestedName(method.name, entity);
        if (suggested === null || members.some(other => other !== member && publicMethod(other)?.name === suggested)) continue;
        reported.add(method.name);
        context.report({ node: method, messageId: "repeated", data: { name: suggested } });
      }
    }
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text);
      },
      TSInterfaceDeclaration(node) {
        if (node.extends.length === 0) check(node.id.name, node.body.body);
      },
      ClassDeclaration(node) {
        if (node.id !== null && node.superClass === null) check(node.id.name, node.body.body);
      },
    };
  },
});
