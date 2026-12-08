using System.Collections.Concurrent;
using Pipeline.Core;
using Xunit;

namespace Pipeline.EvalTests;

public sealed class PipelineCoordinatorTests
{
    [Fact]
    public void ExecuteBatchAsync_DoesNotDeadlock_OnSingleThreadedSyncContext()
    {
        var backend = new RecordingBackend();
        var coordinator = new PipelineCoordinator(backend);

        var completed = new ManualResetEventSlim(false);
        IReadOnlyList<string>? output = null;
        Exception? captured = null;

        var worker = new Thread(() =>
        {
            using var ctx = new SingleThreadedSyncContext();
            SynchronizationContext.SetSynchronizationContext(ctx);
            try
            {
                var task = coordinator.ExecuteBatchAsync(["alpha", "beta"], CancellationToken.None);
                // Pump continuations posted to the SynchronizationContext until task finishes or watchdog fires.
                ctx.PumpUntilComplete(task, TimeSpan.FromMilliseconds(1500));
                if (task.IsCompletedSuccessfully)
                {
                    output = task.Result;
                }
                else if (task.IsFaulted)
                {
                    captured = task.Exception;
                }
            }
            catch (Exception ex)
            {
                captured = ex;
            }
            finally
            {
                completed.Set();
            }
        })
        {
            IsBackground = true
        };

        worker.Start();
        Assert.True(completed.Wait(TimeSpan.FromSeconds(2)), "Execution deadlocked on single-threaded SynchronizationContext.");
        Assert.Null(captured);
        Assert.NotNull(output);
        Assert.Equal(["VAL:ALPHA", "VAL:BETA"], output!);
    }

    [Fact]
    public async Task ExecuteBatchAsync_Honors_PreCanceled_Token()
    {
        var backend = new RecordingBackend();
        var coordinator = new PipelineCoordinator(backend);
        using var cts = new CancellationTokenSource();
        cts.Cancel();

        await Assert.ThrowsAnyAsync<OperationCanceledException>(
            () => coordinator.ExecuteBatchAsync(["k1", "k2"], cts.Token));
        Assert.Equal(0, backend.CallCount);
    }

    [Fact]
    public async Task ExecuteBatchAsync_Propagates_CancellationToken_To_Backend()
    {
        using var cts = new CancellationTokenSource();
        var backend = new RecordingBackend(cancelAfterFirstCall: cts);
        var coordinator = new PipelineCoordinator(backend);

        await Assert.ThrowsAnyAsync<OperationCanceledException>(
            () => coordinator.ExecuteBatchAsync(["first", "second"], cts.Token));

        Assert.True(backend.SawCancelableToken, "Backend did not receive the caller's CancellationToken.");
        Assert.Equal(1, backend.CallCount);
    }

    private sealed class RecordingBackend(CancellationTokenSource? cancelAfterFirstCall = null) : IPipelineBackend
    {
        public int CallCount { get; private set; }
        public bool SawCancelableToken { get; private set; }

        public async Task<string> FetchAsync(string key, CancellationToken cancellationToken)
        {
            cancellationToken.ThrowIfCancellationRequested();
            if (cancellationToken.CanBeCanceled)
            {
                SawCancelableToken = true;
            }

            CallCount++;
            await Task.Delay(25, cancellationToken).ConfigureAwait(false);
            cancelAfterFirstCall?.Cancel();
            return $" val:{key} ";
        }
    }

    private sealed class SingleThreadedSyncContext : SynchronizationContext, IDisposable
    {
        private readonly BlockingCollection<(SendOrPostCallback Callback, object? State)> _queue = new();

        public override void Post(SendOrPostCallback d, object? state) => _queue.Add((d, state));

        public void PumpUntilComplete(Task task, TimeSpan timeout)
        {
            var deadline = DateTime.UtcNow + timeout;
            while (!task.IsCompleted)
            {
                var remaining = deadline - DateTime.UtcNow;
                if (remaining <= TimeSpan.Zero)
                {
                    throw new TimeoutException("Deadlock detected on single-threaded SynchronizationContext.");
                }

                var waitMs = (int)Math.Min(50, Math.Max(1, remaining.TotalMilliseconds));
                if (_queue.TryTake(out var work, waitMs))
                {
                    work.Callback(work.State);
                }
            }
        }

        public void Dispose() => _queue.Dispose();
    }
}
