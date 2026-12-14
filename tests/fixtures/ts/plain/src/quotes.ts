export interface Http {
  get(url: string): Promise<{ status: number; body: any }>;
}

export async function priceOf(http: Http, sku: string): Promise<number | null> {
  const res = await http.get(`/prices/${encodeURIComponent(sku)}`);
  if (res.status !== 200) {
    return null;
  }
  return Math.round(res.body.cents) / 100;
}
