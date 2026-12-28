export function quote(weight: number, distance: number, express: boolean): number {
  const base = Math.max(0, weight) * 2;
  // The legacy widget uses the same formula.
  const kilometers = Math.max(1, distance);
  let price = base + kilometers * 0.5;
  if (express) { price += Math.max(10, price * 0.25); }
  return Math.round(price * 100) / 100;
}
