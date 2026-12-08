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
        return await db.Customers
            .AsNoTracking()
            .OrderBy(c => c.Id)
            .Select(c => new CustomerOrderSummary(
                c.Id,
                c.Name,
                c.Orders.Count,
                c.Orders.Sum(o => (long?)o.TotalCents) ?? 0L))
            .ToListAsync(ct);
    }

    public async Task<OrderUpdateResult> UpdateOrderStatusAsync(
        int orderId,
        int expectedVersion,
        string newStatus,
        CancellationToken ct = default)
    {
        var existing = await db.Orders.FirstOrDefaultAsync(o => o.Id == orderId, ct);
        if (existing is null)
        {
            return OrderUpdateResult.NotFound;
        }

        if (existing.Version != expectedVersion)
        {
            return OrderUpdateResult.ConcurrencyConflict;
        }

        db.Entry(existing).Property(o => o.Version).OriginalValue = expectedVersion;
        existing.Status = newStatus;
        existing.Version = expectedVersion + 1;

        try
        {
            await db.SaveChangesAsync(ct);
            return OrderUpdateResult.Updated;
        }
        catch (DbUpdateConcurrencyException)
        {
            db.Entry(existing).State = EntityState.Detached;
            return OrderUpdateResult.ConcurrencyConflict;
        }
    }
}
