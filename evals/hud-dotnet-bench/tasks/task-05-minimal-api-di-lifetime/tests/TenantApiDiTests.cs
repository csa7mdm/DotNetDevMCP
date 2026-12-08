using System.Net;
using System.Net.Http.Json;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.Extensions.DependencyInjection;
using TenantApi;
using Xunit;

namespace TenantApi.EvalTests;

public sealed class TenantApiDiTests
{
    private static WebApplicationFactory<Program> CreateStrictFactory()
    {
        return new WebApplicationFactory<Program>()
            .WithWebHostBuilder(builder =>
            {
                builder.UseDefaultServiceProvider(options =>
                {
                    options.ValidateScopes = true;
                    options.ValidateOnBuild = true;
                });
            });
    }

    [Fact]
    public async Task Host_Builds_Under_Strict_DI_Scope_Validation()
    {
        await using var factory = CreateStrictFactory();
        using var client = factory.CreateClient();

        var response = await client.GetAsync("/health");
        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
    }

    [Fact]
    public async Task AuditEndpoint_Isolates_Tenant_Context_Per_Request()
    {
        await using var factory = CreateStrictFactory();
        using var client = factory.CreateClient();

        using var reqA = new HttpRequestMessage(HttpMethod.Post, "/audit/login");
        reqA.Headers.Add("X-Tenant-Id", "tenant-alpha");
        var resA = await client.SendAsync(reqA);
        Assert.Equal(HttpStatusCode.OK, resA.StatusCode);
        var bodyA = await resA.Content.ReadFromJsonAsync<AuditResponse>();

        using var reqB = new HttpRequestMessage(HttpMethod.Post, "/audit/export");
        reqB.Headers.Add("X-Tenant-Id", "tenant-beta");
        var resB = await client.SendAsync(reqB);
        Assert.Equal(HttpStatusCode.OK, resB.StatusCode);
        var bodyB = await resB.Content.ReadFromJsonAsync<AuditResponse>();

        Assert.NotNull(bodyA);
        Assert.NotNull(bodyB);
        Assert.Equal("tenant-alpha", bodyA!.TenantId);
        Assert.Equal(1, bodyA.TotalForTenant);
        Assert.Equal("tenant-beta", bodyB!.TenantId);
        Assert.Equal(1, bodyB.TotalForTenant);
    }

    [Fact]
    public async Task AuditEndpoint_Has_Zero_Tenant_Bleed_Under_Concurrent_Requests()
    {
        await using var factory = CreateStrictFactory();
        using var client = factory.CreateClient();

        var tasks = Enumerable.Range(0, 12).Select(async i =>
        {
            var tenant = i % 2 == 0 ? "tenant-even" : "tenant-odd";
            using var req = new HttpRequestMessage(HttpMethod.Post, $"/audit/op-{i}");
            req.Headers.Add("X-Tenant-Id", tenant);
            var res = await client.SendAsync(req);
            res.EnsureSuccessStatusCode();
            var body = await res.Content.ReadFromJsonAsync<AuditResponse>();
            return (ExpectedTenant: tenant, Actual: body!);
        });

        var results = await Task.WhenAll(tasks);

        foreach (var (expected, actual) in results)
        {
            Assert.Equal(expected, actual.TenantId);
        }

        var journal = factory.Services.GetRequiredService<IAuditJournal>();
        Assert.Equal(6, journal.GetForTenant("tenant-even").Count);
        Assert.Equal(6, journal.GetForTenant("tenant-odd").Count);
    }
}
