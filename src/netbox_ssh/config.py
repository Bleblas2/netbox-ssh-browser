from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from platformdirs import user_cache_path, user_data_path

from .inventory import DEFAULT_ADDRESS_ORDER
from .terminal import DEFAULT_CONNECT_TIMEOUT
from .config_upgrade import upgrade_config_file

@dataclass(frozen=True)
class Config:
    """Efektywna konfiguracja po połączeniu pliku TOML i zmiennych powłoki."""

    netbox_url: str | None
    api_token: str | None = field(repr=False)
    verify_ssl: bool
    cache_path: Path
    manual_path: Path
    config_path: Path
    device_roles: tuple[str, ...]
    device_statuses: tuple[str, ...]
    ignored_manufacturers: tuple[str, ...]
    ignored_device_types: tuple[str, ...] = ()
    ignored_name_patterns: tuple[str, ...] = ()
    jump_host: str | None = None
    jump_state_path: Path | None = None
    tree_layout: str = "auto"
    tree_unassigned_group: str = "Other sites"
    address_order: tuple[str, ...] = DEFAULT_ADDRESS_ORDER
    tree_sort_by: str = "city"
    connect_timeout: int = DEFAULT_CONNECT_TIMEOUT

    @classmethod
    def from_env(cls) -> "Config":
        # platformdirs dobiera natywny katalog cache dla macOS, Linuxa i Windows.
        cache_home = user_cache_path("netbox-ssh-browser", appauthor=False)
        # Ręczne wpisy są danymi użytkownika, a nie cache i nie mogą znikać przy czyszczeniu cache.
        data_home = user_data_path("netbox-ssh-browser", appauthor=False)
        config_home = Path(
            os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
        )
        user_config_path = config_home / "netbox-ssh-browser" / "config.toml"
        local_config_path = Path.cwd() / "config.toml"
        configured_path = os.environ.get("NETBOX_SSH_CONFIG")
        # Jawnie wskazany plik ma pierwszeństwo, następnie konfiguracja użytkownika,
        # a na końcu config.toml z bieżącego katalogu projektu.
        if configured_path:
            config_path = Path(configured_path).expanduser()
        elif user_config_path.is_file():
            config_path = user_config_path
        elif local_config_path.is_file():
            config_path = local_config_path
        else:
            config_path = user_config_path
        file_config = _read_config(config_path)
        sections = {}
        for name in ("netbox", "sync", "ssh", "tree"):
            value = file_config.get(name, {})
            if not isinstance(value, dict):
                raise ValueError(f"{name} must be a TOML table")
            sections[name] = value
        netbox = sections["netbox"]
        sync = sections["sync"]
        address_order = sync.get("address_order", list(DEFAULT_ADDRESS_ORDER))
        if (not isinstance(address_order, list)
                or any(not isinstance(value, str) or value not in DEFAULT_ADDRESS_ORDER
                       for value in address_order)
                or len(set(address_order)) != len(address_order)):
            raise ValueError(
                "sync.address_order must be an array of unique field names: "
                "primary_ip4, primary_ip6, oob_ip, fqdn"
            )
        ssh = sections["ssh"]
        tree = sections["tree"]
        layout = tree.get("layout", "auto")
        if layout not in ("auto", "regions", "sites"):
            raise ValueError("tree.layout must be auto, regions, or sites")
        sort_by = tree.get("sort_by", "")
        if isinstance(sort_by, str):
            sort_by = sort_by.strip().casefold() or "city"
        if sort_by not in ("city", "branch"):
            raise ValueError("tree.sort_by must be city or branch")
        unassigned_group = tree.get("unassigned_group", "Other sites")
        if not isinstance(unassigned_group, str) or not unassigned_group.strip():
            raise ValueError("tree.unassigned_group must be non-empty text")
        jump_host = _clean_ssh_value(ssh.get("jump_host"), "ssh.jump_host")
        connect_timeout = ssh.get("connect_timeout", DEFAULT_CONNECT_TIMEOUT)
        if type(connect_timeout) is not int or connect_timeout < 0:
            raise ValueError("ssh.connect_timeout must be a non-negative integer in seconds")
        config = cls(
            connect_timeout=connect_timeout,
            # Zmienne powłoki celowo nadpisują ustawienia zapisane w TOML.
            netbox_url=_clean_url(os.environ.get("NETBOX_URL") or netbox.get("url")),
            # Token może być zapisany w prywatnym config.toml. Zmienna środowiskowa
            # pozostaje opcjonalnym nadpisaniem, przydatnym np. w automatyzacji.
            api_token=os.environ.get("NETBOX_API_TOKEN") or netbox.get("api_token"),
            verify_ssl=_as_bool(
                os.environ.get("NETBOX_VERIFY_SSL", str(netbox.get("verify_ssl", True)))
            ),
            cache_path=cache_home / "devices.json",
            manual_path=data_home / "manual.json",
            jump_state_path=data_home / "jump-host-devices.json",
            config_path=config_path,
            device_roles=tuple(str(role) for role in sync.get("device_roles", [])),
            device_statuses=tuple(
                str(status) for status in sync.get("device_statuses", [])
            ),
            ignored_manufacturers=tuple(
                str(manufacturer)
                for manufacturer in sync.get("ignored_manufacturers", [])
            ),
            ignored_device_types=tuple(
                str(value) for value in sync.get("ignored_device_types", [])
            ),
            ignored_name_patterns=tuple(
                str(value) for value in sync.get("ignored_name_patterns", [])
            ),
            address_order=tuple(address_order),
            jump_host=jump_host,
            tree_layout=layout,
            tree_sort_by=sort_by,
            tree_unassigned_group=unassigned_group.strip(),
        )

        upgrade_config_file(config_path)
        return config

    def validate_sync(self) -> None:
        """Sprawdza sekrety wymagane dopiero podczas ręcznej synchronizacji."""
        missing = []
        if not self.netbox_url:
            missing.append("NETBOX_URL")
        if not self.api_token:
            missing.append("NetBox API token (netbox.api_token or NETBOX_API_TOKEN)")
        if missing:
            raise ValueError("Missing environment variables: " + ", ".join(missing))


def _clean_url(value: str | None) -> str | None:
    if not value:
        return None
    value = value.rstrip("/")
    # Klient sam dodaje /api/, więc akceptujemy URL podany również z tym sufiksem.
    if value.endswith("/api"):
        value = value[:-4]
    return value


def _as_bool(value: str) -> bool:
    return value.lower() not in {"0", "false", "no", "off"}


def _clean_ssh_value(value: Any, setting: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{setting} must be text")
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise ValueError(f"{setting} contains a control character")
    result = value.strip()
    if not result:
        return None
    if result.startswith("-") or any(character.isspace() for character in result):
        raise ValueError(
            f"{setting} must be a hostname, IP, or SSH alias without whitespace"
        )
    return result


def _read_config(path: Path) -> dict[str, Any]:
    """Czyta opcjonalny TOML; brak pliku jest prawidłową konfiguracją domyślną."""
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except FileNotFoundError:
        return {}
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ValueError(f"Cannot read {path}: {error}") from error
    return data
