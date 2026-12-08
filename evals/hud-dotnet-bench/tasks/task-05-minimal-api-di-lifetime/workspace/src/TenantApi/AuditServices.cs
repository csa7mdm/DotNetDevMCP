using System.Collections.Concurrent;

namespace TenantApi;

public interface ITenantContext
{
    string TenantId { get; set; }
}

public sealed class RequestTenantContext : ITenantContext
{
    public string TenantId { get; set; } = "anonymous";
}

public sealed record AuditRecord(string TenantId, string ActionName);

public interface IAuditJournal
{
    void Append(AuditRecord record);
    IReadOnlyList<AuditRecord> GetForTenant(string tenantId);
}

public sealed class InMemoryAuditJournal : IAuditJournal
{
    private readonly ConcurrentQueue<AuditRecord> _records = new();

    public void Append(AuditRecord record) => _records.Enqueue(record);

    public IReadOnlyList<AuditRecord> GetForTenant(string tenantId) =>
        _records.Where(r => string.Equals(r.TenantId, tenantId, StringComparison.Ordinal)).ToList();
}

public interface IAuditSink
{
    int RecordForCurrentTenant(string actionName);
}

public sealed class ScopedAuditSink(ITenantContext tenantContext, IAuditJournal journal) : IAuditSink
{
    public int RecordForCurrentTenant(string actionName)
    {
        journal.Append(new AuditRecord(tenantContext.TenantId, actionName));
        return journal.GetForTenant(tenantContext.TenantId).Count;
    }
}

public sealed record AuditResponse(string TenantId, string Action, int TotalForTenant);

public sealed class AuditCoordinator(ITenantContext tenantContext, IAuditSink sink)
{
    public AuditResponse Record(string actionName)
    {
        var count = sink.RecordForCurrentTenant(actionName);
        return new AuditResponse(tenantContext.TenantId, actionName, count);
    }
}
