"""Tests for the health command functionality."""

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from rich.console import Console

from meta_mcp.config.models import MetaMCPConfig
from meta_mcp.health.checker import HealthChecker, HealthStatus
from meta_mcp.health.dependency_checker import DependencyChecker


class _RecordingResponse:
    """A fake httpx response: always 200, with an optional JSON payload."""

    status_code = 200

    def __init__(self, json_payload: dict | None = None) -> None:
        self._json_payload = json_payload

    def json(self) -> dict:
        assert self._json_payload is not None, "no JSON payload configured"
        return self._json_payload


class _RecordingClient:
    """Fake httpx.AsyncClient that records GET URLs and returns 200 responses.

    Shared by the LM Studio probe tests: `check_lm_studio_connectivity`
    (ignores the body) and `get_available_models` (reads `.json()`) exercise
    the same async-context-manager + `.get()` shape, differing only in whether
    a JSON payload is needed.
    """

    def __init__(
        self, requested_urls: list[str], json_payload: dict | None = None
    ) -> None:
        self._requested_urls = requested_urls
        self._json_payload = json_payload

    async def __aenter__(self) -> "_RecordingClient":
        return self

    async def __aexit__(self, *args: object) -> bool:
        return False

    async def get(
        self, url: str, *args: object, **kwargs: object
    ) -> _RecordingResponse:
        self._requested_urls.append(url)
        return _RecordingResponse(self._json_payload)


@pytest.fixture
def health_checker():
    """Create health checker instance."""
    console = Console(file=open("/dev/null", "w"))  # Suppress output during tests
    return HealthChecker(console)


@pytest.fixture
def mock_config():
    """Create mock configuration."""
    return MetaMCPConfig()


class TestHealthChecker:
    """Test health checker functionality."""

    @pytest.mark.asyncio
    async def test_health_checker_initialization(self, health_checker):
        """Test health checker initializes correctly."""
        assert health_checker.results == []
        assert health_checker.dependency_checker is not None
        assert health_checker.docker_manager is not None
        assert health_checker.setup_manager is not None

    @pytest.mark.asyncio
    async def test_configuration_check_valid(self, health_checker):
        """Test configuration check with valid config."""
        with patch("meta_mcp.health.checker.load_config") as mock_load:
            mock_load.return_value = MetaMCPConfig()

            config = await health_checker._check_configuration("test-config.yaml")

            assert config is not None
            assert len(health_checker.results) == 1
            assert health_checker.results[0].name == "Configuration"
            assert health_checker.results[0].status == HealthStatus.PASS

    @pytest.mark.asyncio
    async def test_configuration_check_invalid(self, health_checker):
        """Test configuration check with invalid config."""
        with patch("meta_mcp.health.checker.load_config") as mock_load:
            mock_load.side_effect = Exception("Invalid config")

            config = await health_checker._check_configuration("bad-config.yaml")

            assert config is None
            assert len(health_checker.results) == 1
            assert health_checker.results[0].name == "Configuration"
            assert health_checker.results[0].status == HealthStatus.FAIL

    @pytest.mark.asyncio
    async def test_file_system_check(self, health_checker, mock_config):
        """Test file system check."""
        with patch("pathlib.Path.exists") as mock_exists:
            mock_exists.return_value = True

            await health_checker._check_file_system(mock_config, fix_issues=False)

            result = next(r for r in health_checker.results if r.name == "File System")
            assert result.status == HealthStatus.PASS

    @pytest.mark.asyncio
    async def test_docker_services_check(self, health_checker):
        """Test Docker services check."""
        health_checker.docker_manager.is_docker_available = AsyncMock(return_value=True)
        health_checker.docker_manager.check_compose_file = AsyncMock(
            return_value={"exists": True, "valid": True, "services": ["qdrant"]}
        )
        health_checker.docker_manager.check_services_status = AsyncMock(
            return_value={"qdrant": False}
        )

        await health_checker._check_docker_services(setup_docker=False, verbose=False)

        result = next(r for r in health_checker.results if r.name == "Docker Services")
        assert result.status == HealthStatus.FAIL
        assert "qdrant" in result.details["stopped_services"]

    @pytest.mark.asyncio
    async def test_dependency_check(self, health_checker, mock_config):
        """Test dependency check."""
        health_checker.dependency_checker.check_python_packages = AsyncMock(
            return_value=[]
        )

        await health_checker._check_dependencies(
            mock_config, download_models=False, verbose=False
        )

        result = next(
            r for r in health_checker.results if r.name == "Python Dependencies"
        )
        assert result.status == HealthStatus.PASS

    @pytest.mark.asyncio
    async def test_network_connectivity_check(self, health_checker, mock_config):
        """Test network connectivity check."""
        health_checker.dependency_checker.check_qdrant_connectivity = AsyncMock(
            return_value=True
        )

        await health_checker._check_network_connectivity(mock_config, verbose=False)

        result = next(
            r for r in health_checker.results if r.name == "Qdrant Connectivity"
        )
        assert result.status == HealthStatus.PASS

    @pytest.mark.asyncio
    async def test_json_output_generation(self, health_checker):
        """Test JSON output generation."""
        # Add some mock results
        from meta_mcp.health.checker import HealthResult

        health_checker.results = [
            HealthResult("Test", HealthStatus.PASS, "Test message"),
            HealthResult("Test2", HealthStatus.FAIL, "Test failure"),
        ]

        result = health_checker._generate_json_output()

        assert result["status"] == "fail"  # Has failures
        assert result["summary"]["total_checks"] == 2
        assert result["summary"]["passed"] == 1
        assert result["summary"]["failed"] == 1
        assert len(result["results"]) == 2

    @pytest.mark.asyncio
    async def test_summary_generation(self, health_checker):
        """Test summary generation."""
        from meta_mcp.health.checker import HealthResult

        health_checker.results = [
            HealthResult("Test1", HealthStatus.PASS, "Pass"),
            HealthResult("Test2", HealthStatus.FAIL, "Fail"),
            HealthResult("Test3", HealthStatus.WARN, "Warn"),
        ]

        summary = health_checker._generate_summary()

        assert summary["total_checks"] == 3
        assert summary["passed"] == 1
        assert summary["failed"] == 1
        assert summary["warnings"] == 1
        assert summary["issues_found"] == 2
        assert summary["overall_health"] == "issues_detected"

    @pytest.mark.asyncio
    async def test_run_health_check_integration(self, health_checker):
        """Test complete health check run."""
        # Mock all dependencies
        with (
            patch.object(
                health_checker, "_check_configuration", return_value=MetaMCPConfig()
            ),
            patch.object(health_checker, "_check_file_system"),
            patch.object(health_checker, "_check_docker_services"),
            patch.object(health_checker, "_check_dependencies"),
            patch.object(health_checker, "_check_network_connectivity"),
            patch.object(health_checker, "_check_models_and_services"),
        ):
            result = await health_checker.run_health_check(
                config_path=None,
                fix_issues=False,
                setup_docker=False,
                download_models=False,
                verbose=False,
                output_format="json",
            )

            assert "status" in result
            assert "summary" in result
            assert "results" in result


