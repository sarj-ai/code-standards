import rule from "../../src/rules/no-wide-interface.js";
import { ruleTester } from "./_tester.js";

const ERROR = { messageId: "narrow" } as const;
const copyMembers = "heading: string; created: (id: string) => string; updated: () => string; archived: () => string; restored: () => string; assigned: () => string; unassigned: () => string; opened: () => string; closed: () => string; accepted: () => string; rejected: () => string; queued: () => string; sent: () => string; failed: () => string;";

ruleTester().run("no-wide-interface", rule, {
  valid: [
    `interface Copy { ${copyMembers} }`,
    "interface Connector {read(): void; update(): void; create(): void; destroy(): void; watch(): void; detach(): void; enable(): void; disable(): void; connect(): void; disconnect(): void; resolve(): void; register(): void;}",
    "interface Connector {read(): void; update(): void; create(): void; destroy(): void; watch(): void; detach(): void; enable(): void; disable(): void; connect(): void; disconnect(): void; resolve(): void; register(): void; readMany(): void;}",
    "interface Connector {read(): void; update(): void; create(): void; destroy(): void; watch(): void; detach(): void; enable(): void; disable(): void; connect(): void; disconnect(): void; resolve(): void; register(): void; read(options: unknown): void; readonly paused: boolean;}",
    "abstract class Connector {abstract read(): void; abstract update(): void; abstract create(): void; abstract destroy(): void; abstract watch(): void; abstract detach(): void; abstract enable(): void; abstract disable(): void; abstract connect(): void; abstract disconnect(): void; abstract resolve(): void; abstract register(): void; helper() {}}",
    "interface Connector {read(): void; update(): void; create(): void; destroy(): void; watch(): void; detach(): void; enable(): void; disable(): void; connect(): void; disconnect(): void; resolve(): void; get(): void; getByIds(): void;}",
    { filename: "service.test.ts", code: "interface Connector {read(): void; update(): void; create(): void; destroy(): void; watch(): void; detach(): void; enable(): void; disable(): void; connect(): void; disconnect(): void; resolve(): void; register(): void; flush(): void;}" },
  ],
  invalid: [
    { code: `interface Copy { ${copyMembers} format(): string; }`, errors: [ERROR] },
    { code: `interface Copy { ${copyMembers} count: () => number; }`, errors: [ERROR] },
    { code: "interface Connector {read(): void; update(): void; create(): void; destroy(): void; watch(): void; detach(): void; enable(): void; disable(): void; connect(): void; disconnect(): void; resolve(): void; register(): void; flush(): void;}", errors: [ERROR] },
    { code: "abstract class Connector {abstract read(): void; abstract update(): void; abstract create(): void; abstract destroy(): void; abstract watch(): void; abstract detach(): void; abstract enable(): void; abstract disable(): void; abstract connect(): void; abstract disconnect(): void; abstract resolve(): void; abstract register(): void; abstract flush(): void;}", errors: [ERROR] },
    { code: "interface Connector {read(): void; update(): void; create(): void; destroy(): void; watch(): void; detach(): void; enable(): void; disable(): void; connect(): void; disconnect(): void; resolve(): void; register(): void; readonly next: () => void;}", errors: [ERROR] },
    { code: "interface Connector {read(): void; update(): void; create(): void; destroy(): void; watch(): void; detach(): void; enable(): void; disable(): void; connect(): void; disconnect(): void; resolve(): void; get(): void; getByIds(): void; getMany(): void;}", errors: [ERROR] },
  ],
});
