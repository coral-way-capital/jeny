import { tax } from "../domain/tax.js";

export const currency = "USD";

export function displayTax(amount: number) {
  return currency + " " + tax(amount);
}
