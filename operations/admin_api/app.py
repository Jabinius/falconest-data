from __future__ import annotations

import json
import mimetypes
import os
import shutil
import subprocess
import sys
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote

import pymysql
import oss2
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from starlette.middleware.trustedhost import TrustedHostMiddleware

from operations.admin_api import human_gold, real_crossdomain_gold
from pipeline.util import PROJECT_ROOT
from pipeline.protocol import OUTPUT_PROTOCOL_VERSION
from pipeline.capabilities import make_profile_id, registry_profiles, split_profile_id

from .services import (
    BENCHMARK_REPORTS,
    INPUT_ROOT,
    RUNS_ROOT,
    LocalJobRunner,
    disk_snapshot,
    execution_profile_catalog,
    framework_catalog,
    gpu_snapshot,
    historic_runs,
    read_json,
    safe_name,
    sha256_file,
)
from .store import LocalJobStore
from .protocol_compat import (
    UnsupportedOutputProtocol,
    parse_result_manifest,
)
from .console_summary import console_summary_payload
from .documents import document_catalog, read_document


ADMIN_ROOT = PROJECT_ROOT / "operations" / "data" / "admin"
STORE = LocalJobStore(ADMIN_ROOT / "admin.sqlite3")
RUNNER = LocalJobRunner(STORE)
ALLOWED_ORIGINS = {
    "http://127.0.0.1:3001",
    "http://localhost:3001",
}
ALLOWED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".tiff", ".tif"}
bearer = HTTPBearer(auto_error=False)


def env_flag(name: str) -> bool:
    return bool(os.getenv(name, "").strip())


def mysql_configured() -> bool:
    return all(
        env_flag(name)
        for name in (
            "FALCONEST_MYSQL_HOST",
            "FALCONEST_MYSQL_USER",
            "FALCONEST_MYSQL_PASSWORD",
            "FALCONEST_MYSQL_DATABASE",
        )
    )


def oss_configured() -> bool:
    return all(
        env_flag(name)
        for name in (
            "FALCONEST_OSS_ENDPOINT",
            "FALCONEST_OSS_BUCKET",
            "FALCONEST_OSS_ACCESS_KEY_ID",
            "FALCONEST_OSS_ACCESS_KEY_SECRET",
        )
    )


def oss_bucket(name: str):
    if not oss_configured():
        raise RuntimeError("OSS 尚未配置")
    token = os.getenv("FALCONEST_OSS_SECURITY_TOKEN", "").strip()
    if token:
        auth = oss2.StsAuth(
            os.environ["FALCONEST_OSS_ACCESS_KEY_ID"],
            os.environ["FALCONEST_OSS_ACCESS_KEY_SECRET"],
            token,
        )
    else:
        auth = oss2.Auth(
            os.environ["FALCONEST_OSS_ACCESS_KEY_ID"],
            os.environ["FALCONEST_OSS_ACCESS_KEY_SECRET"],
        )
    return oss2.Bucket(auth, os.environ["FALCONEST_OSS_ENDPOINT"], name)


