"""Dependency checker for external services and packages."""

import asyncio
import importlib.util
import os
import shutil
from pathlib import Path
from typing import Any

import httpx

from ..utils.logging import get_logger


class DependencyChecker:
    """Checks dependencies and external service availability."""

    def __init__(self):
        self.logger = get_logger(__name__)

    @staticmethod
    def _normalize_base_url(endpoint: str) -> str:
        """Strip an OpenAI-style `/v1` or `/v1/embeddings` suffix.

        `endpoint.rstrip("/v1")` strips a *character set* (any of "/", "v",
        "1"), not the literal substring, mangling hosts like
        `http://host:8081/v1` into `http://host:808`. This strips exact
        suffixes instead, normalizing trailing slashes between each step so
        `.../v1/`, `.../v1/embeddings`, and `.../v1/embeddings/` all resolve
        to the same root.
        """
        base = endpoint.rstrip("/")
        base = base.removesuffix("/embeddings").rstrip("/")
        base = base.removesuffix("/v1").rstrip("/")
        return base

    async def check_python_packages(self) -> list[str]:
        """Check for required Python packages.

        Returns:
            List of missing package names.
        """
        required_packages = [
            "qdrant_client",
            "sentence_transformers",
            "httpx",
            "fastapi",
            "uvicorn",
            "pydantic",
            "typer",
            "rich",
            "yaml",
        ]

        missing_packages = []
        for package in required_packages:
            # Handle package name variations
            import_name = package
            if package == "yaml":
                import_name = "yaml"

            if importlib.util.find_spec(import_name) is None:
                missing_packages.append(package)

        return missing_packages

    async def check_command_available(self, command: str) -> bool:
        """Check if a command is available in the system PATH.

        Args:
            command: Command name to check.

        Returns:
            True if command is available.
        """
        return shutil.which(command) is not None

    async def check_lm_studio_connectivity(self, endpoint: str) -> bool:
        """Check LM Studio connectivity.

        Args:
            endpoint: LM Studio endpoint URL.

        Returns:
            True if LM Studio is responding.
        """
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                # Check if the base endpoint is responding
                base_url = self._normalize_base_url(endpoint)
                response = await client.get(f"{base_url}/v1/models")
                return response.status_code == 200
        except Exception as e:
            self.logger.debug(f"LM Studio connectivity check failed: {e}")
            return False

    async def check_qdrant_connectivity(self, host: str, port: int) -> bool:
        """Check Qdrant connectivity.

        Args:
            host: Qdrant host.
            port: Qdrant port.

        Returns:
            True if Qdrant is responding.
        """
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                # Qdrant doesn't have /health endpoint, use /collections instead
                response = await client.get(f"http://{host}:{port}/collections")
                return response.status_code == 200
        except Exception as e:
            self.logger.debug(f"Qdrant connectivity check failed: {e}")
            return False

    async def get_available_models(self, endpoint: str) -> list[str]:
        """Get list of available models from LM Studio.

        Args:
            endpoint: LM Studio endpoint URL.

        Returns:
            List of available model names.
        """
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                base_url = self._normalize_base_url(endpoint)
                response = await client.get(f"{base_url}/v1/models")

                if response.status_code == 200:
                    data = response.json()
                    return [model.get("id", "") for model in data.get("data", [])]
                return []
        except Exception as e:
            self.logger.debug(f"Failed to get available models: {e}")
            return []

    @staticmethod
    def _huggingface_repo_candidates(model_name: str) -> list[str]:
        """Repo-id candidates huggingface_hub may have cached this model under.

        Models with no namespace (e.g. "all-MiniLM-L6-v2") are resolved by
        sentence-transformers to the `sentence-transformers/` org unless the
        name is one of a handful of legacy bare model names; check both
        forms.
        """
        if "/" in model_name:
            return [model_name]
        return [model_name, f"sentence-transformers/{model_name}"]

    @staticmethod
    def _huggingface_default_cache_dirs() -> list[Path]:
        """Real default cache location(s) sentence-transformers 4.x uses.

        Verified empirically against sentence-transformers 4.1.0:
        `SentenceTransformer.__init__` only falls back to
        `os.getenv("SENTENCE_TRANSFORMERS_HOME")` when no explicit
        `cache_folder` is given (this service never passes one, see Task 4),
        then defers model loading to huggingface_hub, whose own default
        cache is `$HF_HOME/hub` (`~/.cache/huggingface/hub` unless
        `HF_HOME`/`HUGGINGFACE_HUB_CACHE`/`HF_HUB_CACHE` override it) using a
        `models--<org>--<name>` directory layout. The legacy
        `~/.cache/torch/sentence_transformers` path (used by
        sentence-transformers < 3.x, before it deferred to huggingface_hub)
        no longer exists on current installs but is checked defensively for
        older cached models.
        """
        dirs = []

        st_home = os.environ.get("SENTENCE_TRANSFORMERS_HOME")
        if st_home:
            dirs.append(Path(st_home))

        hub_cache = os.environ.get("HUGGINGFACE_HUB_CACHE") or os.environ.get(
            "HF_HUB_CACHE"
        )
        if hub_cache:
            dirs.append(Path(hub_cache))
        else:
            hf_home = os.environ.get(
                "HF_HOME", str(Path.home() / ".cache" / "huggingface")
            )
            dirs.append(Path(hf_home) / "hub")

        dirs.append(Path.home() / ".cache" / "torch" / "sentence_transformers")

        return dirs

    async def check_fallback_model(self, model_name: str, cache_dir: str) -> bool:
        """Check if fallback embedding model is available.

        Looks in both the app-configured `cache_dir` (the layout this
        codebase would use if it passed `cache_folder` explicitly) and the
        real default location(s) sentence-transformers 4.x actually caches
        to, since the embedding service currently loads the fallback model
        without passing `cache_dir` at all.

        Args:
            model_name: Model name to check.
            cache_dir: Configured cache directory path.

        Returns:
            True if model is cached locally.
        """
        try:
            cache_path = Path(cache_dir)
            if cache_path.exists():
                # Check for sentence-transformers model cache
                if (cache_path / "sentence-transformers" / model_name).exists():
                    return True

                # Also check for HuggingFace transformers cache
                if (cache_path / "transformers" / model_name).exists():
                    return True

            repo_candidates = self._huggingface_repo_candidates(model_name)
            for base_dir in self._huggingface_default_cache_dirs():
                if not base_dir.exists():
                    continue
                for repo_id in repo_candidates:
                    folder_name = "models--" + repo_id.replace("/", "--")
                    if (base_dir / folder_name).exists():
                        return True

            return False
        except Exception as e:
            self.logger.debug(f"Failed to check fallback model: {e}")
            return False

    async def test_embedding_generation(self, endpoint: str, model: str) -> bool:
        """Test embedding generation with LM Studio.

        Args:
            endpoint: LM Studio endpoint URL.
            model: Model name to test.

        Returns:
            True if embedding generation works.
        """
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    f"{endpoint.rstrip('/')}/embeddings",
                    json={
                        "input": "test embedding",
                        "model": model,
                    },
                )

                if response.status_code == 200:
                    data = response.json()
                    return "data" in data and len(data["data"]) > 0
                return False
        except Exception as e:
            self.logger.debug(f"Embedding generation test failed: {e}")
            return False

    async def test_completion_generation(self, endpoint: str, model: str) -> bool:
        """Test completion generation with LM Studio.

        Args:
            endpoint: LM Studio endpoint URL.
            model: Model name to test.

        Returns:
            True if completion generation works.
        """
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    f"{endpoint.rstrip('/')}/completions",
                    json={
                        "prompt": "Hello",
                        "model": model,
                        "max_tokens": 10,
                        "temperature": 0.1,
                    },
                )

                if response.status_code == 200:
                    data = response.json()
                    return "choices" in data and len(data["choices"]) > 0
                return False
        except Exception as e:
            self.logger.debug(f"Completion generation test failed: {e}")
            return False

    async def check_qdrant_collections(
        self, host: str, port: int, collections: list[str]
    ) -> dict[str, bool]:
        """Check if Qdrant collections exist.

        Args:
            host: Qdrant host.
            port: Qdrant port.
            collections: List of collection names to check.

        Returns:
            Dict mapping collection names to existence status.
        """
        results = {}

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(f"http://{host}:{port}/collections")

                if response.status_code == 200:
                    data = response.json()
                    existing_collections = {
                        collection["name"]
                        for collection in data.get("result", {}).get("collections", [])
                    }

                    for collection in collections:
                        results[collection] = collection in existing_collections
                else:
                    # If we can't get collections, assume none exist
                    results = dict.fromkeys(collections, False)

        except Exception as e:
            self.logger.debug(f"Failed to check Qdrant collections: {e}")
            results = dict.fromkeys(collections, False)

        return results

    async def check_network_ports(self, host: str, ports: list[int]) -> dict[int, bool]:
        """Check if network ports are open.

        Args:
            host: Host to check.
            ports: List of ports to check.

        Returns:
            Dict mapping ports to availability status.
        """
        results = {}

        for port in ports:
            try:
                # Create connection with short timeout
                _, writer = await asyncio.wait_for(
                    asyncio.open_connection(host, port), timeout=5.0
                )
                writer.close()
                await writer.wait_closed()
                results[port] = True
            except Exception:
                results[port] = False

        return results

    async def verify_docker_health(
        self, service_names: list[str]
    ) -> dict[str, dict[str, Any]]:
        """Verify Docker service health.

        Args:
            service_names: List of Docker service names to check.

        Returns:
            Dict mapping service names to health status.
        """
        results = {}

        for service in service_names:
            try:
                # Run docker-compose ps for the specific service
                process = await asyncio.create_subprocess_exec(
                    "docker-compose",
                    "ps",
                    "-q",
                    service,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, _ = await process.communicate()

                if process.returncode == 0 and stdout.strip():
                    container_id = stdout.decode().strip()

                    # Check container health
                    inspect_process = await asyncio.create_subprocess_exec(
                        "docker",
                        "inspect",
                        "--format={{.State.Health.Status}}",
                        container_id,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                    )
                    health_stdout, _ = await inspect_process.communicate()

                    if inspect_process.returncode == 0:
                        health_status = health_stdout.decode().strip()
                        results[service] = {
                            "running": True,
                            "healthy": health_status == "healthy",
                            "health_status": health_status,
                            "container_id": container_id,
                        }
                    else:
                        results[service] = {
                            "running": True,
                            "healthy": None,  # Health check not configured
                            "health_status": "unknown",
                            "container_id": container_id,
                        }
                else:
                    results[service] = {
                        "running": False,
                        "healthy": False,
                        "health_status": "not_running",
                        "container_id": None,
                    }

            except Exception as e:
                self.logger.debug(f"Failed to check Docker service {service}: {e}")
                results[service] = {
                    "running": False,
                    "healthy": False,
                    "health_status": "error",
                    "container_id": None,
                    "error": str(e),
                }

        return results
