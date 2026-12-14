import { Account } from "@tree/src/fee";
export const TARGET = "src/fee.ts::Account.charge";
export function generate(rng: any) { return { self: new Account(rng.int(0, 500)), args: [rng.int(0, 200)] }; }
