type Money = number;
export class Account {
  balance: Money;
  constructor(b: Money) { this.balance = b; }
  charge(n: number): Money {
    if (n > 100) {
      this.balance -= n * 2;
    }
    this.balance -= n;
    return this.balance;
  }
}
function lateFee(days: number, balance: Money): Money {
  if (days > 5) {
    return balance * 0.1 + days;
  }
  return 0;
}
export async function later(x: number) {
  await new Promise((r) => setTimeout(r, 1000));
  return [x, Date.now(), Math.random()];
}
import { writeFileSync } from "node:fs";
export function saves(x: string) { writeFileSync("lg-blocked-write.txt", x); return 1; }
