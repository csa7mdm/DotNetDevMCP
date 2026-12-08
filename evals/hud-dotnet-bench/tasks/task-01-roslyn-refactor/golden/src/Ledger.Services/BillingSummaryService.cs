using Ledger.Core;

namespace Ledger.Services;

public sealed record BillingStatement(string CustomerId, DateOnly AsOfDate, decimal GrossBalance, decimal NetBalance);

public sealed class BillingSummaryService(ICustomerLedger ledger)
{
    public BillingStatement BuildStatement(
        string customerId,
        IReadOnlyList<LedgerEntry> entries,
        DateOnly asOfDate,
        decimal platformFee = 0m)
    {
        var gross = ledger.CalculateSettlementBalance(customerId, entries, asOfDate);
        var net = ledger.ComputeNetBalance(customerId, entries, asOfDate, platformFee);
        return new BillingStatement(customerId, asOfDate, gross, net);
    }
}