def distributed_result_manifest(detail: dict[str, Any]) -> dict[str, Any]:
    bucket_name = str(detail.get("result_bucket") or "")
    key = str(detail.get("result_manifest_key") or "")
    if not bucket_name or not key:
        raise HTTPException(status_code=404, detail="分布式结果清单尚未发布")
    try:
        payload = oss_bucket(bucket_name).get_object(key).read(4 * 1024 * 1024 + 1)
        if len(payload) > 4 * 1024 * 1024:
            raise ValueError("Result manifest exceeds 4 MiB.")
        value = json.loads(payload.decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError("Result manifest must be an object.")
        return parse_result_manifest(
            value,
            key.removesuffix("/result-manifest.json"),
        )
    except HTTPException:
        raise
    except (OSError, ValueError, json.JSONDecodeError, oss2.exceptions.OssError) as exc:
        raise HTTPException(
            status_code=502,
            detail=f"无法读取或校验分布式结果清单：{exc}",
        ) from exc


def distributed_artifact_items(
    job_id: str, detail: dict[str, Any]
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    items: list[dict[str, Any]] = []
    input_key = str(detail.get("input_key") or "")
    input_bucket = str(detail.get("input_bucket") or "")
    if input_key and input_bucket:
        name = Path(input_key).name
        kind = artifact_kind(Path(name))
        items.append(
            {
                "name": name,
                "path": "__source__",
                "role": "source",
                "category": "source",
                "kind": kind,
                "mime_type": mimetypes.guess_type(name)[0]
                or "application/octet-stream",
                "size_bytes": detail.get("input_size_bytes"),
                "viewer_url": (
                    f"/viewer?job={quote(job_id, safe='')}&source=1&kind={kind}"
                ),
                "content_url": (
                    f"/api/v1/jobs/{quote(job_id, safe='')}/"
                    "distributed-artifacts/__source__"
                ),
            }
        )
    if not detail.get("result_manifest_key"):
        return items, None
    manifest = distributed_result_manifest(detail)
    for artifact in manifest.get("artifacts", []):
        if not isinstance(artifact, dict):
            continue
        role = str(artifact.get("role") or "")
        name = str(artifact.get("name") or Path(str(artifact.get("key"))).name)
        kind = artifact_kind(Path(name))
        items.append(
            {
                "name": name,
                "path": str(artifact.get("key") or ""),
                "role": role,
                "category": (
                    "validation"
                    if role == "validation"
                    else "support"
                    if role == "debug"
                    else "final"
                ),
                "kind": kind,
                "mime_type": artifact.get("media_type")
                or mimetypes.guess_type(name)[0]
                or "application/octet-stream",
                "size_bytes": artifact.get("size_bytes"),
                "sha256": artifact.get("sha256"),
                "viewer_url": (
                    f"/viewer?job={quote(job_id, safe='')}"
                    f"&artifact={quote(role, safe='')}&kind={kind}"
                ),
                "content_url": (
                    f"/api/v1/jobs/{quote(job_id, safe='')}/"
                    f"distributed-artifacts/{quote(role, safe='')}"
                ),
            }
        )
    return items, manifest.get("compatibility")


def mysql_connection() -> pymysql.Connection:
    if not mysql_configured():
        raise RuntimeError("MySQL 尚未配置")
    ssl: dict[str, Any] | None = None
    if os.getenv("FALCONEST_MYSQL_SSL_CA"):
        ssl = {"ca": os.environ["FALCONEST_MYSQL_SSL_CA"]}
    return pymysql.connect(
        host=os.environ["FALCONEST_MYSQL_HOST"],
        port=int(os.getenv("FALCONEST_MYSQL_PORT", "3306")),
        user=os.environ["FALCONEST_MYSQL_USER"],
        password=os.environ["FALCONEST_MYSQL_PASSWORD"],
        database=os.environ["FALCONEST_MYSQL_DATABASE"],
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=False,
        ssl=ssl,
        connect_timeout=5,
        read_timeout=10,
        write_timeout=10,
    )


def distributed_jobs(limit: int = 200) -> list[dict[str, Any]]:
    if not mysql_configured():
        return []
    with mysql_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id,input_key,framework,framework_version,mode,status,
                       progress_stage,progress_percent,page_total,page_done,
                       attempt_count,max_attempts,lease_owner,lease_expires_at,
                       result_bucket,result_manifest_key,error_code,error_message,
                       created_at,updated_at,finished_at
                FROM jobs ORDER BY created_at DESC LIMIT %s
                """,
                (limit,),
            )
            rows = cursor.fetchall()
    for row in rows:
        row["source"] = "distributed"
        row["file_name"] = Path(row.pop("input_key")).name
        for key, value in tuple(row.items()):
            if isinstance(value, datetime):
                row[key] = value.replace(tzinfo=UTC).isoformat()
            elif hasattr(value, "as_integer_ratio"):
                row[key] = float(value)
    return rows


def distributed_workers() -> list[dict[str, Any]]:
    if not mysql_configured():
        return []
    with mysql_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT worker_id,instance_id,hostname,worker_version,capabilities,
                       status,current_job_id,started_at,last_heartbeat_at,
                       last_heartbeat_at >= UTC_TIMESTAMP(6) - INTERVAL 10 MINUTE AS online
                FROM workers ORDER BY worker_id
                """
            )
            rows = cursor.fetchall()
    for row in rows:
        if isinstance(row.get("capabilities"), str):
            row["capabilities"] = json.loads(row["capabilities"])
        for key in ("started_at", "last_heartbeat_at"):
            if isinstance(row.get(key), datetime):
                row[key] = row[key].replace(tzinfo=UTC).isoformat()
        row["online"] = bool(row.get("online"))
    return rows


def enabled_execution_profile_ids() -> set[str] | None:
    """Read the website's publishable profile set for Worker scheduling."""

    if not mysql_configured():
        return None
    with mysql_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT profile_id FROM execution_profiles
                WHERE enabled=1 AND output_protocol_version=%s
                """,
                (OUTPUT_PROTOCOL_VERSION,),
            )
            return {str(row["profile_id"]) for row in cursor.fetchall()}


def local_job_payload(row: dict[str, Any]) -> dict[str, Any]:
    result = dict(row)
    result["source"] = "local"
    result["progress_percent"] = float(result.get("progress_percent") or 0)
    result["cancel_requested"] = bool(result.get("cancel_requested"))
    run_dir = Path(result["run_dir"]) if result.get("run_dir") else None
    if run_dir and run_dir.exists():
        run = read_json(run_dir / "run.json", {})
        document = read_json(run_dir / "document.json", {})
        result["elapsed_seconds"] = run.get("elapsed_seconds")
        result["page_total"] = document.get("source", {}).get("page_count")
        result["page_done"] = result["page_total"]
        result["validation"] = read_json(
            run_dir / "validation" / "report.json", {}
        )
        result["artifacts"] = [
            name
            for name in (
                "document.json",
                "document.md",
                "document.html",
                "document.docx",
                "validation/report.html",
            )
            if (run_dir / name).is_file()
        ]
    else:
        result["artifacts"] = []
    return result


def protocol_job_payload(row: dict[str, Any]) -> dict[str, Any]:
    """Add the protocol 3.0.1 nested view without breaking /api/v1 clients."""

    result = dict(row)
    result.setdefault("job_id", result.get("id"))
    result["progress"] = {
        "stage": result.get("progress_stage") or result.get("status"),
        "percent": float(result.get("progress_percent") or 0),
        "page_done": result.get("page_done"),
        "page_total": result.get("page_total"),
        "message": result.get("progress_message"),
    }
    result["profile"] = {
        "profile_id": result.get("profile_id")
        or (
            f"{result.get('framework')}-{result.get('framework_version')}-"
            f"{result.get('mode')}"
        ),
        "display_name": result.get("display_name"),
        "framework": result.get("framework"),
        "framework_version": result.get("framework_version"),
        "mode": result.get("mode"),
    }
    result["attempt"] = {
        "attempt_no": result.get("attempt_no") or result.get("attempt_count"),
        "worker_id": result.get("worker_id") or result.get("lease_owner"),
        "last_heartbeat_at": result.get("last_heartbeat_at"),
    }
    if result.get("result_manifest_key"):
        result["result"] = {
            "status": result.get("status"),
            "result_manifest_key": result.get("result_manifest_key"),
            "result_bucket": result.get("result_bucket"),
        }
    else:
        result.setdefault("result", None)
    result["error"] = (
        {"code": result.get("error_code"), "message": result.get("error_message")}
        if result.get("error_code") or result.get("error_message")
        else None
    )
    return result


def job_run_dir(job_id: str) -> Path | None:
    local = STORE.get(job_id)
    if local and local.get("run_dir"):
        candidate = Path(local["run_dir"]).resolve()
    else:
        candidate = (RUNS_ROOT / job_id).resolve()
    try:
        candidate.relative_to(RUNS_ROOT.resolve())
    except ValueError:
        return None
    return candidate if candidate.is_dir() else None


def job_source_path(job_id: str) -> tuple[Path, str] | None:
    local = STORE.get(job_id)
    if local:
        source = Path(local["source_path"]).resolve()
        filename = local["file_name"]
    else:
        run_dir = job_run_dir(job_id)
        if not run_dir:
            return None
        run = read_json(run_dir / "run.json", {})
        source_value = run.get("source")
        if not source_value:
            return None
        source = Path(source_value).resolve()
        filename = source.name
    allowed_roots = [
        INPUT_ROOT.resolve(),
        (PROJECT_ROOT / "pipeline" / "data" / "input").resolve(),
        (PROJECT_ROOT / "benchmarks" / "cases").resolve(),
    ]
    if not any(
        _is_relative_to(source, allowed_root) for allowed_root in allowed_roots
    ):
        return None
    return (source, filename) if source.is_file() else None


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def artifact_kind(path: Path) -> str:
    extension = path.suffix.lower()
    if extension == ".pdf":
        return "pdf"
    if extension in {".md", ".markdown"}:
        return "markdown"
    if extension in {".html", ".htm"}:
        return "html"
    if extension == ".json":
        return "json"
    if extension in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg"}:
        return "image"
    if extension in {
        ".txt",
        ".log",
        ".csv",
        ".tsv",
        ".yaml",
        ".yml",
        ".xml",
        ".tex",
    }:
        return "text"
    return "binary"


def artifact_category(relative_path: Path) -> str:
    first = relative_path.parts[0].lower()
    if first in {"raw", "logs"} or relative_path.name == "run.json":
        return "intermediate"
    if first == "validation":
        return "validation"
    if (
        first == "assets"
        and len(relative_path.parts) > 1
        and relative_path.parts[1].lower() == "vendor"
    ):
        return "support"
    return "final"


def artifact_entry(job_id: str, run_dir: Path, path: Path) -> dict[str, Any]:
    relative = path.relative_to(run_dir)
    relative_text = relative.as_posix()
    mime_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return {
        "name": path.name,
        "path": relative_text,
        "category": artifact_category(relative),
        "kind": artifact_kind(path),
        "mime_type": mime_type,
        "size_bytes": path.stat().st_size,
        "viewer_url": (
            f"/viewer?job={quote(job_id, safe='')}"
            f"&path={quote(relative_text, safe='')}"
            f"&kind={artifact_kind(path)}"
        ),
        "content_url": (
            f"/api/v1/artifacts/{quote(job_id, safe='')}/"
            f"{quote(relative_text, safe='/')}"
        ),
    }


def all_jobs() -> list[dict[str, Any]]:
    local = [local_job_payload(item) for item in STORE.list()]
    managed_run_ids = {item["id"] for item in local}
    history = [item for item in historic_runs() if item["id"] not in managed_run_ids]
    try:
        distributed = distributed_jobs()
    except Exception:
        distributed = []
    return sorted(
        [*local, *history, *distributed],
        key=lambda item: item.get("created_at") or "",
        reverse=True,
    )


def require_local_token(
    credentials: HTTPAuthorizationCredentials | None,
) -> None:
    expected = os.getenv("FALCONEST_ADMIN_TOKEN")
    if not expected:
        return
    if not credentials or credentials.credentials != expected:
        raise HTTPException(status_code=401, detail="管理令牌无效")


@asynccontextmanager
async def lifespan(_: FastAPI):
    RUNNER.start()
    yield
    RUNNER.stop()


app = FastAPI(
    title="Falconest Document Operations API",
    version="0.1.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted(ALLOWED_ORIGINS),
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Idempotency-Key"],
)
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=["127.0.0.1", "localhost", "testserver"],
)


@app.middleware("http")
async def reject_cross_origin_mutations(request: Request, call_next):
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        origin = request.headers.get("origin")
        if origin and origin not in ALLOWED_ORIGINS:
            return JSONResponse(
                status_code=403,
                content={"detail": "拒绝跨来源写操作"},
            )
    return await call_next(request)


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "mode": "local",
        "mysql_configured": mysql_configured(),
        "oss_configured": oss_configured(),
        "runner_alive": bool(RUNNER.thread and RUNNER.thread.is_alive()),
    }


@app.get("/api/v1/console/summary")
def console_summary() -> dict[str, Any]:
    """Return the bounded payload used by the four-module console."""

    worker_rows = workers().get("items", [])
    return console_summary_payload(
        all_jobs(),
        worker_rows if isinstance(worker_rows, list) else [],
        mysql=mysql_configured(),
        oss=oss_configured(),
        runner_alive=bool(RUNNER.thread and RUNNER.thread.is_alive()),
    )


@app.get("/api/v1/docs")
def docs() -> dict[str, Any]:
    return {"items": document_catalog()}


@app.get("/api/v1/docs/{document_id}")
def doc(document_id: str) -> dict[str, Any]:
    try:
        return read_document(document_id)
    except (KeyError, OSError, UnicodeError) as exc:
        raise HTTPException(status_code=404, detail="Unknown document") from exc


@app.get("/api/v1/console/reports/{report_id}")
def console_report(report_id: str) -> dict[str, Any]:
    """Read one bounded-by-allowlist report for a detail link."""

    if report_id != Path(report_id).name or not report_id.endswith(".json"):
        raise HTTPException(status_code=404, detail="Unknown report")
    path = (BENCHMARK_REPORTS / report_id).resolve()
    try:
        path.relative_to(BENCHMARK_REPORTS.resolve())
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Unknown report") from exc
    if not path.is_file() or "official" not in path.name:
        raise HTTPException(status_code=404, detail="Unknown report")
    payload = read_json(path)
    if not isinstance(payload, dict):
        raise HTTPException(status_code=404, detail="Unknown report")
    return payload


@app.get("/api/document-processing/jobs")
@app.get("/api/v1/jobs")
def list_jobs(
    status: str | None = None,
    source: str | None = None,
) -> dict[str, Any]:
    jobs = all_jobs()
    if status:
        jobs = [item for item in jobs if item.get("status") == status]
    if source:
        jobs = [item for item in jobs if item.get("source") == source]
    return {"items": jobs, "total": len(jobs)}


@app.post("/api/document-processing/jobs")
@app.post("/api/v1/jobs")
async def create_job(
    request: Request,
    file: Annotated[UploadFile, File()],
    framework: Annotated[str, Form()] = "mineru",
    version: Annotated[str | None, Form()] = None,
    mode: Annotated[str, Form()] = "hybrid-high",
    profile_id: Annotated[str | None, Form()] = None,
    source: Annotated[str, Form()] = "local",
    tenant_id: Annotated[str, Form()] = "local",
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer)
    ] = None,
) -> dict[str, Any]:
    require_local_token(credentials)
    selected_profile = None
    if profile_id:
        try:
            resolved_framework, resolved_version, resolved_mode = split_profile_id(profile_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        selected_profile = next(
            (item for item in registry_profiles() if item["profile_id"] == profile_id),
            None,
        )
        if selected_profile is None:
            raise HTTPException(status_code=422, detail="Unknown profile_id")
        framework, version, mode = resolved_framework, resolved_version, resolved_mode
    catalog = {item["name"]: item for item in framework_catalog()}
    if version is None and framework in catalog:
        version = str(catalog[framework]["current"])
    if framework not in catalog and selected_profile is None:
        raise HTTPException(status_code=422, detail="未知识别框架")
    if selected_profile is None and mode not in catalog[framework]["modes"]:
        raise HTTPException(status_code=422, detail="该框架不支持指定模式")
    if selected_profile is None and version:
        canonical_id = make_profile_id(framework, version, mode)
        selected_profile = next(
            (item for item in registry_profiles() if item["profile_id"] == canonical_id),
            None,
        )
        if selected_profile is None:
            raise HTTPException(status_code=422, detail="Unsupported execution profile")
    filename = safe_name(file.filename or "document.pdf")
    if Path(filename).suffix.lower() not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=415, detail="不支持的输入格式")
    if selected_profile is not None:
        input_type = Path(filename).suffix.lower().lstrip(".")
        accepted_types = {
            str(item).lower().lstrip(".")
            for item in selected_profile.get("input_types", [])
        }
        if input_type not in accepted_types:
            raise HTTPException(
                status_code=415,
                detail=f"Profile {profile_id} does not accept .{input_type} input",
            )
    request_key = request.headers.get("X-Idempotency-Key") or str(uuid.uuid4())
    temp_dir = ADMIN_ROOT / "uploads"
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp_path = temp_dir / f"{uuid.uuid4()}-{filename}"
    maximum = int(os.getenv("FALCONEST_MAX_UPLOAD_BYTES", str(2 * 1024**3)))
    size = 0
    try:
        with temp_path.open("wb") as target:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > maximum:
                    raise HTTPException(status_code=413, detail="上传文件超过大小限制")
                target.write(chunk)
        digest = sha256_file(temp_path)
        if source == "distributed":
            payload = create_distributed_job(
                temp_path=temp_path,
                filename=filename,
                sha256=digest,
                size=size,
                framework=framework,
                version=version,
                mode=mode,
                tenant_id=tenant_id,
                idempotency_key=request_key,
            )
            return {"created": payload.pop("created"), "job": payload}
        if source != "local":
            raise HTTPException(status_code=422, detail="source 必须是 local 或 distributed")
        INPUT_ROOT.mkdir(parents=True, exist_ok=True)
        final_path = INPUT_ROOT / f"{digest[:12]}-{filename}"
        if final_path.exists():
            temp_path.unlink()
        else:
            shutil.move(str(temp_path), final_path)
        job, created = STORE.create(
            source_path=final_path,
            file_name=filename,
            framework=framework,
            framework_version=version,
            mode=mode,
            idempotency_key=request_key,
        )
        return {"created": created, "job": protocol_job_payload(local_job_payload(job))}
    finally:
        if temp_path.exists():
            temp_path.unlink()


def create_distributed_job(
    *,
    temp_path: Path,
    filename: str,
    sha256: str,
    size: int,
    framework: str,
    version: str | None,
    mode: str,
    tenant_id: str,
    idempotency_key: str,
) -> dict[str, Any]:
    if not oss_configured() or not mysql_configured():
        raise HTTPException(status_code=503, detail="MySQL 或 OSS 尚未配置")
    job_id = str(uuid.uuid4())
    endpoint = os.environ["FALCONEST_OSS_ENDPOINT"]
    bucket_name = os.environ["FALCONEST_OSS_BUCKET"]
    token = os.getenv("FALCONEST_OSS_SECURITY_TOKEN")
    if token:
        auth = oss2.StsAuth(
            os.environ["FALCONEST_OSS_ACCESS_KEY_ID"],
            os.environ["FALCONEST_OSS_ACCESS_KEY_SECRET"],
            token,
        )
    else:
        auth = oss2.Auth(
            os.environ["FALCONEST_OSS_ACCESS_KEY_ID"],
            os.environ["FALCONEST_OSS_ACCESS_KEY_SECRET"],
        )
    bucket = oss2.Bucket(auth, endpoint, bucket_name)
    key = f"documents/{tenant_id}/{job_id}/input/source{Path(filename).suffix.lower()}"
    bucket.put_object_from_file(key, str(temp_path))
    head = bucket.head_object(key)
    if int(head.content_length) != size:
        raise HTTPException(status_code=502, detail="OSS HEAD 大小校验失败")
    with mysql_connection() as connection:
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT * FROM jobs
                    WHERE tenant_id=%s AND idempotency_key=%s
                    FOR UPDATE
                    """,
                    (tenant_id, idempotency_key),
                )
                existing = cursor.fetchone()
                if existing:
                    connection.commit()
                    existing["created"] = False
                    existing["source"] = "distributed"
                    return existing
                if version:
                    profile_id = f"{framework}-{version}-{mode}"
                    cursor.execute(
                        """
                        SELECT * FROM execution_profiles
                        WHERE profile_id=%s AND enabled=1
                          AND output_protocol_version=%s
                        """,
                        (profile_id, OUTPUT_PROTOCOL_VERSION),
                    )
                else:
                    cursor.execute(
                        """
                        SELECT * FROM execution_profiles
                        WHERE framework=%s AND mode=%s AND enabled=1
                          AND output_protocol_version=%s
                        ORDER BY revision DESC
                        LIMIT 1
                        """,
                        (framework, mode, OUTPUT_PROTOCOL_VERSION),
                    )
                profile = cursor.fetchone()
                if not profile:
                    raise HTTPException(
                        status_code=422,
                        detail="没有启用且兼容 3.0.1 的执行配置",
                    )
                profile_id = str(profile["profile_id"])
                resolved_version = str(profile["framework_version"])
                profile_snapshot = {
                    "profile_id": profile_id,
                    "revision": int(profile["revision"]),
                    "framework": str(profile["framework"]),
                    "framework_version": resolved_version,
                    "mode": str(profile["mode"]),
                    "output_protocol_version": OUTPUT_PROTOCOL_VERSION,
                }
                cursor.execute(
                    """
                    INSERT INTO jobs(
                      id,tenant_id,owner_id,owner_type,idempotency_key,
                      original_file_name,input_media_type,
                      profile_id,profile_revision,
                      input_bucket,input_key,input_etag,input_sha256,
                      input_size_bytes,framework,framework_version,mode,
                      output_protocol_version,execution_options,profile_snapshot,
                      status,progress_stage,priority
                    ) VALUES (
                      %s,%s,%s,'ACCOUNT',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                      %s,%s,%s,%s,%s,%s,'QUEUED','QUEUED',0
                    )
                    """,
                    (
                        job_id,
                        tenant_id,
                        tenant_id,
                        idempotency_key,
                        filename,
                        mimetypes.guess_type(filename)[0]
                        or "application/octet-stream",
                        profile_id,
                        int(profile["revision"]),
                        bucket_name,
                        key,
                        head.etag,
                        sha256,
                        size,
                        str(profile["framework"]),
                        resolved_version,
                        str(profile["mode"]),
                        OUTPUT_PROTOCOL_VERSION,
                        json.dumps({}),
                        json.dumps(profile_snapshot, ensure_ascii=False),
                    ),
                )
                cursor.execute(
                    """
                    INSERT INTO job_events(job_id,event_type,to_status,actor,detail)
                    VALUES (%s,'CREATED','QUEUED','admin-api',%s)
                    """,
                    (job_id, json.dumps({"input_key": key})),
                )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
    payload = {
        "id": job_id,
        "source": "distributed",
        "file_name": filename,
        "framework": framework,
        "framework_version": resolved_version,
        "mode": mode,
        "output_protocol_version": OUTPUT_PROTOCOL_VERSION,
        "status": "QUEUED",
        "progress_stage": "QUEUED",
        "progress_percent": 0,
        "created": True,
    }
    return protocol_job_payload(payload)


