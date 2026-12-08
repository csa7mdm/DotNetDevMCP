using TenantApi;

var builder = WebApplication.CreateBuilder(args);

builder.Host.UseDefaultServiceProvider(options =>
{
    options.ValidateScopes = true;
    options.ValidateOnBuild = true;
});

builder.Services.AddSingleton<IAuditJournal, InMemoryAuditJournal>();
builder.Services.AddScoped<ITenantContext, RequestTenantContext>();
builder.Services.AddScoped<IAuditSink, ScopedAuditSink>();
builder.Services.AddScoped<AuditCoordinator>();

var app = builder.Build();

app.Use(async (context, next) =>
{
    var tenantContext = context.RequestServices.GetRequiredService<ITenantContext>();
    tenantContext.TenantId = context.Request.Headers["X-Tenant-Id"].FirstOrDefault() ?? "default";
    await next();
});

app.MapGet("/health", () => Results.Ok(new { status = "ok" }));

app.MapPost("/audit/{action}", (string action, AuditCoordinator coordinator) =>
{
    var response = coordinator.Record(action);
    return Results.Ok(response);
});

app.Run();

public partial class Program;
