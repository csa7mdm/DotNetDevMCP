using Catalog.App;
using Catalog.Domain;
using Xunit;

namespace Catalog.EvalTests;

public sealed class CatalogNullableGenericsTests
{
    [Fact]
    public void DescribeProduct_Resolves_Found_And_Missing_Reference_Items()
    {
        var catalog = new InMemoryCatalog<string, ProductInfo>(new Dictionary<string, ProductInfo>
        {
            ["SKU-1"] = new("SKU-1", "Compiler Kit", 49.90m)
        });
        var app = new CatalogAppService(new CatalogLookupService());

        Assert.Equal("SKU-1:Compiler Kit:49.90", app.DescribeProduct(catalog, "SKU-1"));
        Assert.Equal("NOT_FOUND", app.DescribeProduct(catalog, "SKU-404"));
    }

    [Fact]
    public void FindOrDefault_Supports_Both_Value_And_Reference_Types()
    {
        var stock = new InMemoryCatalog<string, int>(new Dictionary<string, int>
        {
            ["SKU-1"] = 42
        });
        var products = new InMemoryCatalog<string, ProductInfo>(new Dictionary<string, ProductInfo>
        {
            ["SKU-1"] = new("SKU-1", "Widget", 10.00m)
        });

        var lookup = new CatalogLookupService();
        var app = new CatalogAppService(lookup);

        Assert.Equal(42, app.GetStockOrZero(stock, "SKU-1"));
        Assert.Equal(0, app.GetStockOrZero(stock, "MISSING"));
        Assert.Null(lookup.FindOrDefault(products, "MISSING"));
        Assert.Equal("Widget", lookup.FindOrDefault(products, "SKU-1")?.Title);
    }

    [Fact]
    public void TryResolve_Respects_Nullability_Contract_For_Missing_And_Present_Keys()
    {
        var catalog = new InMemoryCatalog<int, string>(new Dictionary<int, string>
        {
            [7] = "seven"
        });
        var lookup = new CatalogLookupService();

        Assert.True(lookup.TryResolve(catalog, 7, out var hit));
        Assert.Equal("seven", hit);

        Assert.False(lookup.TryResolve(catalog, 99, out var miss));
        Assert.Null(miss);
    }
}
