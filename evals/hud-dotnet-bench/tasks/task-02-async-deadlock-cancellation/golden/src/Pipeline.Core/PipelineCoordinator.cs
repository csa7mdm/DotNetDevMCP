namespace Pipeline.Core;

public interface IPipelineBackend
{
    Task<string> FetchAsync(string key, CancellationToken cancellationToken);
}

public sealed class PipelineCoordinator(IPipelineBackend backend)
{
    public async Task<IReadOnlyList<string>> ExecuteBatchAsync(
        IReadOnlyList<string> keys,
        CancellationToken cancellationToken = default)
    {
        cancellationToken.ThrowIfCancellationRequested();

        var results = new List<string>(keys.Count);
        foreach (var key in keys)
        {
            cancellationToken.ThrowIfCancellationRequested();
            var value = await FetchStageAsync(key, cancellationToken).ConfigureAwait(false);
            results.Add(value);
        }

        return results;
    }

    private async Task<string> FetchStageAsync(string key, CancellationToken cancellationToken)
    {
        await Task.Yield();
        cancellationToken.ThrowIfCancellationRequested();
        var raw = await backend.FetchAsync(key, cancellationToken).ConfigureAwait(false);
        return raw.Trim().ToUpperInvariant();
    }
}
