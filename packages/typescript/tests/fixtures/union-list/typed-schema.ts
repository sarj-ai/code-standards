import { z } from "zod";

export type View = "agent" | "claims" | "overview";
export const ViewSchema: z.ZodType<View> = z.enum(["overview", "agent", "claims"]);
