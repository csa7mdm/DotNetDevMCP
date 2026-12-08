namespace Pipeline.Core;

public interface IPipelineBackend
{
    Task<string> FetchAsync(string key, CancellationToken cancellationToken);
}

public sealed class PipelineCoordinator(IPipelineBackend backend)
{
    public Task<IReadOnlyList<string>> ExecuteBatchAsync(
        IReadOnlyList<string> keys,
        CancellationToken cancellationToken = default)
    {
        var results = new List<string>(keys.Count);
        foreach (var key in keys)
        {
            // Bug 1: sync-over-async deadlocks under single-threaded SynchronizationContext.
            // Bug 2: drops cancellationToken instead of checking and forwarding it.
            var value = FetchStageAsync(key).GetAwaiter().GetResult();
            results.Add(value);
        }

        return Task.FromResult<IReadOnlyList<string>>(results);
    }

    private async Task<string> FetchStageAsync(string key)
    {
        // Bug 3: captures SynchronizationContext (missing ConfigureAwait(false))
        // and passes CancellationToken.None to backend.
        await Task.Yield();
        var raw = await backend.FetchAsync(key, CancellationToken.None);
        return raw.Trim().ToUpperInvariant();
    }
}
