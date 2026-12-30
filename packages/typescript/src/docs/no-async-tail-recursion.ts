/** @fileoverview no-async-tail-recursion — the documentation and executable examples of `@sarj/no-async-tail-recursion`. */
import type { RuleDocumentation } from "../documentation.js";

export const NO_ASYNC_TAIL_RECURSION_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Repeat async work with a loop instead of a function that calls itself.",
  rationale:
    "A function that calls itself for the next page, poll, retry or item is a loop in disguise. The reader has to find the call to see that it repeats, the cursor or counter often becomes a parameter that callers can set, and every turn keeps the promises of the turns before it alive.",
  remediation:
    "Write a `for` or `while` loop with `await`. Keep the cursor, the counter and the collected items in local variables, and leave with `return`. When the items of a list don't need each other, run them together with a limit instead. If their order matters, use the loop and say why in a disable comment for `no-independent-await-in-loop`.",
  category: "maintainability",
  limitations: [
    "Reports a function once, and only when every use of its name inside it is a call that ends the run. Adding the result to the end of the returned array or object, as in `return [...page.items, ...(await list(next))]`, or to a list through `concat` or `push`, still counts as the end.",
    "Functions that walk a tree are not reported: they call themselves in a loop, in a callback, or more than once in one run.",
    "A call that a `finally` follows, that runs while a `using` declaration holds something, or that is awaited inside a `try` with a `catch`, is not reported, because a loop would change what is caught or free the resource earlier.",
    "A function that calls itself before it has awaited anything is not reported: it only starts over with other input.",
    "A call that passes `true`, `false` or a negated value, or that passes a constant or nothing for one parameter while the others stay the same, is read as one extra run: `request(path, true)` after signing in again, or `download(node, \"reload\")`.",
    "One more run with the same or with changed input is still reported when nothing in the call shows that it is the last: `await create(key); return getOrCreate(key);`. Keep it with a disable comment that says why it ends.",
    "A method that a subclass overrides runs the override on every turn; a loop would not.",
    "Covers async function declarations, functions held by a `const`, and class methods called through `this`. A function wrapped in another call or a decorator is not read, because its name then means the wrapper.",
    "Not found: a turn started from a timer or a `then` callback, two functions that call each other, and a result that is changed before it is returned.",
  ],
  examples: [
    {
      id: "calls-itself-for-the-next-page",
      title: "Each page is read by another call",
      outcome: "match",
      files: [{
        path: "list-all.ts",
        source: `interface Page {
  items: readonly string[];
  next: string | null;
}

export async function listAll(
  load: (cursor: string | null) => Promise<Page>,
  cursor: string | null = null,
): Promise<string[]> {
  const page = await load(cursor);
  if (page.next === null) return [...page.items];
  return [...page.items, ...(await listAll(load, page.next))];
}
`,
      }],
      focusPath: "list-all.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "loops-over-the-pages",
      title: "A loop keeps the cursor to itself",
      outcome: "no-match",
      files: [{
        path: "list-all.ts",
        source: `interface Page {
  items: readonly string[];
  next: string | null;
}

export async function listAll(load: (cursor: string | null) => Promise<Page>): Promise<string[]> {
  const items: string[] = [];
  let cursor: string | null = null;
  do {
    const page: Page = await load(cursor);
    items.push(...page.items);
    cursor = page.next;
  } while (cursor !== null);
  return items;
}
`,
      }],
      focusPath: "list-all.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "walks-a-tree",
      title: "Each folder starts one call for each folder inside it",
      outcome: "no-match",
      files: [{
        path: "count-files.ts",
        source: `interface Folder {
  files: number;
  folders: readonly string[];
}

export async function countFiles(read: (path: string) => Promise<Folder>, path: string): Promise<number> {
  const folder = await read(path);
  const counts = await Promise.all(folder.folders.map(async (inner) => countFiles(read, inner)));
  return counts.reduce((total, count) => total + count, folder.files);
}
`,
      }],
      focusPath: "count-files.ts",
      expectedCount: 0,
      public: false,
    },
  ],
} as const satisfies RuleDocumentation;
