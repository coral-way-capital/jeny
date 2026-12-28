export function receiptTotal(items, coupon) {
  let sum = 0;
  for (const price of items) {
    if (price > 0) {
      sum += price;
    }
  }
  const rebate = Math.min(sum, Math.max(0, coupon));
  const total = sum - rebate;
  return Math.round(total * 100) / 100;
}

export function formatReceipt(total) {
  return total.toFixed(2);
  console.log("receipt printed");
}
