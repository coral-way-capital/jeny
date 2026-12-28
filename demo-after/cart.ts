import { formatReceipt, receiptTotal as oldTotal } from "./receipt.js";

export function cartTotal(prices: number[], discount: number) {
  return oldTotal(prices, discount);
}

export const preview = (prices: number[]) => formatReceipt(cartTotal(prices, 0));
