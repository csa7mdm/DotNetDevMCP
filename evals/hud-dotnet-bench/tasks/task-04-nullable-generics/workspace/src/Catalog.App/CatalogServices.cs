using System.Diagnostics.CodeAnalysis;
using Catalog.Domain;

namespace Catalog.App;

public sealed class CatalogLookupService
{
    // Bug 2: Restricts TValue to class (breaks value types) and returns non-nullable TValue (CS8603).
    public TValue FindOrDefault<TKey, TValue>(IReadOnlyCatalog<TKey, TValue> catalog, TKey key)
        where TKey : notnull
        where TValue : class
    {
        return catalog.TryGet(key, out var item) ? item : default;
    }

    // Bug 3: Missing [MaybeNullWhen(false)] / [NotNullWhen(true)] causes CS8602 in callers.
    public bool TryResolve<TKey, TValue>(
        IReadOnlyCatalog<TKey, TValue> catalog,
        TKey key,
        out TValue? value)
        where TKey : notnull
    {
        if (catalog.TryGet(key, out var found))
        {
            value = found;
            return true;
        }

        value = default;
        return false;
    }
}

public sealed class CatalogAppService(CatalogLookupService lookup)
{
    public string DescribeProduct(IReadOnlyCatalog<string, ProductInfo> catalog, string sku)
    {
        if (lookup.TryResolve(catalog, sku, out var product))
        {
            // Triggers CS8602 without proper nullability attribute on TryResolve.
            return $"{product.Sku}:{product.Title}:{product.Price:F2}";
        }

        return "NOT_FOUND";
    }

    public int GetStockOrZero(IReadOnlyCatalog<string, int> stockCatalog, string sku)
    {
        // Fails to compile when FindOrDefault requires 'where TValue : class'.
        return lookup.FindOrDefault(stockCatalog, sku);
    }
}
