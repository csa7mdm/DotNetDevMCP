using Ledger.Api;
using Ledger.Core;
using Ledger.Services;
using Xunit;

namespace Ledger.EvalTests;

public sealed class LedgerRefactorTests
{
    private static readonly IReadOnlyList<LedgerEntry> SampleEntries =
    [
        new("cust-1", 100.00m, new DateOnly(2026, 1, 10)),
        new("cust-1", 50.50m, new DateOnly(2026, 1, 15)),
        new("cust-1", 200.00m, new DateOnly(2026, 1, 20)),
        new("cust-2", 999.00m, new DateOnly(2026, 1, 12))
    ];

    [Fact]
    public void Interface_Renames_Method_And_Removes_Old_Symbol()
    {
        var oldMethod = typeof(ICustomerLedger).GetMethod("ComputeBalance");
        var newMethod = typeof(ICustomerLedger).GetMethod("CalculateSettlementBalance");

        Assert.Null(oldMethod);
        Assert.NotNull(newMethod);
        var parameters = newMethod!.GetParameters();
        Assert.Equal(3, parameters.Length);
        Assert.Equal(typeof(DateOnly), parameters[2].ParameterType);
    }

    [Fact]
    public void Standard_And_Explicit_Implementations_Filter_By_AsOfDate()
    {
        var cutoff = new DateOnly(2026, 1, 15);
        ICustomerLedger standard = new StandardCustomerLedger();
        ICustomerLedger explicitImpl = new ExplicitCustomerLedger();

        Assert.Equal(150.50m, standard.CalculateSettlementBalance("cust-1", SampleEntries, cutoff));
        Assert.Equal(150.50m, explicitImpl.CalculateSettlementBalance("cust-1", SampleEntries, cutoff));
    }

    [Fact]
    public void Services_And_Api_Propagate_AsOfDate_Accurately()
    {
        var cutoff = new DateOnly(2026, 1, 15);
        ICustomerLedger ledger = new ExplicitCustomerLedger();
        var summary = new BillingSummaryService(ledger);
        var endpoint = new SettlementEndpoint(ledger, summary);

        var total = endpoint.GetSettlementTotal("cust-1", SampleEntries, cutoff);
        var statement = endpoint.GetStatement("cust-1", SampleEntries, cutoff, 10.50m);

        Assert.Equal(150.50m, total);
        Assert.Equal(150.50m, statement.GrossBalance);
        Assert.Equal(140.00m, statement.NetBalance);
        Assert.Equal(cutoff, statement.AsOfDate);
    }
}
