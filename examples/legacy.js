export function shippingQuote(weight, distance, express) {
  const base = Math.max(0, weight) * 2;
  const kilometers = Math.max(1, distance);
  let price = base + kilometers * 0.5;
  if (express) {
    price += Math.max(10, price * 0.25);
  }
  return Math.round(price * 100) / 100;
}
