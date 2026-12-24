using System.Diagnostics;
using DotNetDevMCP.CodeIntelligence.Services;
using Microsoft.CodeAnalysis;
using Microsoft.Extensions.Logging.Abstractions;

namespace DotNetDevMCP.CodeIntelligence.Tests;

/// <summary>The server runs on net10 but must analyze net11 / C# 15 code. Needs the .NET 11 SDK.</summary>
public sealed class Net11SolutionTests : IDisposable {
    private readonly string _root = Directory.CreateTempSubdirectory("net11-fixture-").FullName;

    [Fact]
    public async Task Loads_a_net11_solution_that_declares_a_union() {
        File.WriteAllText(Path.Combine(_root, "Lib.csproj"),
            "<Project Sdk=\"Microsoft.NET.Sdk\"><PropertyGroup><TargetFramework>net11.0</TargetFramework></PropertyGroup></Project>");
        File.WriteAllText(Path.Combine(_root, "Pet.cs"), """
            public record Cat(string Name);
            public record Dog(string Name);
            public union Pet(Cat, Dog);

            public static class Pets {
                public static string NameOf(Pet pet) => pet switch { Cat c => c.Name, Dog d => d.Name };
            }
            """);
        Dotnet("new sln --name Fixture --format sln");
        Dotnet("sln Fixture.sln add Lib.csproj");
        Dotnet("restore Fixture.sln");

        using var manager = new SolutionManager(NullLogger<SolutionManager>.Instance, new FuzzyFqnLookupService(NullLogger<FuzzyFqnLookupService>.Instance));
        await manager.LoadSolutionAsync(Path.Combine(_root, "Fixture.sln"), CancellationToken.None);

        var project = Assert.Single(manager.CurrentSolution!.Projects);
        var compilation = await project.GetCompilationAsync();
        Assert.Empty(compilation!.GetDiagnostics().Where(d => d.Severity == DiagnosticSeverity.Error));
        Assert.NotNull(compilation.GetTypeByMetadataName("Pet"));
    }

    private void Dotnet(string arguments) {
        using var process = Process.Start(new ProcessStartInfo("dotnet", arguments) {
            WorkingDirectory = _root, RedirectStandardOutput = true, RedirectStandardError = true,
        })!;
        var output = process.StandardOutput.ReadToEnd() + process.StandardError.ReadToEnd();
        process.WaitForExit();
        Assert.True(process.ExitCode == 0, $"dotnet {arguments}: {output}");
    }

    public void Dispose() {
        try { Directory.Delete(_root, recursive: true); } catch (IOException) { } catch (UnauthorizedAccessException) { }
    }
}