class TestExitCodeContract:
    """`main.py` reads `result["summary"]["issues_found"]` for BOTH output
    formats. Text mode used to return the summary dict directly (no
    "summary" wrapper), so the exit-code check always saw {}.get(...) == 0
    and `mcp-router health` exited 0 despite failures.
    """

    @pytest.mark.asyncio
    async def test_text_mode_result_contains_summary_issues_found(self, health_checker):
        from meta_mcp.health.checker import HealthResult

        health_checker.results = [
            HealthResult("Test", HealthStatus.FAIL, "boom"),
        ]

        result = health_checker._generate_output("text")

        assert "summary" in result
        assert result["summary"]["issues_found"] == 1

    @pytest.mark.asyncio
    async def test_json_mode_result_still_contains_summary_issues_found(
        self, health_checker
    ):
        from meta_mcp.health.checker import HealthResult

        health_checker.results = [
            HealthResult("Test", HealthStatus.FAIL, "boom"),
        ]

        result = health_checker._generate_output("json")

        assert "summary" in result
        assert result["summary"]["issues_found"] == 1

    @pytest.mark.asyncio
    async def test_text_mode_result_shape_matches_json_mode_summary_shape(
        self, health_checker
    ):
        """Both formats must expose the summary under the same key/shape."""
        from meta_mcp.health.checker import HealthResult

        health_checker.results = [
            HealthResult("Test", HealthStatus.PASS, "ok"),
        ]

        text_result = health_checker._generate_output("text")
        json_result = health_checker._generate_output("json")

        assert text_result["summary"] == json_result["summary"]


class TestFileSystemCheckLoggingFileGuard:
    """`config.logging.file` may be None (file logging disabled); the check
    must not crash on `Path(None)`.
    """

    @pytest.mark.asyncio
    async def test_file_system_check_handles_null_logging_file(
        self, health_checker, mock_config
    ):
        mock_config.logging.file = None

        with patch("pathlib.Path.exists", return_value=True):
            await health_checker._check_file_system(mock_config, fix_issues=False)

        result = next(r for r in health_checker.results if r.name == "File System")
        assert result.status == HealthStatus.PASS

    @pytest.mark.asyncio
    async def test_file_system_check_does_not_raise_with_null_logging_file(
        self, health_checker, mock_config
    ):
        mock_config.logging.file = None

        with patch("pathlib.Path.exists", return_value=False):
            # Must not raise TypeError from Path(None).
            await health_checker._check_file_system(mock_config, fix_issues=False)

        result = next(r for r in health_checker.results if r.name == "File System")
        assert result.status == HealthStatus.FAIL


