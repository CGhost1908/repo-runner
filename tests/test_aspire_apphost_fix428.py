"""Fix #428: Aspire AppHost'taki Postgres/Redis/kapsayicilar yan servis, adresleri uygulama argumani olur (micro-commerce)."""
import pytest

from backend.services import aspire_apphost, dotnet_docker, sidecars
from backend.services.detector import StackDetector
from tests.test_maven_modules_fix421 import _w

# baotoq/micro-commerce src/MicroCommerce.AppHost/AppHost.cs satirlari
APPHOST = '''using CommunityToolkit.Aspire.Hosting.Dapr;
var builder = DistributedApplication.CreateBuilder(args);
var daprAppApiToken = AddSecret("dapr-app-api-token");
var postgres = builder.AddPostgres("postgres");
#pragma warning disable ASPIRECERTIFICATES001 // WithoutHttpsCertificate is experimental
var redis = builder.AddRedis("redis").WithoutHttpsCertificate();
#pragma warning restore ASPIRECERTIFICATES001
var temporal = builder.AddContainer("temporal", "temporalio/temporal", "1.5.1")
    .WithArgs("server", "start-dev", "--ip", "0.0.0.0")
    .WithEndpoint(targetPort: 7233, name: "grpc")
    .WithHttpEndpoint(targetPort: 8233, name: "ui");
var unused = builder.AddContainer("grafana", "grafana/grafana");
var keycloak = builder.AddKeycloak("keycloak", port: fixedPorts ? 8080 : null).WithRealmImport("./Realms");
if (!ephemeral)
{
    postgres.WithDataVolume().WithLifetime(ContainerLifetime.Persistent);
    temporal.WithArgs("--db-filename", "/temporal-data/temporal.db").WithVolume("temporal-data", "/temporal-data");
}
var db = postgres.AddDatabase("micro-commerce-db");
var storage = builder.AddAzureStorage("storage").RunAsEmulator(emulator =>
{
    emulator.WithImageTag("3.37.0");
});
var blobs = storage.AddBlobs("blobs");
var api = builder.AddProject<Projects.MicroCommerce_ApiService>("apiservice")
    .WithDaprSidecar(sidecar => sidecar
        .WithOptions(new DaprSidecarOptions { AppId = "apiservice" }))
    .WithEnvironment("APP_API_TOKEN", daprAppApiToken)
    // Over plain HTTP; no certificate
    .WithReference(db)
    .WaitFor(db)
    .WithReference(blobs)
    .WaitFor(redis)
    .WithEnvironment("Temporal__Address", temporal.GetEndpoint("grpc").Property(EndpointProperty.HostAndPort))
    .WithEnvironment("Temporal__Namespace", "default")
    .WaitFor(temporal)
    .WaitFor(keycloak);
builder.Build().Run();
'''
WEB = '<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup></Project>'


@pytest.fixture
def repo(tmp_path):
    _w(tmp_path, "src/MicroCommerce.AppHost/AppHost.cs", APPHOST)
    _w(tmp_path, "src/MicroCommerce.AppHost/MicroCommerce.AppHost.csproj", '<Project Sdk="Aspire.AppHost.Sdk/13.6.0"></Project>')
    _w(tmp_path, "src/MicroCommerce.ApiService/MicroCommerce.ApiService.csproj", WEB)
    _w(tmp_path, "src/MicroCommerce.ApiService/Program.cs", "var app = WebApplication.CreateBuilder(args).Build(); app.Run();")
    return tmp_path


def test_used_resources_become_sidecars(repo):
    found = {s["name"]: s for s in sidecars.infra_services(repo)}
    assert set(found) == {"postgres", "redis", "temporal"}  # kullanilmayan grafana ve desteklenmeyen keycloak yok
    assert "POSTGRES_DB=micro-commerce-db" in found["postgres"]["env"]
    assert found["temporal"]["image"] == "temporalio/temporal:1.5.1"
    assert found["temporal"]["command"] == ["server", "start-dev", "--ip", "0.0.0.0"]
    assert found["temporal"]["ports"] == [7233, 8233]


@pytest.mark.parametrize("sdks", [(8,), (10,)])  # (8,): konteyner yolu, (10,): kurulu SDK ile yerel yol
def test_addresses_reach_the_api_command(repo, monkeypatch, sdks):
    monkeypatch.setattr(dotnet_docker, "installed_sdk_majors", lambda: sdks)
    monkeypatch.setattr(dotnet_docker, "installed_sdk_versions", lambda: ())
    monkeypatch.setattr(dotnet_docker.shutil, "which", lambda t: t)
    stack = StackDetector().analyze(repo, 8301)
    api = next(s for s in stack.services if "ApiService" in s["run_command"])
    assert ("docker run" in api["run_command"]) == (sdks == (8,))
    assert "--ConnectionStrings:micro-commerce-db=Host=127.0.0.1;Port=5432;Username=postgres;Database=micro-commerce-db" in api["run_command"]
    assert "--Temporal:Address=127.0.0.1:7233" in api["run_command"] and "--Temporal:Namespace=default" in api["run_command"]
    assert "--ConnectionStrings:blobs=UseDevelopmentStorage=true" in api["run_command"]
    assert "APP_API_TOKEN" not in api["run_command"]
    assert any("Fix #428" in d for d in stack.detected_files)


def test_compose_repo_or_missing_apphost_is_unchanged(repo):
    _w(repo, "docker-compose.yml", "services:\n  db:\n    image: postgres:16\n")
    assert [s["name"] for s in sidecars.infra_services(repo)] == ["db"]
    (repo / "src/MicroCommerce.AppHost/AppHost.cs").unlink()
    assert aspire_apphost.app_args(repo, "src/MicroCommerce.ApiService/MicroCommerce.ApiService.csproj") == []


def test_unsafe_container_arguments_are_refused(repo):
    _w(repo, "src/MicroCommerce.AppHost/AppHost.cs", APPHOST.replace('"start-dev"', '"a b;c"'))
    assert "temporal" not in {s["name"] for s in aspire_apphost.services(repo)}