@app.get("/api/document-processing/jobs/{job_id}")
@app.get("/api/v1/jobs/{job_id}")
def job_detail(job_id: str) -> dict[str, Any]:
    local = STORE.get(job_id)
    if local:
        payload = local_job_payload(local)
        payload["events"] = STORE.events(job_id)
        return protocol_job_payload(payload)
    history = next((item for item in historic_runs() if item["id"] == job_id), None)
    if history:
        history["events"] = []
        return protocol_job_payload(history)
    if mysql_configured():
        with mysql_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT * FROM jobs WHERE id=%s", (job_id,))
                job = cursor.fetchone()
                if job:
                    cursor.execute(
                        "SELECT * FROM job_attempts WHERE job_id=%s ORDER BY attempt_no",
                        (job_id,),
                    )
                    job["attempts"] = cursor.fetchall()
                    cursor.execute(
                        "SELECT * FROM job_events WHERE job_id=%s ORDER BY id",
                        (job_id,),
                    )
                    job["events"] = cursor.fetchall()
                    job["source"] = "distributed"
                    return protocol_job_payload(job)
    raise HTTPException(status_code=404, detail="任务不存在")


@app.post("/api/document-processing/jobs/{job_id}/cancel")
@app.post("/api/v1/jobs/{job_id}/cancel")
def cancel_job(
    job_id: str,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer)
    ] = None,
) -> dict[str, Any]:
    require_local_token(credentials)
    local = STORE.cancel(job_id)
    if local:
        RUNNER.cancel(job_id)
        return local_job_payload(local)
    if not mysql_configured():
        raise HTTPException(status_code=404, detail="任务不存在")
    with mysql_connection() as connection:
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT status FROM jobs WHERE id=%s FOR UPDATE", (job_id,)
                )
                row = cursor.fetchone()
                if not row:
                    raise HTTPException(status_code=404, detail="任务不存在")
                if row["status"] not in {"SUCCEEDED", "FAILED_FINAL", "CANCELLED"}:
                    cursor.execute(
                        """
                        UPDATE jobs SET status='CANCELLED',finished_at=UTC_TIMESTAMP(6),
                          lease_owner=NULL,lease_token=NULL,lease_expires_at=NULL,
                          updated_at=UTC_TIMESTAMP(6),row_version=row_version+1 WHERE id=%s
                        """,
                        (job_id,),
                    )
                    cursor.execute(
                        """
                        INSERT INTO job_events(job_id,event_type,from_status,to_status,actor)
                        VALUES (%s,'CANCELLED',%s,'CANCELLED','admin-api')
                        """,
                        (job_id, row["status"]),
                    )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
    return job_detail(job_id)


