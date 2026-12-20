import rule from "../../src/rules/no-per-call-client.js";
import { ruleTester } from "./_tester.js";

const ERROR = { messageId: "client" } as const;

ruleTester().run("no-per-call-client", rule, {
  valid: [
    "import { ApiClient } from './api.js'; class Service { #client: ApiClient; constructor(client: ApiClient) { this.#client = client; } read() { return this.#client.read(); } }",
    "import { ApiClient } from 'vendor'; class Service { read() { return new ApiClient().read(); } }",
    "import { ApiClient } from './api.js'; class Service { static open() { return new ApiClient().read(); } }",
    "import { ApiClient } from './api.js'; class Service { open() { const client = new ApiClient(); output(client); return client.read(); } }",
    "import { ApiClient } from './api.js'; class Service { open() { return new ApiClient(); } }",
    "import { ApiClient } from './api.js'; class Service { open() { const client = new ApiClient(); return () => client.read(); } }",
    { filename: "service.test.ts", code: "import { ApiClient } from './api.js'; class Service { read() { return new ApiClient(settings).read(); } }" },
  ],
  invalid: [
    { code: "import { ApiClient } from './api.js'; class Service { read() { return new ApiClient(settings).read(); } }", errors: [ERROR] },
    { code: "import { AttendeeApi as Api } from '@sarj-ai/shared/events'; class Service { async read() { const client = new Api(settings); await client.connect(); return client.read(); } }", errors: [ERROR] },
    { code: "import * as sdk from '@sarj-ai/shared/events'; class Service { read() { return new sdk.AttendeeApi(settings).read(); } }", errors: [ERROR] },
    { code: "import * as sdk from './api.js'; class Service { read() { return new sdk['ApiClient'](settings)['read'](); } }", errors: [ERROR] },
  ],
});
