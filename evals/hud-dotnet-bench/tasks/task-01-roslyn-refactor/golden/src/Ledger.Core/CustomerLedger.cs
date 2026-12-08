namespace Ledger.Core;

public sealed record LedgerEntry(string CustomerId, decimal Amount, DateOnly EntryDate);

public interface ICustomerLedger
{
    decimal CalculateSettlementBalance(string customerId, IReadOnlyList<LedgerEntry> entries, DateOnly asOfDate);
}

public sealed class StandardCustomerLedger : ICustomerLedger
{
    public decimal CalculateSettlementBalance(string customerId, IReadOnlyList<LedgerEntry> entries, DateOnly asOfDate)
    {
        return entries
            .Where(e => string.Equals(e.CustomerId, customerId, StringComparison.Ordinal) && e.EntryDate <= asOfDate)
            .Sum(e => e.Amount);
    }
}

public sealed class ExplicitCustomerLedger : ICustomerLedger
{
    decimal ICustomerLedger.CalculateSettlementBalance(string customerId, IReadOnlyList<LedgerEntry> entries, DateOnly asOfDate)
    {
        return entries
            .Where(e => string.Equals(e.CustomerId, customerId, StringComparison.Ordinal) && e.EntryDate <= asOfDate)
            .Sum(e => e.Amount);
    }
}

public static class LedgerExtensions
{
    public static decimal ComputeNetBalance(
        this ICustomerLedger ledger,
        string customerId,
        IReadOnlyList<LedgerEntry> entries,
        DateOnly asOfDate,
        decimal fee)
    {
        return ledger.CalculateSettlementBalance(customerId, entries, asOfDate) - fee;
    }
}