@app.post("/api/document-processing/jobs/{job_id}/retry")
@app.post("/api/v1/jobs/{job_id}/retry")
def retry_job(
    job_id: str,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer)
    ] = None,
) -> dict[str, Any]:
    require_local_token(credentials)
    local = STORE.get(job_id)
    if local:
        if local["status"] not in {"FAILED", "CANCELLED", "NEEDS_REVIEW"}:
            raise HTTPException(status_code=409, detail="当前状态不能重试")
        job, created = STORE.create(
            source_path=Path(local["source_path"]),
            file_name=local["file_name"],
            framework=local["framework"],
            framework_version=local.get("framework_version"),
            mode=local["mode"],
            idempotency_key=f"retry:{job_id}:{uuid.uuid4()}",
            retry_of=job_id,
        )
        return {"created": created, "job": local_job_payload(job)}
    if not mysql_configured():
        raise HTTPException(status_code=404, detail="任务不存在")
    with mysql_connection() as connection:
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT * FROM jobs WHERE id=%s FOR UPDATE", (job_id,))
                source_job = cursor.fetchone()
                if not source_job:
                    raise HTTPException(status_code=404, detail="任务不存在")
                if source_job["status"] == "RETRY_WAIT":
                    cursor.execute(
                        """
                        UPDATE jobs SET available_at=UTC_TIMESTAMP(6),updated_at=UTC_TIMESTAMP(6),
                          row_version=row_version+1 WHERE id=%s
                        """,
                        (job_id,),
                    )
                    new_id = job_id
                elif source_job["status"] in {"FAILED_FINAL", "CANCELLED"}:
                    new_id = str(uuid.uuid4())
                    cursor.execute(
                        """
                        INSERT INTO jobs(
                          id,tenant_id,idempotency_key,input_bucket,input_key,input_version_id,
                          input_etag,input_sha256,input_size_bytes,framework,framework_version,
                          mode,status,priority,max_attempts
                        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'QUEUED',%s,%s)
                        """,
                        (
                            new_id,
                            source_job["tenant_id"],
                            f"retry:{job_id}:{uuid.uuid4()}",
                            source_job["input_bucket"],
                            source_job["input_key"],
                            source_job["input_version_id"],
                            source_job["input_etag"],
                            source_job["input_sha256"],
                            source_job["input_size_bytes"],
                            source_job["framework"],
                            source_job["framework_version"],
                            source_job["mode"],
                            source_job["priority"],
                            source_job["max_attempts"],
                        ),
                    )
                else:
                    raise HTTPException(status_code=409, detail="当前状态不能重试")
                cursor.execute(
                    """
                    INSERT INTO job_events(job_id,event_type,to_status,actor,detail)
                    VALUES (%s,'RETRIED','QUEUED','admin-api',%s)
                    """,
                    (new_id, json.dumps({"retry_of": job_id})),
                )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
    return {"created": new_id != job_id, "job": job_detail(new_id)}


