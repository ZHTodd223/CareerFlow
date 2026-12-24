"""Embedding 索引身份登记与物理集合隔离。

不同模型（或不同服务地址）即使向量维度相同也不能默认处于同一向量空间。
这里把「逻辑集合名 + Embedding 身份指纹」绑定到一个物理 Chroma 集合：
- 首次使用且只有旧版同名集合时，把它登记给首次观察到的身份；
- 之后身份变化时使用独立命名集合，不覆盖、不删除旧集合；
- 状态查询只读登记文件与本地集合数量，不调用 Embedding、不联网。
"""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any

_REGISTRY_NAME = "vector_index.json"
_LOCK = threading.RLock()
LOGICAL_COLLECTIONS = ("knowledge", "preferences")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def normalize_base_url(value: str) -> str:
    return (value or "").strip().rstrip("/")


def identity_from_values(base_url: str, model_name: str) -> dict[str, str] | None:
    """由服务地址与模型名计算 Embedding 身份指纹；名称本身不作能力推断。"""
    model = (model_name or "").strip()
    if not model:
        return None
    base = normalize_base_url(base_url)
    digest = sha256(f"{base}\n{model}".encode("utf-8")).hexdigest()[:16]
    return {"fingerprint": digest, "base_url": base, "model": model}


def identity_from_embedding(embedding: object) -> dict[str, str] | None:
    """从真实 Embedding 客户端属性计算身份；无法确定的假/自定义对象返回 None。"""
    model = getattr(embedding, "model", None)
    if not isinstance(model, str) or not model.strip():
        model = getattr(embedding, "model_name", None)
    if not isinstance(model, str) or not model.strip():
        return None
    base = getattr(embedding, "openai_api_base", None)
    if not isinstance(base, str):
        base = getattr(embedding, "base_url", None)
    if not isinstance(base, str):
        base = ""
    return identity_from_values(base, model)


def registry_path(directory: Path | str) -> Path:
    return Path(directory) / _REGISTRY_NAME


def _empty_registry() -> dict[str, Any]:
    return {"version": 1, "bindings": {}, "identities": {}}


def _read_registry(directory: Path | str) -> dict[str, Any]:
    path = registry_path(directory)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _empty_registry()
    if not isinstance(raw, dict) or raw.get("version") != 1:
        return _empty_registry()
    bindings = raw.get("bindings")
    identities = raw.get("identities")
    if not isinstance(bindings, dict) or not isinstance(identities, dict):
        return _empty_registry()
    return {"version": 1, "bindings": bindings, "identities": identities}


