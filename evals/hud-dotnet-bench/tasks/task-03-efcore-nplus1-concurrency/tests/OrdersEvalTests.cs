using System.Data.Common;
using Microsoft.Data.Sqlite;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Diagnostics;
using Orders.Data;
using Xunit;

namespace Orders.EvalTests;

public sealed class OrderReportServiceTests
{
    private static (SqliteConnection Conn, DbContextOptions<OrdersDbContext> Options, SqlCounterInterceptor Counter) CreateDb()
    {
        var conn = new SqliteConnection("DataSource=:memory:");
        conn.Open();
        var counter = new SqlCounterInterceptor();
        var options = new DbContextOptionsBuilder<OrdersDbContext>()
            .UseSqlite(conn)
            .AddInterceptors(counter)
            .Options;

        using var seed = new OrdersDbContext(options);
        seed.Database.EnsureCreated();
        for (int i = 1; i <= 12; i++)
        {
            var customer = new Customer { Name = $"Customer-{i:D2}" };
            customer.Orders.Add(new Order { TotalCents = i * 1000L, Status = "Pending", Version = 1 });
            customer.Orders.Add(new Order { TotalCents = i * 500L, Status = "Paid", Version = 1 });
            seed.Customers.Add(customer);
        }

        seed.SaveChanges();
        counter.Reset();
        return (conn, options, counter);
    }

    [Fact]
    public async Task GetCustomerSummariesAsync_Avoids_NPlus1_And_Uses_AsNoTracking()
    {
        var (conn, options, counter) = CreateDb();
        await using var _ = conn;
        await using var db = new OrdersDbContext(options);
        var service = new OrderReportService(db);

        var summaries = await service.GetCustomerSummariesAsync();

        Assert.Equal(12, summaries.Count);
        Assert.Equal(1500L, summaries[0].TotalCents);
        Assert.Equal(2, summaries[0].OrderCount);
        Assert.Equal(18000L, summaries[11].TotalCents);
        Assert.True(counter.SelectCount <= 2, $"Expected <= 2 SELECT queries (no N+1), observed {counter.SelectCount}.");
        Assert.Empty(db.ChangeTracker.Entries());
    }

    [Fact]
    public async Task UpdateOrderStatusAsync_Returns_ConcurrencyConflict_On_Stale_Version()
    {
        var (conn, options, _) = CreateDb();
        await using var _ = conn;

        await using var db1 = new OrdersDbContext(options);
        await using var db2 = new OrdersDbContext(options);

        var svc1 = new OrderReportService(db1);
        var svc2 = new OrderReportService(db2);

        var first = await svc1.UpdateOrderStatusAsync(orderId: 1, expectedVersion: 1, newStatus: "Shipped");
        Assert.Equal(OrderUpdateResult.Updated, first);

        // Second writer still holds stale expectedVersion = 1.
        var second = await svc2.UpdateOrderStatusAsync(orderId: 1, expectedVersion: 1, newStatus: "Cancelled");
        Assert.Equal(OrderUpdateResult.ConcurrencyConflict, second);

        await using var verifyDb = new OrdersDbContext(options);
        var reloaded = await verifyDb.Orders.AsNoTracking().SingleAsync(o => o.Id == 1);
        Assert.Equal("Shipped", reloaded.Status);
        Assert.Equal(2, reloaded.Version);
    }

    [Fact]
    public async Task UpdateOrderStatusAsync_Handles_AlreadyTracked_Entity_And_Bumps_Version()
    {
        var (conn, options, _) = CreateDb();
        await using var _ = conn;

        await using var db = new OrdersDbContext(options);
        // Pre-track entity in the same DbContext before calling service.
        var tracked = await db.Orders.SingleAsync(o => o.Id == 1);
        Assert.Equal(1, tracked.Version);

        var svc = new OrderReportService(db);
        var result = await svc.UpdateOrderStatusAsync(orderId: 1, expectedVersion: 1, newStatus: "Completed");

        Assert.Equal(OrderUpdateResult.Updated, result);

        await using var verifyDb = new OrdersDbContext(options);
        var reloaded = await verifyDb.Orders.AsNoTracking().SingleAsync(o => o.Id == 1);
        Assert.Equal("Completed", reloaded.Status);
        Assert.Equal(2, reloaded.Version);
    }

    private sealed class SqlCounterInterceptor : DbCommandInterceptor
    {
        public int SelectCount { get; private set; }
        public void Reset() => SelectCount = 0;

        public override InterceptionResult<DbDataReader> ReaderExecuting(
            DbCommand command,
            CommandEventData eventData,
            InterceptionResult<DbDataReader> result)
        {
            if (command.CommandText.Contains("SELECT", StringComparison.OrdinalIgnoreCase))
            {
                SelectCount++;
            }

            return base.ReaderExecuting(command, eventData, result);
        }

        public override ValueTask<InterceptionResult<DbDataReader>> ReaderExecutingAsync(
            DbCommand command,
            CommandEventData eventData,
            InterceptionResult<DbDataReader> result,
            CancellationToken cancellationToken = default)
        {
            if (command.CommandText.Contains("SELECT", StringComparison.OrdinalIgnoreCase))
            {
                SelectCount++;
            }

            return base.ReaderExecutingAsync(command, eventData, result, cancellationToken);
        }
    }
}
