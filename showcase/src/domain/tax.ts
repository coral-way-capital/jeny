import { currency } from "../ui/currency.js";

export function tax(amount: number) {
  return Math.round(amount * 0.16);
}

export function taxLabel() {
  return "Tax in " + currency;
}
