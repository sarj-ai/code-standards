import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-nested-next-dynamic.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const flagged = [{ messageId: "noNestedNextDynamic" }];

ruleTester().run("no-nested-next-dynamic", rule, {
  valid: [
    {
      name: "module top-level next/dynamic with loading component",
      filename: "src/app/page.tsx",
      code: `
        import dynamic from "next/dynamic";
        const Modal = dynamic(() => import("./modal"), {
          loading: () => null,
          ssr: false,
        });
        export function Page({ open }: { open: boolean }) {
          return open ? <Modal /> : null;
        }
      `,
    },
    {
      name: "module top-level aliased default import",
      code: `
        import { default as loadDynamic } from "next/dynamic";
        export const Chart = loadDynamic(() => import("./chart"), { ssr: false });
      `,
    },
    {
      name: "shadowed local dynamic helper inside component",
      code: `
        import dynamic from "next/dynamic";
        export const Top = dynamic(() => import("./top"));
        export function Page() {
          const dynamic = (x: number) => x;
          return dynamic(1);
        }
      `,
    },
    {
      name: "unrelated dynamic function not imported from next/dynamic",
      code: `
        import { dynamic } from "./helpers";
        export function Page() {
          return dynamic();
        }
      `,
    },
    {
      name: "module top-level React.lazy component",
      filename: "src/app/page.tsx",
      code: `
        import { lazy } from "react";
        const Modal = lazy(() => import("./modal"));
        export function Page({ open }: { open: boolean }) {
          return open ? <Modal /> : null;
        }
      `,
    },
    {
      name: "test file calling next/dynamic inside a test helper",
      filename: "src/app/reports/export-button.test.tsx",
      code: `
        import dynamic from "next/dynamic";
        export function makeWidget() {
          return dynamic(() => import("./widget"));
        }
      `,
    },
    {
      name: "static class field calling next/dynamic once at class definition",
      filename: "src/app/page.tsx",
      code: `
        import dynamic from "next/dynamic";
        export class Page {
          static Modal = dynamic(() => import("./modal"));
        }
      `,
    },
  ],
  invalid: [
    {
      name: "next/dynamic called inside function component",
      filename: "src/app/page.tsx",
      code: `
        import dynamic from "next/dynamic";
        export function Page() {
          const Modal = dynamic(() => import("./modal"), { ssr: false });
          return <Modal />;
        }
      `,
      errors: flagged,
    },
    {
      name: "next/dynamic called inside arrow component",
      filename: "src/app/page.tsx",
      code: `
        import dynamic from "next/dynamic";
        export const Page = () => {
          const Modal = dynamic(() => import("./modal"));
          return <Modal />;
        };
      `,
      errors: flagged,
    },
    {
      name: "aliased default import called inside hook",
      code: `
        import { default as loadLazy } from "next/dynamic";
        export function useModal() {
          return loadLazy(() => import("./modal"));
        }
      `,
      errors: flagged,
    },
    {
      name: "namespace import default called inside component",
      filename: "src/app/page.tsx",
      code: `
        import * as nextDynamic from "next/dynamic";
        export function Page() {
          const Modal = nextDynamic.default(() => import("./modal"));
          return <Modal />;
        }
      `,
      errors: flagged,
    },
    {
      name: "React lazy imported directly called inside component",
      filename: "src/app/page.tsx",
      code: `
        import { lazy } from "react";
        export function Page() {
          const Modal = lazy(() => import("./modal"));
          return <Modal />;
        }
      `,
      errors: flagged,
    },
    {
      name: "React.lazy called inside component",
      filename: "src/app/page.tsx",
      code: `
        import React from "react";
        export function Page() {
          const Modal = React.lazy(() => import("./modal"));
          return <Modal />;
        }
      `,
      errors: flagged,
    },
    {
      name: "React['lazy'] computed property called inside component",
      filename: "src/app/page.tsx",
      code: `
        import React from "react";
        export function Page() {
          const Modal = React["lazy"](() => import("./modal"));
          return <Modal />;
        }
      `,
      errors: flagged,
    },
    {
      name: "non-static class instance field calling next/dynamic",
      filename: "src/app/page.tsx",
      code: `
        import dynamic from "next/dynamic";
        export class Page {
          Modal = dynamic(() => import("./modal"));
        }
      `,
      errors: flagged,
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-nested-next-dynamic"])).resolves.toBeGreaterThan(0);
});
