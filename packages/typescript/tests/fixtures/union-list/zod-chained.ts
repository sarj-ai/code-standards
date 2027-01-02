import { z } from "zod";

export const DescribedSchema = z.enum(["overview", "agent", "claims"]).describe("Active view");
export type Described = z.infer<typeof DescribedSchema>;

export const MetaSchema = z.enum(["overview", "agent", "claims"]).meta({ id: "view" });
export type Meta = z.infer<typeof MetaSchema>;

export const ChainedSchema = z.enum(["overview", "agent", "claims"]).describe("Active view").meta({ id: "view" });
export type Chained = z.infer<typeof ChainedSchema>;

export const ExtractedSchema = z.enum(["overview", "agent", "claims"]).extract(["overview", "agent", "claims"]);
export type Extracted = z.infer<typeof ExtractedSchema>;

export const ReadonlySchema = z.enum(["overview", "agent", "claims"]).readonly();
export type ReadonlyEnum = z.infer<typeof ReadonlySchema>;
