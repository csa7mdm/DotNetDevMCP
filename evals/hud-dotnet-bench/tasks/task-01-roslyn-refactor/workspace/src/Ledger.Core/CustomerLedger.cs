namespace Ledger.Core;

public sealed record LedgerEntry(string CustomerId, decimal Amount, DateOnly EntryDate);

public interface ICustomerLedger
{
    decimal ComputeBalance(string customerId, IReadOnlyList<LedgerEntry> entries);
}

public sealed class StandardCustomerLedger : ICustomerLedger
{
    public decimal ComputeBalance(string customerId, IReadOnlyList<LedgerEntry> entries)
    {
        return entries
            .Where(e => string.Equals(e.CustomerId, customerId, StringComparison.Ordinal))
            .Sum(e => e.Amount);
    }
}

public sealed class ExplicitCustomerLedger : ICustomerLedger
{
    decimal ICustomerLedger.ComputeBalance(string customerId, IReadOnlyList<LedgerEntry> entries)
    {
        return entries
            .Where(e => string.Equals(e.CustomerId, customerId, StringComparison.Ordinal))
            .Sum(e => e.Amount);
    }
}

public static class LedgerExtensions
{
    public static decimal ComputeNetBalance(
        this ICustomerLedger ledger,
        string customerId,
        IReadOnlyList<LedgerEntry> entries,
        decimal fee)
    {
        return ledger.ComputeBalance(customerId, entries) - fee;
    }
}
