using Ledger.Core;
using Ledger.Services;

namespace Ledger.Api;

public sealed class SettlementEndpoint(ICustomerLedger ledger, BillingSummaryService summaryService)
{
    public decimal GetSettlementTotal(string customerId, IReadOnlyList<LedgerEntry> entries, DateOnly asOfDate)
    {
        return ledger.CalculateSettlementBalance(customerId, entries, asOfDate);
    }

    public BillingStatement GetStatement(string customerId, IReadOnlyList<LedgerEntry> entries, DateOnly asOfDate, decimal fee)
    {
        return summaryService.BuildStatement(customerId, entries, asOfDate, fee);
    }
}
