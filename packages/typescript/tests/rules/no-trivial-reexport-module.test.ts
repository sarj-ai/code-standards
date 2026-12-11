// vitest: shared-module-graph
import { NO_TRIVIAL_REEXPORT_MODULE_DOCUMENTATION as DOCS } from "../../src/docs/no-trivial-reexport-module.js";
import rule from "../../src/rules/no-trivial-reexport-module.js";
import { ruleTester } from "./_tester.js";

const [definesOrCombines, singleSiblingReexport] = DOCS.examples;

ruleTester().run("no-trivial-reexport-module", rule, {
  valid: [
    { filename: "src/components/button.ts", code: definesOrCombines.files[0].source },
    { filename: "src/index.ts", code: "export { Button } from './button';" },
    { filename: "packages/ui/src/index.ts", code: "export * from './button';" },
    { filename: "src/components/barrel.ts", code: "export { Button } from './button';\nexport { Card } from './card';" },
    { filename: "src/components/adapter.ts", code: "export { Button } from '@sarj/ui';" },
    { filename: "src/components/up.ts", code: "export { Button } from '../shared/button';" },
    { filename: "src/components/with-local.ts", code: "export { Button } from './button';\nexport const VERSION = 1;" },
    { filename: "src/components/button-alias.test.ts", code: singleSiblingReexport.files[0].source },
  ],
  invalid: [
    {
      filename: "src/components/button-alias.ts",
      code: singleSiblingReexport.files[0].source,
      errors: [{ messageId: "trivialReexport" }],
    },
    {
      filename: "apps/web/src/lib/scenario/index.ts",
      code: "export * from './scenario';",
      errors: [{ messageId: "trivialReexport" }],
    },
    {
      filename: "src/components/form.ts",
      code: "export { Form } from './form-impl';\nexport type { FormProps } from './form-impl';",
      errors: [{ messageId: "trivialReexport" }],
    },
  ],
});
