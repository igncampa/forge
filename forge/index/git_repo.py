from __future__ import annotations

import hashlib
import shutil
import subprocess
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from forge.config import get_settings
from forge.db.models import CodeFile, CodeSymbol, Repo
from forge.index.symbols import extract_symbols, iter_source_files, language_for
from forge.services.audit import record_audit


class RepoError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass
class IndexSummary:
    repo_id: str
    name: str
    files: int
    symbols: int
    sha: str | None
    status: str
    error: str | None = None


def _repo_name_from_url(url: str) -> str:
    p = Path(url.rstrip("/"))
    name = p.name
    if name.endswith(".git"):
        name = name[:-4]
    if not name:
        name = "repo"
    # sanitize
    return "".join(c if c.isalnum() or c in "-_" else "-" for c in name)[:80]


def _is_local_path(url: str) -> bool:
    if url.startswith("file://"):
        return True
    if url.startswith("/") or url.startswith("./") or url.startswith("../"):
        return True
    # Windows-ish paths not expected on our host
    parsed = urlparse(url)
    return parsed.scheme in {"", "file"} and not parsed.netloc


def _resolve_local(url: str) -> Path:
    if url.startswith("file://"):
        return Path(url[7:]).expanduser().resolve()
    return Path(url).expanduser().resolve()


def _run_git(args: list[str], *, cwd: Path | None = None) -> str:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError as e:
        raise RepoError("git_missing", "git binary not found on PATH") from e
    if proc.returncode != 0:
        raise RepoError("git_error", proc.stderr.strip() or proc.stdout.strip() or "git failed")
    return proc.stdout.strip()


async def add_repo(
    session: AsyncSession,
    project_id: str,
    url: str,
    *,
    branch: str = "main",
    name: str | None = None,
    actor: str = "system",
) -> Repo:
    settings = get_settings()
    settings.ensure_dirs()
    repo_name = name or _repo_name_from_url(url)
    local_path = settings.repos_dir / project_id / repo_name

    existing = (
        await session.execute(
            select(Repo).where(Repo.project_id == project_id, Repo.name == repo_name)
        )
    ).scalar_one_or_none()
    if existing:
        existing.url = url
        existing.branch = branch
        existing.local_path = str(local_path)
        repo = existing
    else:
        repo = Repo(
            id=uuid.uuid4(),
            project_id=project_id,
            name=repo_name,
            url=url,
            branch=branch,
            local_path=str(local_path),
            status="pending",
        )
        session.add(repo)

    await session.flush()
    await record_audit(
        session,
        project_id=project_id,
        action="repo.add",
        actor=actor,
        data={"repo_id": str(repo.id), "url": url, "name": repo_name},
    )
    await session.commit()
    return repo


async def list_repos(session: AsyncSession, project_id: str) -> list[Repo]:
    return list(
        (
            await session.execute(
                select(Repo).where(Repo.project_id == project_id).order_by(Repo.name)
            )
        )
        .scalars()
        .all()
    )


async def get_repo(session: AsyncSession, project_id: str, repo_id: uuid.UUID) -> Repo | None:
    return (
        await session.execute(
            select(Repo).where(Repo.project_id == project_id, Repo.id == repo_id)
        )
    ).scalar_one_or_none()


async def sync_repo(
    session: AsyncSession,
    project_id: str,
    repo_id: uuid.UUID,
    *,
    actor: str = "system",
) -> IndexSummary:
    repo = await get_repo(session, project_id, repo_id)
    if repo is None:
        raise RepoError("not_found", f"Repo {repo_id} not found")

    repo.status = "indexing"
    repo.error = None
    await session.commit()

    try:
        local = Path(repo.local_path)
        _materialize_repo(repo.url, repo.branch, local)
        sha = _safe_sha(local)
        files, symbols = await _index_tree(session, repo, local)
        repo.file_count = files
        repo.symbol_count = symbols
        repo.last_indexed_sha = sha
        repo.last_indexed_at = datetime.now(timezone.utc)
        repo.status = "ready"
        repo.error = None
        await record_audit(
            session,
            project_id=project_id,
            action="repo.indexed",
            actor=actor,
            data={"repo_id": str(repo.id), "files": files, "symbols": symbols, "sha": sha},
        )
        await session.commit()
        return IndexSummary(
            repo_id=str(repo.id),
            name=repo.name,
            files=files,
            symbols=symbols,
            sha=sha,
            status=repo.status,
        )
    except Exception as e:
        repo.status = "error"
        repo.error = str(e)
        await session.commit()
        return IndexSummary(
            repo_id=str(repo.id),
            name=repo.name,
            files=0,
            symbols=0,
            sha=None,
            status="error",
            error=str(e),
        )


