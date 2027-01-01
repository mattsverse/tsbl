import { z } from "zod";

export const Text = z.string();
export const Count = z.number();
export const Row = z.object({ id: z.number(), name: z.string() });
export const Rows = z.array(Row);
export const Union = z.union([z.number(), z.string()]);
export const Maybe = z.string().optional();
export const Length = z.string().transform((s) => s.length);
export const Email = z.email();
