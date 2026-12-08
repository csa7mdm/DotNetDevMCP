using Microsoft.EntityFrameworkCore;

namespace Orders.Data;

public sealed record CustomerOrderSummary(int CustomerId, string Name, int OrderCount, long TotalCents);

public enum OrderUpdateResult
{
    Updated,
    ConcurrencyConflict,
    NotFound
}

public sealed class OrderReportService(OrdersDbContext db)
{
    public async Task<IReadOnlyList<CustomerOrderSummary>> GetCustomerSummariesAsync(CancellationToken ct = default)
    {
        // Bug 1: Tracks all customers and executes N+1 SQL queries inside a loop.
        var customers = await db.Customers.OrderBy(c => c.Id).ToListAsync(ct);
        var summaries = new List<CustomerOrderSummary>(customers.Count);

        foreach (var customer in customers)
        {
            var orders = await db.Orders
                .Where(o => o.CustomerId == customer.Id)
                .ToListAsync(ct);

            summaries.Add(new CustomerOrderSummary(
                customer.Id,
                customer.Name,
                orders.Count,
                orders.Sum(o => o.TotalCents)));
        }

        return summaries;
    }

    public async Task<OrderUpdateResult> UpdateOrderStatusAsync(
        int orderId,
        int expectedVersion,
        string newStatus,
        CancellationToken ct = default)
    {
        // Bug 2: Attaches a detached instance (throws if already tracked),
        // ignores expectedVersion concurrency token, and does not increment Version.
        var existing = await db.Orders.AsNoTracking().FirstOrDefaultAsync(o => o.Id == orderId, ct);
        if (existing is null)
        {
            return OrderUpdateResult.NotFound;
        }

        var detached = new Order
        {
            Id = existing.Id,
            CustomerId = existing.CustomerId,
            TotalCents = existing.TotalCents,
            Status = newStatus,
            Version = existing.Version
        };

        db.Orders.Update(detached);
        await db.SaveChangesAsync(ct);
        return OrderUpdateResult.Updated;
    }
}
