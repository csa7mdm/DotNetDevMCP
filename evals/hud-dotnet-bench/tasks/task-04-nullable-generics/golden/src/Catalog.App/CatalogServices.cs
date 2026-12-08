using System.Diagnostics.CodeAnalysis;
using Catalog.Domain;

namespace Catalog.App;

public sealed class CatalogLookupService
{
    public TValue? FindOrDefault<TKey, TValue>(IReadOnlyCatalog<TKey, TValue> catalog, TKey key)
        where TKey : notnull
    {
        return catalog.TryGet(key, out var item) ? item : default;
    }

    public bool TryResolve<TKey, TValue>(
        IReadOnlyCatalog<TKey, TValue> catalog,
        TKey key,
        [MaybeNullWhen(false)] out TValue value)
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
            return $"{product.Sku}:{product.Title}:{product.Price:F2}";
        }

        return "NOT_FOUND";
    }

    public int GetStockOrZero(IReadOnlyCatalog<string, int> stockCatalog, string sku)
    {
        return lookup.FindOrDefault(stockCatalog, sku);
    }
}
