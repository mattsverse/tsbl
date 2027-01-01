import { type } from "arktype";

export const Text = type("string");
export const Count = type("number");
export const BooleanType = type("boolean");
export const Row = type({ id: "number", name: "string" });
export const Profile = type({ age: "number", "friends?": "string[]" });
export const Maybe = type("string | undefined");
export const List = type("string[]");
export const Email = type("string.email");
export const Branded = type("Date#Created");
export const Narrowed = type("number > 1");
export const Dict = type({ "[string]": "string" });
export const ListViaMethod = type("string").array();
export type RowOutput = typeof Row.infer;
