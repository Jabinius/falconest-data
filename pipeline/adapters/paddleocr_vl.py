from __future__ import annotations

import json
import subprocess
import uuid
from pathlib import Path
from typing import Any

from pipeline.adapters.base import ConversionResult, FrameworkAdapter
from pipeline.util import sha256_file


class PaddleOCRVLAdapter(FrameworkAdapter):
    def _image(self) -> str:
        image = str(self.manifest["runtime"]["image"])
        digest = str(self.manifest["runtime"].get("image_digest") or "")
        return f"{image.split('@', 1)[0]}@{digest}" if digest else image

    def _vllm_image(self) -> str:
        service = self.manifest.get("vllm_service", {})
        image = str(service.get("image") or "")
        digest = str(service.get("image_digest") or "")
        if not image:
            return ""
        return f"{image.split('@', 1)[0]}@{digest}" if digest else image

    def _vllm_container(self) -> str:
        return str(self.manifest.get("vllm_service", {}).get("container_name") or "")

    def doctor(self, mode: str | None = None) -> dict[str, Any]:
        if not self.command_exists("docker"):
            return {
                "framework": "paddleocr-vl",
                "version": self.version,
                "mode": mode or self.manifest.get("default_mode", "paddle-vl"),
                "ok": False,
                "offline": True,
                "missing": ["docker"],
                "detail": "Docker CLI is not installed.",
            }
        requested_mode = str(mode or self.manifest.get("default_mode", "paddle-vl"))
        server = subprocess.run(
            ["docker", "info", "--format", "{{json .ServerVersion}}"],
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            check=False,
        )
        if requested_mode in {"paddle-vl-vllm", "paddle-vl-vllm-cpu-layout"}:
            service_image = self._vllm_image()
            service_container = self._vllm_container()
            image = subprocess.run(
                ["docker", "image", "inspect", service_image, "--format", "{{json .Id}}"],
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                check=False,
            ) if service_image else subprocess.CompletedProcess([], 1, "", "vLLM service image is not configured")
            container = subprocess.run(
                ["docker", "inspect", service_container, "--format", "{{json .State.Running}}"],
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                check=False,
            ) if service_container else subprocess.CompletedProcess([], 1, "", "vLLM service container is not configured")
            missing = []
            if server.returncode:
                missing.append("docker-daemon")
            if image.returncode:
                missing.append(service_image or "vllm-service-image")
            running = container.returncode == 0 and container.stdout.strip().strip('"').lower() == "true"
            if not running:
                missing.append(service_container or "vllm-service-container")
            return {
                "framework": "paddleocr-vl",
                "version": self.version,
                "mode": requested_mode,
                "ok": not missing,
                "offline": True,
                "missing": missing,
                "image": self._image(),
                "service_image": service_image,
                "service_image_id": image.stdout.strip().strip('"') if image.returncode == 0 else None,
                "service_container": service_container,
                "service_running": running,
                "detail": (server.stderr or image.stderr or container.stderr).strip(),
            }
        image = subprocess.run(
            ["docker", "image", "inspect", self._image(), "--format", "{{json .Id}}"],
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            check=False,
        )
        missing = []
        if server.returncode:
            missing.append("docker-daemon")
        if image.returncode:
            missing.append(self._image())
        return {
            "framework": "paddleocr-vl",
            "version": self.version,
            "mode": requested_mode,
            "ok": not missing,
            "offline": True,
            "missing": missing,
            "image": self._image(),
            "image_id": image.stdout.strip().strip('"') if image.returncode == 0 else None,
            "detail": (server.stderr or image.stderr).strip(),
        }

    def convert(self, source: Path, raw_dir: Path, mode: str) -> ConversionResult:
        supported_modes = set(self.manifest.get("modes", ["paddle-vl"]))
        if mode not in supported_modes:
            raise ValueError(f"Unsupported PaddleOCR-VL mode: {mode}")
        health = self.doctor(mode=mode)
        if not health["ok"]:
            raise RuntimeError(f"PaddleOCR-VL doctor failed: {health['missing']}")
        raw_dir.mkdir(parents=True, exist_ok=True)
        source_mount = source.parent.resolve()
        output_mount = raw_dir.resolve()
        pipeline_version = str(
            self.manifest.get("pipeline_version", "v1.5")
        )
        model_name = str(
            self.manifest.get("vl_rec_model_name", "PaddleOCR-VL-1.5-0.9B")
        )
        model_dir = str(
            self.manifest.get(
                "vl_rec_model_dir",
                "/home/paddleocr/.paddlex/official_models/PaddleOCR-VL-1.5",
            )
        )
        mode_options = self.manifest.get("mode_options", {}).get(mode, {})
        runtime = self.manifest.get("runtime", {})
        network = str(mode_options.get("network", runtime.get("network", "none")))
        backend = str(mode_options.get("vl_rec_backend", "native"))
        device = str(mode_options.get("device", "gpu:0"))
        container_name = f"falconest-paddle-{uuid.uuid4().hex[:12]}"
        command = [
            "docker",
            "run",
            "--rm",
            "--name",
            container_name,
            "--gpus",
            "all",
            "--network",
            network,
            "-e",
            "PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True",
            "-v",
            f"{source_mount}:/input:ro",
            "-v",
            f"{output_mount}:/output",
        ]
        model_mount = self.manifest.get("model_mount")
        if isinstance(model_mount, dict):
            host_path = self.project_root / str(model_mount["host_path"])
            container_path = str(model_mount["container_path"])
            if not host_path.is_dir():
                raise RuntimeError(f"PaddleOCR-VL model mount is missing: {host_path}")
            command.extend(["-v", f"{host_path.resolve()}:{container_path}:ro"])
        save_overlay = self.manifest.get("save_overlay")
        if isinstance(save_overlay, dict):
            host_path = self.project_root / str(save_overlay["host_path"])
            container_path = str(save_overlay["container_path"])
            if not host_path.is_file():
                raise RuntimeError(
                    f"PaddleOCR-VL save overlay is missing: {host_path}"
                )
            expected_sha256 = save_overlay.get("sha256")
            if (
                isinstance(expected_sha256, str)
                and sha256_file(host_path) != expected_sha256
            ):
                raise RuntimeError(
                    f"PaddleOCR-VL save overlay integrity mismatch: {host_path}"
                )
            command.extend(
                ["-v", f"{host_path.resolve()}:{container_path}:ro"]
            )
        command.extend(
            [
            self._image(),
            "paddleocr",
            "doc_parser",
            "-i",
            f"/input/{source.name}",
            "--save_path",
            "/output",
            "--pipeline_version",
            pipeline_version,
            "--device",
            device,
            "--vl_rec_backend",
            backend,
            "--format_block_content",
            "true",
            "--merge_layout_blocks",
            "true",
            ]
        )
        if backend == "native":
            command.extend(
                [
                    "--vl_rec_model_name",
                    model_name,
                    "--vl_rec_model_dir",
                    model_dir,
                ]
            )
        else:
            server_url = mode_options.get("vl_rec_server_url")
            api_model_name = mode_options.get("vl_rec_api_model_name")
            if not server_url:
                raise RuntimeError(
                    f"PaddleOCR-VL mode {mode!r} requires vl_rec_server_url."
                )
            command.extend(["--vl_rec_server_url", str(server_url)])
            if api_model_name:
                command.extend(["--vl_rec_api_model_name", str(api_model_name)])
            max_concurrency = mode_options.get("vl_rec_max_concurrency")
            if max_concurrency is not None:
                command.extend(
                    ["--vl_rec_max_concurrency", str(int(max_concurrency))]
                )
        timeout_seconds = int(self.manifest.get("timeout_seconds", 21600))
        try:
            elapsed, _ = self._run(
                command,
                env=dict(__import__("os").environ),
                cwd=self.project_root,
                log_dir=raw_dir.parent / "logs",
                timeout=timeout_seconds,
            )
        except subprocess.TimeoutExpired as exc:
            subprocess.run(
                ["docker", "stop", "--timeout", "10", container_name],
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                check=False,
                timeout=30,
            )
            subprocess.run(
                ["docker", "rm", "--force", container_name],
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                check=False,
                timeout=30,
            )
            raise RuntimeError(
                f"PaddleOCR-VL exceeded the {timeout_seconds}s runtime budget."
            ) from exc
        page_results: list[tuple[int, Path, dict[str, Any]]] = []
        for candidate in raw_dir.rglob("*.json"):
            if candidate.name.startswith("_falconest_"):
                continue
            try:
                value = json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(value, dict) or not isinstance(
                value.get("parsing_res_list"), list
            ):
                continue
            page_index = value.get("page_index")
            page_results.append(
                (
                    int(page_index) if isinstance(page_index, int) else len(page_results),
                    candidate,
                    value,
                )
            )
        page_results.sort(key=lambda item: item[0])
        structured = None
        if page_results:
            structured = raw_dir / "_falconest_paddle_pages.json"
            structured.write_text(
                json.dumps(
                    {
                        "schema_version": "falconest-paddle-pages-1.0",
                        "paddleocr_vl_pages": [item[2] for item in page_results],
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
        markdown_candidates = [
            item
            for item in raw_dir.rglob("*.md")
            if not item.name.startswith("_falconest_")
        ]
        markdown = None
        if markdown_candidates:
            markdown_candidates.sort(key=lambda item: item.as_posix())
            markdown = raw_dir / "_falconest_paddle_pages.md"
            markdown.write_text(
                "\n\n---\n\n".join(
                    item.read_text(encoding="utf-8", errors="replace").strip()
                    for item in markdown_candidates
                )
                + "\n",
                encoding="utf-8",
            )
        if not markdown or not structured:
            raise RuntimeError(
                "PaddleOCR-VL exited without the required Markdown and JSON outputs."
            )
        return ConversionResult(raw_dir, markdown, structured, elapsed, command)