@app.get("/api/document-processing/profiles")
@app.get("/api/v1/document-processing/profiles")
def document_processing_profiles(
    input_type: str | None = None,
    include_candidates: bool = False,
) -> dict[str, Any]:
    """Return the immutable profile catalog consumed by the upload UI.

    The endpoint intentionally exposes only manifest-derived capabilities and
    Worker heartbeat availability; it never exposes MySQL/OSS credentials.
    """

    try:
        workers = distributed_workers() if mysql_configured() else []
        enabled_profiles = enabled_execution_profile_ids()
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Worker capability registry unavailable: {type(exc).__name__}: {exc}",
        ) from exc
    items = execution_profile_catalog(
        input_type=input_type,
        worker_rows=workers,
        enabled_profile_ids=enabled_profiles,
    )
    if not include_candidates:
        items = [item for item in items if item.get("published") is True]
    recommended = next(
        (item["profile_id"] for item in items if item.get("recommended")),
        items[0]["profile_id"] if items else None,
    )
    return {
        "schema_version": "1.0",
        "output_protocol_version": OUTPUT_PROTOCOL_VERSION,
        "default_profile_id": recommended,
        "items": items,
        "total": len(items),
    }


@app.post("/api/v1/comparisons")
def create_comparison(
    run_ids: list[str],
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer)
    ] = None,
) -> dict[str, Any]:
    require_local_token(credentials)
    if len(run_ids) < 2 or len(run_ids) > 8:
        raise HTTPException(status_code=422, detail="请选择 2–8 个运行结果")
    run_dirs = []
    for run_id in run_ids:
        candidate = (RUNS_ROOT / run_id).resolve()
        try:
            candidate.relative_to(RUNS_ROOT.resolve())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="非法运行目录") from exc
        if not (candidate / "run.json").is_file():
            raise HTTPException(status_code=404, detail=f"运行结果不存在：{run_id}")
        run_dirs.append(candidate)
    report_dir = BENCHMARK_REPORTS / (
        datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-admin-comparison"
    )
    process = subprocess.run(
        [
            sys.executable,
            "-m",
            "pipeline.validation.compare",
            "--report-dir",
            str(report_dir),
            *[str(item) for item in run_dirs],
        ],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if process.returncode:
        raise HTTPException(
            status_code=422,
            detail=process.stderr.strip() or "对比报告生成失败",
        )
    return {
        "report_dir": str(report_dir.relative_to(PROJECT_ROOT)).replace("\\", "/"),
        "report": read_json(report_dir / "comparison.json", {}),
    }


@app.api_route(
    "/api/v1/docs/pdf-richtext-design",
    methods=["GET", "HEAD"],
)
def pdf_richtext_design_document() -> FileResponse:
    document = PROJECT_ROOT / "operations" / "docs" / "文档解析框架设计经验.html"
    if not document.is_file():
        raise HTTPException(status_code=404, detail="设计经验文档尚未生成")
    return FileResponse(document, media_type="text/html; charset=utf-8")


@app.api_route(
    "/api/v1/research/formula-reference-review",
    methods=["GET", "HEAD"],
)
@app.api_route(
    "/api/v1/research/formula-gold-review",
    methods=["GET", "HEAD"],
)
def formula_gold_review_document() -> FileResponse:
    document = (
        PROJECT_ROOT
        / "benchmarks"
        / "gold-candidates"
        / "formula-gold-review.html"
    )
    if not document.is_file():
        raise HTTPException(status_code=404, detail="公式 Gold 审阅页面尚未生成")
    return FileResponse(document, media_type="text/html; charset=utf-8")


@app.api_route(
    "/api/v1/research/resilient-v12-human-review",
    methods=["GET", "HEAD"],
)
def resilient_v12_human_review_document() -> FileResponse:
    document = (
        PROJECT_ROOT
        / "benchmarks"
        / "gold-candidates"
        / "resilient-v1.2-human-review-20260804"
        / "review.html"
    )
    if not document.is_file():
        raise HTTPException(status_code=404, detail="v1.2 人工审核页面尚未生成")
    return FileResponse(document, media_type="text/html; charset=utf-8")


@app.api_route(
    "/api/v1/research/composite-formula-blind-review",
    methods=["GET", "HEAD"],
)
def composite_formula_blind_review_document() -> FileResponse:
    document = (
        PROJECT_ROOT
        / "benchmarks"
        / "gold-candidates"
        / "composite-dev100-formula-blind-review-v1-20260804"
        / "review.html"
    )
    if not document.is_file():
        raise HTTPException(status_code=404, detail="13 项公式匿名审核页面尚未生成")
    return FileResponse(document, media_type="text/html; charset=utf-8")


@app.api_route(
    "/api/v1/research/region-reference-review",
    methods=["GET", "HEAD"],
)
@app.api_route(
    "/api/v1/research/region-gold-review",
    methods=["GET", "HEAD"],
)
def region_gold_review_document() -> FileResponse:
    document = (
        PROJECT_ROOT
        / "benchmarks"
        / "gold-candidates"
        / "region-gold-review.html"
    )
    if not document.is_file():
        raise HTTPException(status_code=404, detail="区域 Gold 审阅页面尚未生成")
    return FileResponse(document, media_type="text/html; charset=utf-8")


@app.api_route(
    "/api/v1/research/structure-reference-review",
    methods=["GET", "HEAD"],
)
@app.api_route(
    "/api/v1/research/structure-gold-review",
    methods=["GET", "HEAD"],
)
def structure_gold_review_document() -> FileResponse:
    document = (
        PROJECT_ROOT
        / "benchmarks"
        / "gold-candidates"
        / "structure-review-40-20260805.html"
    )
    if not document.is_file():
        raise HTTPException(status_code=404, detail="40 项结构 Gold 审阅页面尚未生成")
    return FileResponse(document, media_type="text/html; charset=utf-8")


@app.api_route(
    "/api/v1/research/image-semantics-reference-review",
    methods=["GET", "HEAD"],
)
@app.api_route(
    "/api/v1/research/image-semantics-gold-review",
    methods=["GET", "HEAD"],
)
def image_semantics_gold_review_document() -> FileResponse:
    document = (
        PROJECT_ROOT
        / "benchmarks"
        / "gold-candidates"
        / "image-semantics-review-20-20260804.html"
    )
    if not document.is_file():
        raise HTTPException(status_code=404, detail="图片语义 Gold 审阅页面尚未生成")
    return FileResponse(document, media_type="text/html; charset=utf-8")


@app.api_route(
    "/api/v1/research/reference-review-center",
    methods=["GET", "HEAD"],
)
@app.api_route(
    "/api/v1/research/human-gold-review-center",
    methods=["GET", "HEAD"],
)
def human_gold_review_center_document() -> FileResponse:
    document = (
        PROJECT_ROOT
        / "benchmarks"
        / "gold-candidates"
        / "human-gold-review-center-v1-20260806.html"
    )
    if not document.is_file():
        raise HTTPException(status_code=404, detail="Human Gold 审阅中心尚未生成")
    return FileResponse(document, media_type="text/html; charset=utf-8")


@app.get("/api/v1/research/human-gold-review-status")
def human_gold_review_submission_status() -> dict[str, Any]:
    return human_gold.submission_status()


@app.get("/api/v1/research/real-crossdomain-human-gold-status")
def real_crossdomain_human_gold_status() -> dict[str, Any]:
    return real_crossdomain_gold.status()


@app.post("/api/v1/research/real-crossdomain-human-gold-upload")
async def real_crossdomain_human_gold_upload(
    file: Annotated[UploadFile, File()],
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer)
    ] = None,
) -> dict[str, Any]:
    require_local_token(credentials)
    payload = await file.read(real_crossdomain_gold.MAX_REVIEW_BYTES + 1)
    try:
        stored = real_crossdomain_gold.store_submission(payload)
    except real_crossdomain_gold.ReviewValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {
        "accepted": True,
        "created": stored["created"],
        "lane": stored["lane"],
        "reviewer": stored["reviewer"],
        "items": stored["items"],
        "payload_sha256": stored["payload_sha256"],
        "manifest_sha256": stored["manifest_sha256"],
        "status": real_crossdomain_gold.status(),
        "claim_boundary": "Upload acceptance proves schema, queue hash, reviewer identity and full coverage only. It does not create Gold or a score.",
    }


