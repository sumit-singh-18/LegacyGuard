export const TARGET = "src/quotes.ts::priceOf";

class FakeHttp {
  calls: string[] = [];
  constructor(private status: number, private cents: number) {}
  async get(url: string) {
    this.calls.push(url);
    return { status: this.status, body: { cents: this.cents } };
  }
}

export function generate(rng: any) {
  return { args: [new FakeHttp(rng.choice([200, 404, 500]), rng.int(0, 100000)), rng.string("ab /1", 1, 6)] };
}
