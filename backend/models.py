from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field

class ExecutionMode(str, Enum):
    STANDARD = "standard"
    DEEP_AI = "deep_ai"

class ExecutionEnvironment(str, Enum):
    VENV = "venv"
    DOCKER = "docker"

class StatusEnum(str, Enum):
    IDLE = "idle"
    CLONING = "cloning"
    ANALYZING = "analyzing"
    INSTALLING = "installing"
    RUNNING = "running"
    STOPPED = "stopped"
    FAILED = "failed"

class EnvVarItem(BaseModel):
    key: str
    value: str = ""
    default_value: str = ""
    is_secret: bool = False
    is_empty: bool = True
    source: str = ".env"

class OllamaModelRequirement(BaseModel):
    name: str
    role: str = "llm"  # "llm" | "embedding"
    source: str = ""
    installed: bool = False
    pull_command: str = ""
    is_primary: bool = True

class AIRequirements(BaseModel):
    is_ai_project: bool = False
    uses_ollama: bool = False
    ollama_installed: bool = False
    ollama_running: bool = False
    ollama_install_command: str = "winget install Ollama.Ollama"
    ollama_serve_command: str = "ollama serve"
    ai_libraries: list[str] = Field(default_factory=list)
    ollama_models: list[OllamaModelRequirement] = Field(default_factory=list)
    combined_pull_command: Optional[str] = None
    missing_pull_command: Optional[str] = None

class ServiceConfig(BaseModel):
    id: str = "backend"
    role: str = "backend"  # "backend" | "frontend" | "worker"
    name: str = "Backend API"
    framework: str = "generic"
    working_dir: str = "."
    install_command: Optional[str] = None
    run_command: Optional[str] = None
    build_command: Optional[str] = None  # Fix #339: role="build" servisi: kurulumdan sonra bir kez calisir, sunucu degildir
    port: int = 8000
    enabled: bool = True
    # Sabit portlu platformlar (Backstage): servis portu disindaki portlar, orn. {"backend": 7007}
    extra_ports: dict[str, int] = Field(default_factory=dict)
    note: str = ""

class RunRequest(BaseModel):
    repo_url: Optional[str] = None
    local_path: Optional[str] = None
    port: int = Field(default=8000, description="Target port for the application")
    mode: ExecutionMode = ExecutionMode.STANDARD
    preferred_env: Optional[ExecutionEnvironment] = None
    custom_run_command: Optional[str] = None
    custom_install_command: Optional[str] = None
    services: Optional[list[ServiceConfig]] = None
    env_vars: Optional[dict[str, str]] = None
    # Topluluk tarifinin komutlarini kullanici gordu ve onayladi: /detect'in verdigi parmak izi.
    approved_recipe: Optional[str] = None
    community_recipe_id: Optional[str] = None
    # Riskli komut kapisi: kullanicinin onayladigi komut kumesinin parmak izi (command_risk.fingerprint).
    approved_risky: Optional[str] = None


class CommandsAssessRequest(BaseModel):
    commands: list[Optional[str]] = Field(default_factory=list, max_length=50)

class CommunityRecipe(BaseModel):
    id: Optional[str] = None
    repo: str
    commit: Optional[str] = None
    same_commit: bool = False
    commands: list[str] = Field(default_factory=list)
    env_keys: list[str] = Field(default_factory=list)
    fingerprint: str
    # Topluluk dogrulamasi: bu tarifle yapilan calistirmalardan kaci basarili
    success_runs: int = 0
    total_runs: int = 0

class DetectRequest(BaseModel):
    repo_url: Optional[str] = None
    local_path: Optional[str] = None
    port: int = Field(default=8000, description="Target port for the application")

class SavedRecipe(BaseModel):
    framework: str
    install_command: Optional[str] = None
    run_command: Optional[str] = None
    port: int = 8000
    entrypoint: Optional[str] = None
    is_standard: bool = True
    services: list[ServiceConfig] = Field(default_factory=list)
    env_vars: dict[str, str] = Field(default_factory=dict)

class DetectResponse(BaseModel):
    framework: str
    is_standard: bool
    install_command: Optional[str] = None
    run_command: Optional[str] = None
    has_dockerfile: bool = False
    entrypoint: Optional[str] = None
    detected_files: list[str] = Field(default_factory=list)
    project_name: str
    path: str
    repo_owner: Optional[str] = None
    cached: bool = False
    last_run_status: Optional[str] = None
    saved_recipe: Optional[SavedRecipe] = None
    services: list[ServiceConfig] = Field(default_factory=list)
    env_vars: list[EnvVarItem] = Field(default_factory=list)
    ai_requirements: Optional[AIRequirements] = None
    # "local_cache" | "community" | "detector": tarif arama sirasinda nereden geldigi
    recipe_source: str = "detector"
    community_recipe: Optional[CommunityRecipe] = None

class OpenBrowserRequest(BaseModel):
    url: str