async def sync_all_repos(session: AsyncSession, project_id: str, *, actor: str = "system") -> list[IndexSummary]:
    repos = await list_repos(session, project_id)
    results = []
    for repo in repos:
        results.append(await sync_repo(session, project_id, repo.id, actor=actor))
    return results


def _materialize_repo(url: str, branch: str, local: Path) -> None:
    if _is_local_path(url):
        src = _resolve_local(url)
        if not src.exists():
            raise RepoError("not_found", f"Local path not found: {src}")
        if local.exists():
            shutil.rmtree(local)
        local.parent.mkdir(parents=True, exist_ok=True)
        # copy tree; if it's a git repo, copy as-is
        shutil.copytree(
            src,
            local,
            ignore=shutil.ignore_patterns(
                ".venv", "venv", "node_modules", "__pycache__", ".git", "target", "dist"
            ),
            dirs_exist_ok=False,
        )
        # keep .git if present for sha — re-copy without ignore for .git only if exists
        if (src / ".git").exists() and not (local / ".git").exists():
            try:
                shutil.copytree(src / ".git", local / ".git")
            except Exception:
                pass
        return

    local.parent.mkdir(parents=True, exist_ok=True)
    if local.exists() and (local / ".git").exists():
        _run_git(["fetch", "origin"], cwd=local)
        try:
            _run_git(["checkout", branch], cwd=local)
        except RepoError:
            _run_git(["checkout", "-B", branch], cwd=local)
        try:
            _run_git(["pull", "--ff-only", "origin", branch], cwd=local)
        except RepoError:
            # shallow clones / no upstream — ignore
            pass
        return

    if local.exists():
        shutil.rmtree(local)
    _run_git(
        ["clone", "--depth", "50", "--branch", branch, url, str(local)],
    )


def _safe_sha(local: Path) -> str | None:
    if not (local / ".git").exists():
        return None
    try:
        return _run_git(["rev-parse", "HEAD"], cwd=local)
    except RepoError:
        return None


async def _index_tree(session: AsyncSession, repo: Repo, local: Path) -> tuple[int, int]:
    # wipe prior index for repo
    await session.execute(delete(CodeSymbol).where(CodeSymbol.repo_id == repo.id))
    await session.execute(delete(CodeFile).where(CodeFile.repo_id == repo.id))
    await session.flush()

    file_count = 0
    symbol_count = 0
    for path in iter_source_files(local):
        rel = str(path.relative_to(local)).replace("\\", "/")
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        # skip likely binary
        if b"\x00" in raw[:1024]:
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            try:
                text = raw.decode("latin-1")
            except Exception:
                continue

        lang = language_for(path)
        sha = hashlib.sha256(raw).hexdigest()
        cf = CodeFile(
            id=uuid.uuid4(),
            repo_id=repo.id,
            project_id=repo.project_id,
            path=rel,
            language=lang,
            size=len(raw),
            sha=sha,
            indexed_at=datetime.now(timezone.utc),
        )
        session.add(cf)
        await session.flush()
        file_count += 1

        for sym in extract_symbols(path, text, lang):
            session.add(
                CodeSymbol(
                    id=uuid.uuid4(),
                    repo_id=repo.id,
                    project_id=repo.project_id,
                    file_id=cf.id,
                    name=sym.name,
                    kind=sym.kind,
                    start_line=sym.start_line,
                    end_line=sym.end_line,
                    signature=sym.signature,
                )
            )
            symbol_count += 1

    await session.flush()
    return file_count, symbol_count
