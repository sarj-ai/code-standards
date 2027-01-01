import type { z } from "zod";

import { VIEWS as INTERNAL_LIST, ViewSchema as S } from "./derived";

export type AliasedListed = (typeof INTERNAL_LIST)[number];
export type AliasedInferred = z.infer<typeof S>;