@app.post("/api/v1/research/real-crossdomain-human-gold-compare")
def real_crossdomain_human_gold_compare(
    reviewer_a: Annotated[str, Form()],
    reviewer_b: Annotated[str, Form()],
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer)
    ] = None,
) -> dict[str, Any]:
    require_local_token(credentials)
    try:
        result = real_crossdomain_gold.compare_submissions(reviewer_a, reviewer_b)
    except real_crossdomain_gold.ReviewValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    base = f"/api/v1/research/real-crossdomain-human-gold-comparison/{result['comparison_id']}"
    return {
        **result,
        "agreement_url": f"{base}/agreement",
        "adjudication_url": f"{base}/adjudication" if not result["human_gold_created"] else None,
        "gold_url": f"{base}/gold" if result["human_gold_created"] else None,
        "claim_boundary": "Two complete distinct submissions are compared without model voting. Any disagreement remains non-scoreable until a distinct third human adjudicates.",
    }


@app.post("/api/v1/research/real-crossdomain-human-gold-adjudication-upload")
async def real_crossdomain_human_gold_adjudication_upload(
    comparison_id: Annotated[str, Form()],
    file: Annotated[UploadFile, File()],
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer)
    ] = None,
) -> dict[str, Any]:
    require_local_token(credentials)
    payload = await file.read(real_crossdomain_gold.MAX_REVIEW_BYTES + 1)
    try:
        result = real_crossdomain_gold.finalize_adjudication(comparison_id, payload)
    except real_crossdomain_gold.ReviewValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    gold = result["gold"]
    return {
        "accepted": True,
        "created": result["created"],
        "comparison_id": comparison_id,
        "status": gold.get("status"),
        "counts": gold.get("counts", {}),
        "human_verified": bool(gold.get("human_verified")),
        "score_eligible": bool(gold.get("score_eligible")),
        "gold_url": f"/api/v1/research/real-crossdomain-human-gold-comparison/{comparison_id}/gold",
        "claim_boundary": gold.get("claim_boundary", ""),
    }