class TestLMStudioEndpointNormalization:
    """`endpoint.rstrip("/v1")` strips a *character set*, mangling hosts
    (`:8081/v1` -> `:808`). The health probe must strip the literal
    `/v1` and `/v1/embeddings` suffixes instead, then always hit
    `{root}/v1/models`.
    """

    @pytest.mark.parametrize(
        "endpoint,expected_root",
        [
            ("http://host:8081/v1", "http://host:8081"),
            ("http://host:8081/v1/embeddings", "http://host:8081"),
            ("http://host:8081/v1/", "http://host:8081"),
            ("http://host:8081/v1/embeddings/", "http://host:8081"),
            ("http://host:8081", "http://host:8081"),
            ("http://localhost:1234/v1/embeddings", "http://localhost:1234"),
            ("http://localhost:1234", "http://localhost:1234"),
        ],
    )
    def test_normalize_base_url(self, endpoint, expected_root):
        assert DependencyChecker._normalize_base_url(endpoint) == expected_root

    def test_normalize_base_url_does_not_mangle_port(self):
        """Regression: the old `.rstrip("/v1")` turned `:8081` into `:808`."""
        result = DependencyChecker._normalize_base_url("http://host:8081/v1")
        assert result == "http://host:8081"
        assert "808" not in result or result.endswith(":8081")

    @pytest.mark.asyncio
    async def test_check_lm_studio_connectivity_hits_v1_models(self):
        checker = DependencyChecker()
        requested_urls: list[str] = []

        with patch("httpx.AsyncClient", return_value=_RecordingClient(requested_urls)):
            healthy = await checker.check_lm_studio_connectivity("http://host:8081/v1")

        assert healthy is True
        assert requested_urls == ["http://host:8081/v1/models"]

    @pytest.mark.asyncio
    async def test_get_available_models_hits_v1_models_with_embeddings_suffix(self):
        checker = DependencyChecker()
        requested_urls: list[str] = []

        with patch(
            "httpx.AsyncClient",
            return_value=_RecordingClient(
                requested_urls, json_payload={"data": [{"id": "some-model"}]}
            ),
        ):
            models = await checker.get_available_models(
                "http://host:8081/v1/embeddings"
            )

        assert requested_urls == ["http://host:8081/v1/models"]
        assert models == ["some-model"]


class TestFallbackModelCacheDetection:
    """sentence-transformers 4.x defers to huggingface_hub's own cache
    (empirically `~/.cache/huggingface/hub`, `models--<org>--<model>`
    layout) rather than `cache_dir/sentence-transformers/<model>`. The
    health check must look in both the configured cache_dir and the real
    library default so it stops reporting false "not cached".
    """

    @pytest.mark.asyncio
    async def test_finds_model_in_configured_cache_dir_legacy_layout(self, tmp_path):
        checker = DependencyChecker()
        model_dir = tmp_path / "sentence-transformers" / "all-MiniLM-L6-v2"
        model_dir.mkdir(parents=True)

        found = await checker.check_fallback_model("all-MiniLM-L6-v2", str(tmp_path))

        assert found is True

    @pytest.mark.asyncio
    async def test_finds_model_in_real_huggingface_hub_default_cache(
        self, tmp_path, monkeypatch
    ):
        fake_home = tmp_path / "home"
        hub_dir = fake_home / ".cache" / "huggingface" / "hub"
        (hub_dir / "models--sentence-transformers--all-MiniLM-L6-v2").mkdir(
            parents=True
        )

        monkeypatch.setattr(Path, "home", lambda: fake_home)
        monkeypatch.delenv("HF_HOME", raising=False)
        monkeypatch.delenv("HUGGINGFACE_HUB_CACHE", raising=False)
        monkeypatch.delenv("HF_HUB_CACHE", raising=False)
        monkeypatch.delenv("SENTENCE_TRANSFORMERS_HOME", raising=False)

        checker = DependencyChecker()
        empty_configured_cache = tmp_path / "configured-cache-empty"

        found = await checker.check_fallback_model(
            "all-MiniLM-L6-v2", str(empty_configured_cache)
        )

        assert found is True

    @pytest.mark.asyncio
    async def test_reports_not_cached_when_absent_everywhere(
        self, tmp_path, monkeypatch
    ):
        fake_home = tmp_path / "home-empty"

        monkeypatch.setattr(Path, "home", lambda: fake_home)
        monkeypatch.delenv("HF_HOME", raising=False)
        monkeypatch.delenv("HUGGINGFACE_HUB_CACHE", raising=False)
        monkeypatch.delenv("HF_HUB_CACHE", raising=False)
        monkeypatch.delenv("SENTENCE_TRANSFORMERS_HOME", raising=False)

        checker = DependencyChecker()

        found = await checker.check_fallback_model(
            "all-MiniLM-L6-v2", str(tmp_path / "configured-cache-empty")
        )

        assert found is False
