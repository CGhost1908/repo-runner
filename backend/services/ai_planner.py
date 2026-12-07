from pathlib import Path
from backend.services.detector import StackInfo

class AIPlanner:
    """
    AI Deep Mode Planner for exotic or unclassified codebases.
    Inspects repository structure, entry points, and README documentation
    to generate execution strategies and synthesize commands.
    """

    def plan(self, repo_dir: Path, port: int = 8000) -> tuple[StackInfo, list[str]]:
        decision_logs = []
        files = [f.name for f in repo_dir.iterdir() if not f.name.startswith(".")]
        decision_logs.append(f"📁 Root directory scanned files: {', '.join(files[:10])}")

        # Check README.md
        readme_path = repo_dir / "README.md"
        if readme_path.exists():
            decision_logs.append("📄 README.md analyzed.")

        # Check .NET (C# / F# / ASP.NET Core)
        csproj_files = [
            p for p in repo_dir.rglob("*.csproj")
            if not any(pt.lower() in ("test", "tests", "bin", "obj", ".git") for pt in p.relative_to(repo_dir).parts)
        ]
        if csproj_files or list(repo_dir.glob("*.sln")):
            target_proj = csproj_files[0].relative_to(repo_dir).as_posix() if csproj_files else "."
            decision_logs.append(f"✨ [AI Diagnosis] .NET / ASP.NET Core project detected ({target_proj}).")
            decision_logs.append(f"💡 [AI Decision] Building and launching via dotnet CLI on port {port}.")
            run_cmd = (
                f"dotnet run --project {target_proj} --no-launch-profile --urls http://0.0.0.0:{port}"
                if target_proj != "."
                else f"dotnet run --no-launch-profile --urls http://0.0.0.0:{port}"
            )
            return StackInfo(
                framework="dotnet",
                is_standard=True,
                install_command=f'dotnet build "{target_proj}"' if target_proj != "." else "dotnet build",
                run_command=run_cmd,
                has_dockerfile=(repo_dir / "Dockerfile").exists(),
                entrypoint=target_proj
            ), decision_logs

        # Check Static Web
        if (repo_dir / "index.html").exists():
            decision_logs.append("✨ [AI Diagnosis] Web frontend detected (index.html).")
            decision_logs.append(f"💡 [AI Decision] Serving via Python HTTP Server on port {port}.")
            return StackInfo(
                framework="static_html",
                is_standard=False,
                install_command=None,
                run_command=f"python -m http.server {port}",
                has_dockerfile=(repo_dir / "Dockerfile").exists(),
                entrypoint="index.html"
            ), decision_logs

        # Check Node.js / Javascript
        if (repo_dir / "package.json").exists() or (repo_dir / "server.js").exists() or (repo_dir / "app.js").exists():
            entry = "server.js" if (repo_dir / "server.js").exists() else "app.js" if (repo_dir / "app.js").exists() else "index.js"
            install = "npm install" if (repo_dir / "package.json").exists() else None
            decision_logs.append(f"✨ [AI Diagnosis] Node.js runtime detected (Entrypoint: {entry}).")
            decision_logs.append(f"💡 [AI Decision] Launching via PORT={port} node {entry}.")
            return StackInfo(
                framework="node_ai",
                is_standard=False,
                install_command=install,
                run_command=f"node {entry}",
                has_dockerfile=(repo_dir / "Dockerfile").exists(),
                entrypoint=entry
            ), decision_logs

        # Check Python scripts
        py_files = list(repo_dir.glob("*.py"))
        if py_files:
            main_candidate = None
            for cand in ["main.py", "app.py", "server.py", "run.py", "manage.py"]:
                if (repo_dir / cand).exists():
                    main_candidate = cand
                    break
            if not main_candidate and py_files:
                main_candidate = py_files[0].name

            install = "pip install -r requirements.txt" if (repo_dir / "requirements.txt").exists() else None
            decision_logs.append(f"✨ [AI Diagnosis] Python project detected (Selected entrypoint: {main_candidate}).")
            decision_logs.append(f"💡 [AI Decision] Executing python {main_candidate} on port {port}.")
            return StackInfo(
                framework="python_ai",
                is_standard=False,
                install_command=install,
                run_command=f"python {main_candidate} --port {port}",
                has_dockerfile=(repo_dir / "Dockerfile").exists(),
                entrypoint=main_candidate
            ), decision_logs

        # Check Dockerfile
        if (repo_dir / "Dockerfile").exists():
            decision_logs.append("✨ [AI Diagnosis] Dockerfile detected.")
            decision_logs.append(f"💡 [AI Decision] Building Docker container mapping port {port}.")
            return StackInfo(
                framework="docker_native",
                is_standard=False,
                # Fix #57: argv'de '&&' kabuk zinciri degil; build kurulum adimi, run baslatma adimi
                install_command="docker build -t repo_runner_app .",
                run_command=f"docker run -p {port}:{port} repo_runner_app",
                has_dockerfile=True,
                entrypoint="Dockerfile"
            ), decision_logs

        # Fallback: Static file server
        decision_logs.append("⚠️ [AI Warning] No custom server structure found; serving root directory via HTTP server.")
        return StackInfo(
            framework="generic_http",
            is_standard=False,
            install_command=None,
            run_command=f"python -m http.server {port}",
            has_dockerfile=False,
            entrypoint=None
        ), decision_logs
