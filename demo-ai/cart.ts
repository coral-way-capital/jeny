import { formatReceipt, receiptTotal as oldTotal } from "./receipt.js";

export function cartTotal(prices: number[], discount: number) {
  return oldTotal(prices, 0);
}

export const preview = (prices: number[]) => formatReceipt(cartTotal(prices, 0));
