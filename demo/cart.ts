import { formatReceipt, receiptTotal as oldTotal } from "./receipt.js";

export function cartTotal(prices: number[], discount: number) {
  let subtotal = 0;
  for (const amount of prices) {
    if (amount > 0) {
      subtotal += amount;
    }
  }
  const savings = Math.min(subtotal, Math.max(0, discount));
  const due = subtotal - savings;
  return Math.round(due * 100) / 100;
}

export const preview = (prices: number[]) => formatReceipt(cartTotal(prices, 0));
