/** @fileoverview no-layout-copy-in-loading — share repeated route layout between a Next.js page and its loading state. */

import { resolve } from "node:path";

import { defineRule, type ESTree } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";

import { routeClassList, routeClassSources } from "./_loading-route-classes.js";

const NAME = "no-layout-copy-in-loading";
const LOADING_FILE = /(?:^|\/)app\/(?:.*\/)?loading\.tsx$/u;
const MINIMUM_COPIES = 3;
const MINIMUM_CLASSES = 3;

interface RuleOptions {
  readonly minimumCopies?: number;
  readonly minimumClasses?: number;
}

interface LoadingElement {
  readonly node: ESTree.JSXOpeningElement;
  readonly key: string;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Share a Next.js route's layout when its loading component repeats the same JSX class lists.",
      url: docsUrl(NAME),
    },
    schema: [{
      type: "object",
      properties: {
        minimumCopies: { type: "integer", minimum: 1, description: "Number of matching loading elements before reporting." },
        minimumClasses: { type: "integer", minimum: 1, description: "Number of unique static classes needed in a matching element." },
      },
      additionalProperties: false,
    }],
    messages: {
      repeatedLayout: "{{count}} elements in this loading component repeat class lists from {{files}}. Extract a shared layout that takes its content as children and render it in both places with Skeleton children while loading.",
    },
  },
  createOnce(context) {
    const elements: LoadingElement[] = [];
    let minimumCopies = MINIMUM_COPIES;
    let minimumClasses = MINIMUM_CLASSES;
    return {
      before() {
        const filename = context.filename.replaceAll("\\", "/");
        const file = { filename: context.filename, cwd: context.cwd };
        if (!LOADING_FILE.test(filename) || isTestFile(file) || isStoryFile(file) ||
          isGeneratedFile(file, context.sourceCode.text)) return false;
        const options = context.options[0] as RuleOptions | undefined;
        minimumCopies = options?.minimumCopies ?? MINIMUM_COPIES;
        minimumClasses = options?.minimumClasses ?? MINIMUM_CLASSES;
        elements.length = 0;
        return undefined;
      },
      JSXOpeningElement(node) {
        const list = routeClassList(node);
        if (list !== null && list.count >= minimumClasses) elements.push({ node, key: list.key });
      },
      "Program:exit"() {
        if (elements.length < minimumCopies) return;
        const sources = routeClassSources(resolve(context.cwd, context.filename), minimumClasses);
        const matched = elements.flatMap(({ node, key }) => {
          const path = sources.get(key);
          return path === undefined ? [] : [{ node, path }];
        });
        const [first] = matched;
        if (first === undefined || matched.length < minimumCopies) return;
        const files = [...new Set(matched.map(({ path }) => path))].sort().join(", ");
        context.report({ node: first.node, messageId: "repeatedLayout", data: { count: matched.length, files } });
      },
    };
  },
});
