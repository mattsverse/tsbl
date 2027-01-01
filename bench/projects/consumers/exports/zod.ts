import { z } from "zod";
import * as mini from "zod/mini";

export const Text = z.string();
export const Count = z.number();
export const Row = z.object({ id: z.number(), name: z.string() });
export const Rows = z.array(Row);
export const Union = z.union([z.number(), z.string()]);
export const Maybe = z.string().optional();
export const Length = z.string().transform((s) => s.length);
export const Email = z.email();

export const OnlyId = Row.pick({ id: true });
export const NoFields = Row.pick({});
export const WithoutName = Row.omit({ name: true });
export const OptionalName = Row.partial({ name: true });
export const RequireId = Row.partial().required({ id: true });
export const IdType = Row.pick({ id: true }).shape.id;
export const Extended = OnlyId.extend({ admin: z.boolean() });

const Data = mini.object({ data: mini.json() });
type Data = mini.infer<typeof Data>;
export const Container = mini.object({
  contained: mini.pipe(
    mini.nullable(Data),
    mini.transform<Data | null>((value) => value ?? { data: "" }),
  ),
});