@app.get("/api/v1/research/real-crossdomain-human-gold-comparison/{comparison_id}/{artifact}")
def real_crossdomain_human_gold_artifact(comparison_id: str, artifact: str) -> FileResponse:
    try:
        path = real_crossdomain_gold.artifact(comparison_id, artifact)
    except real_crossdomain_gold.ReviewValidationError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    media_type = "text/html; charset=utf-8" if artifact == "adjudication" else "application/json"
    return FileResponse(path, media_type=media_type)


@app.post("/api/v1/research/human-gold-review-upload")
async def human_gold_review_upload(
    lane: Annotated[str, Form()],
    file: Annotated[UploadFile, File()],
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer)
    ] = None,
) -> dict[str, Any]:
    require_local_token(credentials)
    payload = await file.read(human_gold.MAX_REVIEW_BYTES + 1)
    try:
        stored = human_gold.store_submission(lane, payload)
    except human_gold.ReviewValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {
        "accepted": True,
        "created": stored["created"],
        "lane": stored["lane"],
        "reviewer": stored["reviewer"],
        "items": stored["items"],
        "payload_sha256": stored["payload_sha256"],
        "manifest_sha256": stored["manifest_sha256"],
        "status": human_gold.submission_status(),
        "claim_boundary": "Upload acceptance proves schema, hash, reviewer identity, and full coverage only. It does not create Gold or a score.",
    }


@app.post("/api/v1/research/human-gold-review-compare")
def human_gold_review_compare(
    lane: Annotated[str, Form()],
    reviewer_a: Annotated[str, Form()],
    reviewer_b: Annotated[str, Form()],
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer)
    ] = None,
) -> dict[str, Any]:
    require_local_token(credentials)
    try:
        result = human_gold.compare_submissions(lane, reviewer_a, reviewer_b)
    except human_gold.ReviewValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    base = f"/api/v1/research/human-gold-comparison/{lane}/{result['comparison_id']}"
    return {
        **result,
        "agreement_url": f"{base}/agreement",
        "adjudication_url": f"{base}/adjudication" if not result["human_gold_created"] else None,
        "gold_url": f"{base}/gold" if result["human_gold_created"] else None,
        "claim_boundary": "Comparison uses only the two named, validated, complete human submissions. Any disagreement remains non-scoreable until a distinct third human adjudicates.",
    }


@app.post("/api/v1/research/human-gold-adjudication-upload")
async def human_gold_adjudication_upload(
    lane: Annotated[str, Form()],
    comparison_id: Annotated[str, Form()],
    file: Annotated[UploadFile, File()],
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer)
    ] = None,
) -> dict[str, Any]:
    require_local_token(credentials)
    payload = await file.read(human_gold.MAX_REVIEW_BYTES + 1)
    try:
        result = human_gold.finalize_adjudication(lane, comparison_id, payload)
    except human_gold.ReviewValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    gold = result["gold"]
    return {
        "accepted": True,
        "created": result["created"],
        "lane": lane,
        "comparison_id": comparison_id,
        "status": gold.get("status"),
        "counts": gold.get("counts", {}),
        "human_verified": bool(gold.get("human_verified")),
        "score_eligible": bool(gold.get("score_eligible")),
        "gold_url": f"/api/v1/research/human-gold-comparison/{lane}/{comparison_id}/gold",
        "claim_boundary": gold.get("claim_boundary", ""),
    }


@app.get("/api/v1/research/human-gold-comparison/{lane}/{comparison_id}/{artifact}")
def human_gold_comparison_artifact(
    lane: str,
    comparison_id: str,
    artifact: str,
) -> FileResponse:
    names = {
        "agreement": ("agreement-report.json", "application/json"),
        "adjudication": ("adjudication.html", "text/html; charset=utf-8"),
        "gold": ("human-gold.json", "application/json"),
    }
    if artifact not in names:
        raise HTTPException(status_code=404, detail="未知 Human Gold 产物")
    try:
        root = human_gold._comparison_directory(lane, comparison_id)
    except human_gold.ReviewValidationError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    filename, media_type = names[artifact]
    path = root / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Human Gold 产物尚未生成")
    return FileResponse(path, media_type=media_type)


@app.get("/api/v1/workers")
def workers() -> dict[str, Any]:
    gpu = gpu_snapshot()
    local = {
        "worker_id": "local-admin-runner",
        "instance_id": "local",
        "hostname": os.getenv("COMPUTERNAME", "localhost"),
        "worker_version": "0.1.0",
        "status": "ONLINE" if RUNNER.thread and RUNNER.thread.is_alive() else "OFFLINE",
        "online": bool(RUNNER.thread and RUNNER.thread.is_alive()),
        "current_job_id": next(
            iter(RUNNER.processes.keys()), None
        ),
        "capabilities": {
            "frameworks": [item["name"] for item in framework_catalog()],
            "gpu": gpu,
            "queue": "local-sqlite",
        },
        "last_heartbeat_at": datetime.now(UTC).isoformat(),
        "source": "local",
    }
    try:
        remote = distributed_workers()
    except Exception:
        remote = []
    return {"items": [local, *remote], "total": 1 + len(remote)}


@app.get("/api/document-processing/jobs/{job_id}/artifacts")
@app.get("/api/v1/jobs/{job_id}/artifacts")
def job_artifacts(
    job_id: str,
    offset: int = 0,
    limit: int = 500,
) -> dict[str, Any]:
    if offset < 0 or limit < 1 or limit > 1000:
        raise HTTPException(status_code=422, detail="非法分页参数")
    run_dir = job_run_dir(job_id)
    source = job_source_path(job_id)
    if not run_dir and not source:
        if mysql_configured():
            detail = job_detail(job_id)
            if detail.get("source") == "distributed":
                items, compatibility = distributed_artifact_items(job_id, detail)
                total = len(items)
                paged = items[offset : offset + limit]
                return {
                    "job_id": job_id,
                    "attempt_no": detail.get("attempt_no") or detail.get("attempt_count"),
                    "items": paged,
                    "total": total,
                    "offset": offset,
                    "limit": limit,
                    "truncated": offset + len(paged) < total,
                    "distributed_manifest": detail.get("result_manifest_key"),
                    "compatibility": compatibility,
                }
        raise HTTPException(status_code=404, detail="任务或运行目录不存在")

    items: list[dict[str, Any]] = []
    if source:
        source_path, filename = source
        source_kind = artifact_kind(source_path)
        items.append(
            {
                "name": filename,
                "path": "__source__",
                "category": "source",
                "kind": source_kind,
                "mime_type": mimetypes.guess_type(filename)[0]
                or "application/octet-stream",
                "size_bytes": source_path.stat().st_size,
                "viewer_url": (
                    f"/viewer?job={quote(job_id, safe='')}"
                    f"&source=1&kind={source_kind}"
                ),
                "content_url": (
                    f"/api/v1/jobs/{quote(job_id, safe='')}/source"
                ),
            }
        )
    if run_dir:
        category_order = {
            "intermediate": 0,
            "final": 1,
            "validation": 2,
            "support": 3,
        }
        files = sorted(
            (path for path in run_dir.rglob("*") if path.is_file()),
            key=lambda item: (
                category_order.get(
                    artifact_category(item.relative_to(run_dir)), 9
                ),
                len(item.relative_to(run_dir).parts),
                item.relative_to(run_dir).as_posix().lower(),
            ),
        )
        items.extend(artifact_entry(job_id, run_dir, path) for path in files)
    total = len(items)
    paged = items[offset : offset + limit]
    run_metadata = read_json(run_dir / "run.json", {}) if run_dir else {}
    return {
        "job_id": job_id,
        "attempt_no": run_metadata.get("attempt_no") if isinstance(run_metadata, dict) else None,
        "items": paged,
        "total": total,
        "offset": offset,
        "limit": limit,
        "truncated": offset + len(paged) < total,
    }


