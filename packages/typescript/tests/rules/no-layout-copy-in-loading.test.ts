import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";

import rule from "../../src/rules/no-layout-copy-in-loading.js";
import { ruleTester, withDefaults } from "./_tester.js";

const root = mkdtempSync(join(tmpdir(), "loading-copy-"));
const LAYOUT = '<div className="mx-auto grid w-full"><header className="flex h-10 items-center" /><section className="min-w-0 flex-1 px-4" /></div>';
const MINIMAL = '<div className="flex flex-col"><header className="border-b px-4" /><section className="grid grid-cols-2" /></div>';
const DOCUMENT = `export default function Component() { return ${LAYOUT}; }`;
const COPY = `export default function Loading() { return ${LAYOUT}; }`;

function fixture(path: string, source: string): void {
  const filename = join(root, path);
  mkdirSync(dirname(filename), { recursive: true });
  writeFileSync(filename, source);
}

fixture("package.json", "{}");
fixture("tsconfig.json", '{"compilerOptions":{"paths":{"@/*":["src/*"]}}}');
fixture("src/app/direct/page.tsx", DOCUMENT);
fixture("src/app/imported/page.tsx", 'import Layout from "@/app/imported/route-layout"; export default Layout;');
fixture("src/app/imported/route-layout.tsx", DOCUMENT);
fixture("src/app/two-hops/page.tsx", 'import Wrapper from "./wrapper"; export default Wrapper;');
fixture("src/app/two-hops/wrapper.tsx", 'import Layout from "./route-layout"; export default Layout;');
fixture("src/app/two-hops/route-layout.tsx", DOCUMENT);
fixture("src/app/minimal/page.tsx", `export default function Page() { return ${MINIMAL}; }`);
fixture("src/app/malformed/page.tsx", DOCUMENT + "export const unfinished = <section");
fixture("src/app/ui-only/page.tsx", 'import Layout from "@/components/ui/layout"; export default Layout;');
fixture("src/components/ui/layout.tsx", DOCUMENT);

const direct = join(root, "src/app/direct/loading.tsx");
const RULE_TESTER = ruleTester({ cwd: root, lang: "tsx" });

RULE_TESTER.run("no-layout-copy-in-loading", rule, withDefaults({ filename: direct }, {
  valid: [
    { name: "fewer than three copies", code: COPY.replace("flex h-10 items-center", "h-10") },
    { name: "custom threshold", code: COPY, options: [{ minimumCopies: 4 }] },
    { name: "no copies across the second import hop", code: COPY, filename: join(root, "src/app/two-hops/loading.tsx") },
    { name: "invalid page module", code: COPY, filename: join(root, "src/app/malformed/loading.tsx") },
    { name: "ordinary component file", code: COPY, filename: join(root, "src/app/direct/component.tsx") },
    { name: "shared UI module is skipped", code: COPY, filename: join(root, "src/app/ui-only/loading.tsx") },
    { name: "only two classes per element", code: `export default function Loading() { return ${MINIMAL}; }`, filename: join(root, "src/app/minimal/loading.tsx") },
    { name: "dynamic full class list", code: COPY.replace('"mx-auto grid w-full"', '{cn("mx-auto grid w-full", styles)}') },
    { name: "layout rendered through a shared component", code: 'export default function Loading() { return <RouteLayout><Skeleton /></RouteLayout>; }' },
  ],
  invalid: [
    { name: "same-segment page", code: COPY, errors: [{ messageId: "repeatedLayout", data: { count: 3, files: "page.tsx" } }] },
    { name: "tsconfig alias and one direct import", code: COPY, filename: join(root, "src/app/imported/loading.tsx"), errors: [{ messageId: "repeatedLayout", data: { count: 3, files: "route-layout.tsx" } }] },
    { name: "class order does not matter", code: COPY.replace("mx-auto grid w-full", "w-full grid mx-auto"), errors: [{ messageId: "repeatedLayout" }] },
    { name: "custom minimum classes", code: `export default function Loading() { return ${MINIMAL}; }`, filename: join(root, "src/app/minimal/loading.tsx"), options: [{ minimumClasses: 2 }], errors: [{ messageId: "repeatedLayout" }] },
  ],
}));
