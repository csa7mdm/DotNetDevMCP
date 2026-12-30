using System.Text.Json;
using DotNetDevMCP.CodeIntelligence.Mcp.Tools;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.Text;

namespace DotNetDevMCP.CodeIntelligence.Tests;

public class CheckDiagnosticsAndDeterminismTests {
    [Fact]
    public async Task CollectDiagnostics_DetectsErrorsAndWarningsDeterministicallyWithoutBuild() {
        using var workspace = new AdhocWorkspace();
        var projId = ProjectId.CreateNewId();
        var docA = DocumentId.CreateNewId(projId);
        var docB = DocumentId.CreateNewId(projId);

        var solution = workspace.CurrentSolution
            .AddProject(projId, "SampleProj", "SampleProj", LanguageNames.CSharp)
            .WithProjectCompilationOptions(projId, new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary))
            .AddMetadataReference(projId, MetadataReference.CreateFromFile(typeof(object).Assembly.Location))
            .AddDocument(docB, "B.cs", SourceText.From("public class B { public void M() { int x = unknownVar; } }"), filePath: "B.cs")
            .AddDocument(docA, "A.cs", SourceText.From("public class A { public void M() { int unused = 1; } }"), filePath: "A.cs");

        var errorOnlyJson = JsonSerializer.Serialize(await AnalysisTools.CollectDiagnosticsAsync(
            solution, null, "Error", null, 100, CancellationToken.None));
        using var errDoc = JsonDocument.Parse(errorOnlyJson);
        Assert.Equal(1, errDoc.RootElement.GetProperty("errorCount").GetInt32());
        Assert.Equal("CS0103", errDoc.RootElement.GetProperty("diagnostics")[0].GetProperty("id").GetString());

        var warnAndErrorJson = JsonSerializer.Serialize(await AnalysisTools.CollectDiagnosticsAsync(
            solution, null, "Warning", null, 1, CancellationToken.None));
        using var warnDoc = JsonDocument.Parse(warnAndErrorJson);
        Assert.True(warnDoc.RootElement.GetProperty("truncated").GetBoolean());
        Assert.Equal(1, warnDoc.RootElement.GetProperty("displayedDiagnostics").GetInt32());
        Assert.Equal("Error", warnDoc.RootElement.GetProperty("diagnostics")[0].GetProperty("severity").GetString());
    }
}