@app.api_route("/api/document-processing/jobs/{job_id}/source", methods=["GET", "HEAD"])
@app.api_route("/api/v1/jobs/{job_id}/source", methods=["GET", "HEAD"])
def job_source(job_id: str) -> FileResponse:
    resolved = job_source_path(job_id)
    if not resolved:
        raise HTTPException(status_code=404, detail="原文件不存在或不在允许目录")
    path, filename = resolved
    return FileResponse(
        path,
        filename=filename,
        media_type=mimetypes.guess_type(filename)[0],
        content_disposition_type="inline",
    )


@app.api_route(
    "/api/document-processing/jobs/{job_id}/distributed-artifacts/{role}",
    methods=["GET", "HEAD"],
)
@app.api_route(
    "/api/v1/jobs/{job_id}/distributed-artifacts/{role}",
    methods=["GET", "HEAD"],
)
def distributed_artifact(
    job_id: str,
    role: str,
    request: Request,
) -> Response:
    detail = job_detail(job_id)
    if detail.get("source") != "distributed":
        raise HTTPException(status_code=404, detail="不是分布式任务")
    if role == "__source__":
        bucket_name = str(detail.get("input_bucket") or "")
        key = str(detail.get("input_key") or "")
        name = Path(key).name
        media_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
    else:
        manifest = distributed_result_manifest(detail)
        artifact_value = next(
            (
                item
                for item in manifest.get("artifacts", [])
                if isinstance(item, dict) and item.get("role") == role
            ),
            None,
        )
        if not artifact_value:
            raise HTTPException(status_code=404, detail="结果角色不存在")
        bucket_name = str(detail.get("result_bucket") or "")
        key = str(artifact_value.get("key") or "")
        name = str(artifact_value.get("name") or Path(key).name)
        media_type = str(
            artifact_value.get("media_type")
            or mimetypes.guess_type(name)[0]
            or "application/octet-stream"
        )
    if not bucket_name or not key:
        raise HTTPException(status_code=404, detail="OSS 对象地址不完整")
    bucket = oss_bucket(bucket_name)
    try:
        head = bucket.head_object(key)
    except oss2.exceptions.OssError as exc:
        raise HTTPException(status_code=502, detail=f"OSS HEAD 失败：{exc}") from exc
    headers = {
        "Content-Length": str(head.content_length),
        "Content-Disposition": f'inline; filename="{safe_name(name)}"',
        "X-Content-Type-Options": "nosniff",
    }
    if request.method == "HEAD":
        return Response(status_code=200, media_type=media_type, headers=headers)
    try:
        stream = bucket.get_object(key)
    except oss2.exceptions.OssError as exc:
        raise HTTPException(status_code=502, detail=f"OSS GET 失败：{exc}") from exc

    def iterator():
        try:
            while True:
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                yield chunk
        finally:
            stream.close()

    return StreamingResponse(iterator(), media_type=media_type, headers=headers)


def _local_result_artifact(job_id: str, role: str) -> FileResponse:
    run_dir = job_run_dir(job_id)
    if not run_dir:
        raise HTTPException(status_code=404, detail="Result is not available")
    names = {
        "preview_html": ("document.html", "text/html; charset=utf-8"),
        "plain_text": ("document.txt", "text/plain; charset=utf-8"),
        "markdown": ("document.md", "text/markdown; charset=utf-8"),
        "structured": ("document.json", "application/json"),
        "validation": ("validation/report.json", "application/json"),
    }
    item = names.get(role)
    if item is None:
        raise HTTPException(status_code=404, detail="Result role is not available")
    path = run_dir / item[0]
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Result artifact is not available")
    return FileResponse(
        path,
        filename=path.name,
        media_type=item[1],
        content_disposition_type="inline",
    )


@app.get("/api/document-processing/jobs/{job_id}/preview")
def job_preview(job_id: str) -> Response:
    detail = job_detail(job_id)
    if detail.get("source") == "distributed":
        # Reuse the signed/streamed OSS path; credentials never leave the API.
        return distributed_artifact(
            job_id, "preview_html", Request({"type": "http", "method": "GET", "headers": []})
        )
    return _local_result_artifact(job_id, "preview_html")


@app.get("/api/document-processing/jobs/{job_id}/content/{kind}")
def job_content(job_id: str, kind: str) -> Response:
    role = {
        "plain-text": "plain_text",
        "markdown": "markdown",
        "structured": "structured",
        "validation": "validation",
    }.get(kind)
    if role is None:
        raise HTTPException(status_code=404, detail="Unknown content kind")
    detail = job_detail(job_id)
    if detail.get("source") == "distributed":
        return distributed_artifact(
            job_id, role, Request({"type": "http", "method": "GET", "headers": []})
        )
    return _local_result_artifact(job_id, role)


@app.api_route(
    "/api/v1/artifacts/{run_id}/{artifact_path:path}",
    methods=["GET", "HEAD"],
)
def artifact(run_id: str, artifact_path: str) -> FileResponse:
    run_dir = job_run_dir(run_id)
    if not run_dir:
        raise HTTPException(status_code=404, detail="运行目录不存在")
    target = (run_dir / artifact_path).resolve()
    try:
        target.relative_to(run_dir)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="非法产物路径") from exc
    if not target.is_file():
        raise HTTPException(status_code=404, detail="产物不存在")
    disposition = (
        "inline"
        if artifact_kind(target)
        in {"pdf", "html", "json", "markdown", "text", "image"}
        else "attachment"
    )
    return FileResponse(
        target,
        filename=target.name,
        content_disposition_type=disposition,
    )


# Research and human-review handlers remain available to offline scripts, but
# are deliberately not mounted on the production management API.  Keeping
# this boundary here avoids deleting historical review code or its evidence.
_REMOVED_ADMIN_PREFIXES = ("/api/v1/research/",)
app.router.routes[:] = [
    route
    for route in app.router.routes
    if not any(
        str(getattr(route, "path", "")).startswith(prefix)
        for prefix in _REMOVED_ADMIN_PREFIXES
    )
]


def main() -> None:
    import uvicorn

    uvicorn.run(
        "operations.admin_api.app:app",
        host="127.0.0.1",
        port=int(os.getenv("FALCONEST_ADMIN_PORT", "8790")),
        reload=False,
    )


if __name__ == "__main__":
    main()
