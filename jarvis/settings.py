"""Percorsi e configurazione. Tutto parte da JARVIS_ROOT: nessun percorso è scritto nel codice.

JARVIS_ROOT viene dalla variabile d'ambiente (il servizio systemd la imposta); se manca si usa la cartella
che contiene il pacchetto jarvis/. I segreti NON stanno qui: si leggono da os.environ quando servono.
"""
import os
import threading
from dataclasses import dataclass
from pathlib import Path

import yaml


def _read_yaml(path: Path) -> dict:
    with open(path) as f:
        return yaml.safe_load(f) or {}


@dataclass(frozen=True)
class Settings:
    root: Path
    config: dict
    hosts: dict
    entities: dict

    # ---- percorsi ----
    @property
    def config_dir(self) -> Path:
        return self.root / "config"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    @property
    def state_dir(self) -> Path:
        return self.root / "state"

    @property
    def actions_log(self) -> Path:
        return self.logs_dir / "actions.log"

    @property
    def scripts_archive(self) -> Path:
        return self.logs_dir / "scripts"

    @property
    def ssh_key(self) -> Path:
        return self.root / ".ssh" / "id_jarvis"

    @property
    def ssh_root_key(self) -> Path:
        return self.root / ".ssh" / "id_jarvis_root"

    @property
    def known_hosts(self) -> Path:
        return self.root / ".ssh" / "known_hosts"

    # ---- valori ----
    @property
    def ha_url(self) -> str:
        return self.config["home_assistant"]["url"].rstrip("/")

    @property
    def confirm_ttl(self) -> int:
        return int((self.config.get("jarvis") or {}).get("confirm_timeout_seconds", 60))

    @property
    def llm(self) -> dict:
        return self.config.get("llm") or {}

    @property
    def test_mode(self) -> bool:
        return os.environ.get("JARVIS_TEST_MODE") == "1"


def load(root: str | os.PathLike | None = None) -> Settings:
    root = Path(root or os.environ.get("JARVIS_ROOT") or Path(__file__).resolve().parent.parent)
    cfg_dir = root / "config"
    return Settings(
        root=root,
        config=_read_yaml(cfg_dir / "config.yaml"),
        hosts=(_read_yaml(cfg_dir / "hosts.yaml").get("hosts") or {}),
        entities=_read_yaml(cfg_dir / "entities.yaml"),
    )


_lock = threading.Lock()
_current: Settings | None = None


def get() -> Settings:
    """Configurazione caricata una volta sola e poi riusata."""
    global _current
    with _lock:
        if _current is None:
            _current = load()
        return _current


def reset() -> None:
    """Dimentica la configurazione caricata (serve ai test)."""
    global _current
    with _lock:
        _current = None
