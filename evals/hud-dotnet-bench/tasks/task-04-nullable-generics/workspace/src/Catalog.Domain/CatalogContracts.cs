using System.Diagnostics.CodeAnalysis;

namespace Catalog.Domain;

// Bug 1: TKey cannot be covariant (out) when used in an input parameter position (CS1961),
// and TItem cannot be 'out' in an out-parameter position (CS1961).
public interface IReadOnlyCatalog<out TKey, out TItem>
    where TKey : notnull
{
    bool TryGet(TKey key, out TItem? item);
    IReadOnlyCollection<TItem> All { get; }
}

public sealed class InMemoryCatalog<TKey, TItem> : IReadOnlyCatalog<TKey, TItem>
    where TKey : notnull
{
    private readonly Dictionary<TKey, TItem> _items;

    public InMemoryCatalog(IDictionary<TKey, TItem> seed)
    {
        _items = new Dictionary<TKey, TItem>(seed);
    }

    public bool TryGet(TKey key, [MaybeNullWhen(false)] out TItem item)
    {
        return _items.TryGetValue(key, out item);
    }

    public IReadOnlyCollection<TItem> All => _items.Values;
}

public sealed record ProductInfo(string Sku, string Title, decimal Price);
