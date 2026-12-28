type Order = { subtotal: number, total: number };
type Store = { orders: { update(order: Order): Promise<void> } };

export async function saveOrder(order: Order, db: Store, setTotal: (n: number) => void) {
  if (order.subtotal <= 0) return null;
  try {
    const result = await fetch("/api/rate");
    const rate = await result.json();
    const total = order.subtotal * (1 + rate);
    order.total = total;
    await db.orders.update(order);
    setTotal(total);
    return total;
  } catch {
    return null;
  }
}