def _write_registry(directory: Path | str, registry: dict[str, Any]) -> None:
    target_dir = Path(directory)
    target_dir.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        fd, tmp_name = tempfile.mkstemp(
            prefix="." + _REGISTRY_NAME + ".", suffix=".tmp", dir=str(target_dir)
        )
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(registry, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.replace(tmp_path, target_dir / _REGISTRY_NAME)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def _existing_collections(directory: Path | str) -> set[str]:
    """只读已有 Chroma 集合名；目录/数据库不存在时不创建。"""
    path = Path(directory)
    if not path.is_dir() or not (path / "chroma.sqlite3").is_file():
        return set()
    try:
        from chromadb import PersistentClient
        from chromadb.config import Settings as ChromaSettings

        client = PersistentClient(path=str(path), settings=ChromaSettings(anonymized_telemetry=False))
        return {item.name for item in client.list_collections()}
    except Exception:
        return set()


def _counts(directory: Path | str, names: set[str]) -> dict[str, int]:
    if not names:
        return {}
    path = Path(directory)
    if not path.is_dir() or not (path / "chroma.sqlite3").is_file():
        return {}
    try:
        from chromadb import PersistentClient
        from chromadb.config import Settings as ChromaSettings

        client = PersistentClient(path=str(path), settings=ChromaSettings(anonymized_telemetry=False))
        existing = {item.name for item in client.list_collections()}
        result: dict[str, int] = {}
        for name in sorted(names):
            if name in existing:
                result[name] = int(client.get_collection(name).count())
        return result
    except Exception:
        return {}


def _physical_name(logical: str, fingerprint: str) -> str:
    return f"{logical}__{fingerprint[:16]}"


def _bindings_for(registry: dict[str, Any], logical: str) -> dict[str, Any]:
    raw = registry.get("bindings", {}).get(logical)
    if not isinstance(raw, dict):
        raw = {}
        registry.setdefault("bindings", {})[logical] = raw
    cleaned: dict[str, Any] = {}
    for fingerprint, value in raw.items():
        if isinstance(fingerprint, str) and isinstance(value, dict) and isinstance(value.get("collection"), str):
            cleaned[fingerprint] = value
    if cleaned is not raw:
        registry["bindings"][logical] = cleaned
    return cleaned


def resolve_collection_name(name: str, embedding: object, directory: Path | str) -> str:
    """返回当前 Embedding 身份应读写的物理集合名（必要时登记新绑定）。"""
    identity = identity_from_embedding(embedding)
    if identity is None:
        return name  # 无法确定身份的对象（测试假 Embedding）保持原行为。
    fingerprint = identity["fingerprint"]
    with _LOCK:
        registry = _read_registry(directory)
        bindings = _bindings_for(registry, name)
        if fingerprint in bindings:
            if registry.get("identities", {}).get(fingerprint) != {
                "model": identity["model"],
                "base_url": identity["base_url"],
            }:
                registry.setdefault("identities", {})[fingerprint] = {
                    "model": identity["model"],
                    "base_url": identity["base_url"],
                }
                _write_registry(directory, registry)
            return bindings[fingerprint]["collection"]
        existing = _existing_collections(directory)
        bound_physical = {value["collection"] for value in bindings.values()}
        collection = name if name in existing and name not in bound_physical else _physical_name(name, fingerprint)
        bindings[fingerprint] = {"collection": collection, "bound_at": _utc_now()}
        registry.setdefault("identities", {})[fingerprint] = {
            "model": identity["model"],
            "base_url": identity["base_url"],
        }
        _write_registry(directory, registry)
        return collection


def seal_legacy_collections(directory: Path | str, identity: dict[str, str] | None) -> None:
    """在 Embedding 配置变更前，把尚未登记身份的旧同名集合绑定到旧身份。

    这样后续新身份会使用独立集合，不会把旧向量当成新模型的向量来读写；
    旧集合保持原样，不删除。
    """
    if identity is None or not identity.get("fingerprint"):
        return
    fingerprint = identity["fingerprint"]
    with _LOCK:
        registry = _read_registry(directory)
        existing = _existing_collections(directory)
        changed = False
        for logical in LOGICAL_COLLECTIONS:
            if logical not in existing:
                continue
            bindings = _bindings_for(registry, logical)
            if fingerprint in bindings:
                continue
            bound_physical = {value["collection"] for value in bindings.values()}
            if logical in bound_physical:
                continue
            bindings[fingerprint] = {"collection": logical, "bound_at": _utc_now()}
            changed = True
        if changed:
            registry.setdefault("identities", {})[fingerprint] = {
                "model": identity.get("model", ""),
                "base_url": identity.get("base_url", ""),
            }
            _write_registry(directory, registry)


def index_status(directory: Path | str, identity: dict[str, str] | None) -> dict[str, Any]:
    """只读当前向量索引状态：集合数量、当前身份是否命中、是否存在旧身份索引。"""
    with _LOCK:
        registry = _read_registry(directory)
    existing = _existing_collections(directory)
    all_bindings: dict[str, dict[str, Any]] = {}
    mapped_names: set[str] = set()
    for logical in LOGICAL_COLLECTIONS:
        bindings = _bindings_for({"bindings": registry.get("bindings", {})}, logical)
        all_bindings[logical] = bindings
        mapped_names.update(value["collection"] for value in bindings.values())
    counts = _counts(directory, existing | mapped_names)
    fingerprint = identity["fingerprint"] if identity else None
    current: dict[str, dict[str, Any]] = {}
    compatible_other = False
    legacy_unbound = False
    for logical in LOGICAL_COLLECTIONS:
        bindings = all_bindings[logical]
        binding = bindings.get(fingerprint) if fingerprint else None
        if binding is not None:
            collection = binding["collection"]
            other_names = {
                value["collection"]
                for other_fp, value in bindings.items()
                if other_fp != fingerprint
            }
            if sum(counts.get(name, 0) for name in other_names) > 0:
                compatible_other = True
            current[logical] = {
                "collection": collection,
                "vector_count": counts.get(collection, 0),
                "state": "ready" if counts.get(collection, 0) > 0 else "empty",
            }
            continue
        other_names = {value["collection"] for value in bindings.values()}
        other_count = sum(counts.get(name, 0) for name in other_names)
        if logical in existing and logical not in mapped_names:
            legacy_unbound = True
            current[logical] = {
                "collection": logical,
                "vector_count": counts.get(logical, 0),
                "state": "legacy_unverified",
            }
        else:
            if other_count > 0:
                compatible_other = True
            current[logical] = {
                "collection": None,
                "vector_count": 0,
                "state": "incompatible" if other_count > 0 else "missing",
            }
    knowledge_state = current["knowledge"]["state"]
    if identity is None:
        status = "unconfigured"
        message = "尚未完整配置 Embedding；知识库与长期记忆不可用。"
    elif knowledge_state == "ready":
        status = "ready"
        message = "向量知识库可用于当前 Embedding 身份。"
        if compatible_other:
            message += "旧身份索引保留但不会参与当前检索。"
    elif legacy_unbound:
        status = "legacy_unverified"
        message = "检测到尚未登记 Embedding 身份的旧索引；当前配置首次使用时会沿用该旧索引。如你曾更换过模型，请在设置页保存后使用独立索引并重建。"
    elif compatible_other:
        status = "incompatible"
        message = "现有向量由其他 Embedding 身份生成，不会与当前模型混用；将使用独立索引，请重新运行建库命令（旧索引保留）。"
    else:
        status = "not_indexed"
        message = "当前 Embedding 尚无知识库向量；可运行 `python main.py --index` 建立索引。"
    return {
        "status": status,
        "message": message,
        "identity": fingerprint,
        "model": identity["model"] if identity else "",
        "target": normalize_base_url(identity["base_url"]) if identity else "",
        "collections": current,
        "legacy_unverified": legacy_unbound,
        "incompatible_vectors_exist": compatible_other,
    }


__all__ = [
    "identity_from_values",
    "identity_from_embedding",
    "resolve_collection_name",
    "seal_legacy_collections",
    "index_status",
    "registry_path",
    "normalize_base_url",
]
