"""External Drive checkpoints through the existing Hub v2 leasing API."""
from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

import traodoi_hub_ctl as hub
import traodoi_sync as sync
import traodoi_sync_hub_v2 as v2
from traodoi_sync_apply import DocumentApply, plan_document_delta
from traodoi_sync_drive import (
    DriveSyncError,
    RcloneDriveStore,
    checked_local_path,
    file_fingerprint,
    validate_path_set,
)


class _StagedV2:
    def __init__(self, transport):
        self.transport = transport

    def call(self, payload):
        return self.transport.call({"protocol_version": v2.PROTOCOL_VERSION_V2, **payload})


def _status_file(home: Path, project_id: str) -> Path:
    return Path(home) / "sync_journals" / f"{hub._validate_project_id(project_id)}.json"


def _base_file(home: Path, project_id: str) -> Path:
    return Path(home) / "sync_applied" / f"{hub._validate_project_id(project_id)}.json"


def _read_file(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(result, dict):
            raise ValueError("Expected a JSON object")
        return result
    except (OSError, ValueError):
        raise sync.SyncError("invalid_local_journal", f"Không đọc được mốc cục bộ ở {path}.") from None


def _save_status(home, project_id, **state) -> dict:
    sync._atomic_write_json(_status_file(home, project_id), state)
    return state


def _finalize_local(home, project, target, manifest) -> None:
    published = project["published_checkpoint"]
    sync._atomic_write_json(
        _base_file(home, project["project_id"]),
        {"checkpoint_hash": published["checkpoint_hash"], "doc_files": manifest.get("doc_files", [])},
    )
    sync.set_local_project_entry(
        home, project["project_id"], target, last_revision=project["revision"],
        last_checkpoint_hash=published["checkpoint_hash"], pending_offline_handoff=False,
    )
    _save_status(home, project["project_id"], status="completed")


def _stores(home: Path, project: dict) -> tuple[RcloneDriveStore, RcloneDriveStore]:
    cfg = sync.load_machine_config(home).get("rclone")
    if not isinstance(cfg, dict):
        raise sync.SyncError(
            "drive_not_configured", "Cần chuẩn bị cấu hình rclone drive.file cục bộ trước khi đồng bộ.",
        )
    pid = project["project_id"]
    store = hub._validate_external_store(project["external_store"], pid)
    args = (
        Path(str(cfg.get("executable") or "")), Path(str(cfg.get("config") or "")),
        str(cfg.get("remote") or ""), store["folder_id"], pid,
    )
    return RcloneDriveStore(*args, prefix=store["object_prefix"]), RcloneDriveStore(
        *args, prefix=store["manifest_prefix"],
    )


def _workspace(target: Path, pid: str, name: str) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    # Use the target volume instead of the global app home.
    path = target.parent / ".traodoi-sync" / pid / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _emit(progress_cb, phase, message):
    if progress_cb is not None:
        progress_cb({"phase": phase, "message": message})


def _docs_source(home, project, root, selected, deletes, binary):
    project_id = project["project_id"]
    cfg = sync.load_machine_config(home)["projects"].get(project_id, {})
    if selected is None:
        selected = cfg.get("doc_allowlist")
    if not isinstance(selected, list):
        raise sync.SyncError("external_scope_required", "Chưa duyệt danh sách tệp của dự án Drive.")
    if deletes is None:
        deletes = cfg.get("doc_removed_paths", [])
    allow_binary = binary or cfg.get("doc_allow_binary") is True
    paths = validate_path_set(selected)
    remove_paths = set(validate_path_set(deletes))
    base = _read_file(_base_file(home, project_id))
    current = project.get("published_checkpoint") or {}
    base_hash = current.get("checkpoint_hash", "")
    if base_hash != base.get("checkpoint_hash", ""):
        raise sync.SyncError("local_base_mismatch", "Mốc cục bộ khác mốc công bố. Nhận lại đúng mốc trước khi gửi.")
    previous = {row["path"]: row for row in base.get("doc_files", [])}
    if previous.keys() - set(paths) != remove_paths:
        raise sync.SyncError(
            "unconfirmed_removal", "Tệp bỏ khỏi danh sách phải được chỉ rõ là xóa hoặc đổi tên.",
        )
    result = []
    for relative in paths:
        path = checked_local_path(root, relative)
        fingerprint = file_fingerprint(path)
        try:
            with path.open("r", encoding="utf-8") as stream:
                for line, content in enumerate(stream, 1):
                    hits = sync.scan_text_for_secrets(content)
                    if hits:
                        raise sync.SyncError(
                            "secret_detected_in_docs", f"Mẫu dữ liệu hạn chế ở {relative}:{line} ({hits[0][1]}).",
                        )
        except UnicodeDecodeError:
            if not allow_binary:
                raise sync.SyncError("binary_scope_required", f"Chưa duyệt nguồn nhị phân: {relative}")
        result.append((path, dict(fingerprint, path=relative)))
    return result, [previous[path] for path in sorted(remove_paths)], base_hash


def _send_metadata(
    home, transport, project, target, manifest, checkpoint, loc_store, workspace, threads, attachments,
    before_publish,
):
    pid, expected_rev = project["project_id"], project["revision"]
    stored = _StagedV2(transport)
    staging_id = None
    with tempfile.TemporaryDirectory(prefix="manifest-", dir=workspace) as temp:
        manifest_path = Path(temp) / "manifest.json"
        sync._atomic_write_json(manifest_path, manifest)
        fingerprint = file_fingerprint(manifest_path)
        verify_lease = lambda: v2.verify_publish_lease(transport, project_id=pid, expected_revision=expected_rev)
        received = loc_store.upload([(manifest_path, fingerprint)], workspace, check_writable=verify_lease)
        locator = loc_store.locator(fingerprint, received[fingerprint["sha256"]])
        if threads or attachments:
            staging_id = v2.new_nonce("st")
            stored.call({
                "op": "stage_begin", "project_id": pid, "staging_id": staging_id,
                "expected_revision": expected_rev,
                "expected_bytes": sum(item["size"] for item in (*threads, *attachments)),
            })
            for role, id_key, rows in (("thread", "thread_id", threads), ("attachment", "sha256", attachments)):
                for row in rows:
                    sync._upload_file_to_staging(
                        stored, project_id=pid, staging_id=staging_id, role=role,
                        item_id=row[id_key], file_path=row["path"],
                    )
        if before_publish is not None:
            before_publish(project, staging_id)
        verify_lease()
        nonce = v2.new_nonce("pub")
        _save_status(
            home, pid, status="publishing", nonce=nonce, target=str(target), staging_id=staging_id,
            manifest=manifest, manifest_sha256=locator["sha256"], recovery_path=str(workspace),
        )
        try:
            answer = v2.ext_publish_with_receipt(
                transport, project_id=pid, expected_revision=expected_rev,
                external_store=project["external_store"], manifest_locator=locator,
                checkpoint=checkpoint, publish_nonce=nonce, staging_id=staging_id,
                threads=manifest["threads"], attachments=manifest["attachments"],
            )
        except sync.SyncError as exc:
            if not exc.details.get("uncertain_delivery"):
                if staging_id:
                    try:
                        stored.call({"op": "stage_abort", "project_id": pid, "staging_id": staging_id})
                    except Exception:
                        pass
                _save_status(home, pid, status="completed")
            raise
    updated = transport.call({"op": "get_project", "project_id": pid})["project"]
    visible = updated.get("published_checkpoint") or {}
    if visible.get("manifest_sha256") != locator["sha256"] or visible.get("publish_nonce") != nonce:
        raise sync.SyncError("readback_mismatch", "Mốc Drive trên Hub khác kết quả vừa công bố.")
    if answer["project"]["revision"] != updated["revision"]:
        raise sync.SyncError("readback_mismatch", "Revision Hub đổi sau khi đã công bố.")
    _finalize_local(home, updated, target, manifest)
    return {"project": updated, "excluded_items": manifest["excluded_items"]}


def send_docs(
    home, transport, project, target, *, summary, selected_thread_ids, strict_thread_scan,
    allow_binary, max_file_bytes, doc_allowlist, doc_removed_paths, progress_cb, on_before_publish,
):
    pid = project["project_id"]
    if project["kind"] != "docs":
        raise sync.SyncError("invalid_project_kind", "Luồng tài liệu nhận dự án tài liệu.")
    with hub._exclusive_lock(Path(home) / "sync_journals" / f"{pid}.lock"):
        existing = _read_file(_status_file(home, pid))
        if existing.get("status") not in (None, "completed"):
            raise sync.SyncError("apply_pending", "Còn thao tác đồng bộ cần phục hồi trước khi gửi.")
        store, manifest_store = _stores(home, project)
        workspace = _workspace(target, pid, "outgoing")
        _emit(progress_cb, "Kiểm nguồn", "Đang kiểm phạm vi và tính hai checksum.")
        files, removals, base_hash = _docs_source(
            home, project, target, doc_allowlist, doc_removed_paths, allow_binary,
        )
        threads, attachments, open_items, excluded = sync.prepare_threads_for_sync(
            home, target, transport.machine_id, selected_thread_ids=selected_thread_ids,
            max_file_bytes=max_file_bytes, strict_scan=strict_thread_scan,
        )
        if strict_thread_scan and any(row.get("reason") == "thread_not_in_project" for row in excluded):
            raise sync.SyncError("thread_not_in_project", "Không chuyển hội thoại của dự án khác.")
        _emit(progress_cb, "Drive", "Đang đối soát và gửi các blob còn thiếu.")
        results = store.upload(
            files, workspace,
            check_writable=lambda: v2.verify_publish_lease(
                transport, project_id=pid, expected_revision=project["revision"],
            ),
        )
        for source, fingerprint in files:
            if file_fingerprint(source)["sha256"] != fingerprint["sha256"]:
                raise sync.SyncError("source_changed", f"Nguồn đổi giữa lúc bàn giao: {fingerprint['path']}")
        manifest = {
            "schema": 2, "project_id": pid, "kind": "docs", "base_checkpoint_hash": base_hash,
            "doc_files": [
                dict(store.locator(item, results[item["sha256"]]), path=item["path"])
                for _, item in files
            ],
            "removed_files": removals,
            "open_items": open_items, "excluded_items": excluded,
            "threads": [
                {key: row[key] for key in ("thread_id", "sha256", "size")} for row in threads
            ],
            "attachments": [
                {key: row[key] for key in ("sha256", "name", "size")} for row in attachments
            ],
        }
        old_digests = {row["sha256"] for row in removals}
        return _send_metadata(
            home, transport, project, target, manifest,
            {
                "base_checkpoint_hash": base_hash,
                "file_count": len(files), "total_bytes": sum(item["size"] for _, item in files),
                "deleted_count": len(removals),
                "renamed_count": len(old_digests & {item["sha256"] for _, item in files}),
                "verified_summary": {
                    "sha256": sum(row["verification"] == "sha256" for row in results.values()),
                    "md5_only": sum(row["verification"] == "md5" for row in results.values()),
                },
                "summary": summary, "open_items": open_items, "excluded_items": excluded,
            },
            manifest_store, workspace, threads, attachments, on_before_publish,
        )


def _fetch_manifest(store, checkpoint, workspace):
    locator = checkpoint["manifest_locator"]
    store.require_locator(locator)
    actual_hash = hub._canonical_checkpoint_hash(
        commit_sha=checkpoint["commit_sha"], tree_sha=checkpoint["tree_sha"],
        branch=checkpoint["branch"], manifest_sha256=locator["sha256"],
    )
    if actual_hash != checkpoint["checkpoint_hash"]:
        raise sync.SyncError("checkpoint_hash_mismatch", "Checkpoint Hub không khớp locator manifest.")
    mpath = store.download([locator], workspace / "manifest")[locator["sha256"]]
    manifest = _read_file(mpath)
    if manifest.get("schema") != 2:
        raise sync.SyncError("invalid_manifest", "Manifest Drive không dùng schema r4.4.")
    return manifest, mpath


def _fetch_history(transport, pid, checkpoint, manifest, workspace):
    stored = _StagedV2(transport)
    for role, group, key in (("thread", "threads", "thread_id"), ("attachment", "attachments", "sha256")):
        for row in manifest[group]:
            identifier = row[key]
            if role == "thread":
                hub._validate_thread_id(identifier)
            else:
                hub._validate_sha256(identifier)
            filename = identifier + ".jsonl" if role == "thread" else identifier
            sync._download_file_from_checkpoint(
                stored, project_id=pid, rev=checkpoint["rev"], checkpoint_hash=checkpoint["checkpoint_hash"],
                role=role, item_id=identifier, dest_path=workspace / group / filename,
                expected_sha256=row["sha256"],
            )


def _receive_finish(home, transport, project, state):
    pid = project["project_id"]
    target = Path(state["target"])
    work = Path(state["workspace"])
    if state["manifest"]["kind"] == "git":
        _finish_git(target, work, project)
    else:
        op = DocumentApply.load(target, work)
        op.apply()
    history_source = Path(state["history_source"]) if "history_source" in state else work / "history"
    history = sync.install_synced_history_readonly(home, pid, history_source, state["manifest"])
    _finalize_local(home, project, target, state["manifest"])
    return {
        "applied": True, "fresh_clone": state["fresh"], "project": project, "local_path": str(target),
        "history_dir": str(history), "open_items": state["manifest"].get("open_items", []),
        "offline_source_notice": "Đã dùng mốc công bố trên Drive. WIP chưa công bố vẫn nằm ở máy nguồn.",
    }


def receive_external(
    home, transport, pid, *, target_dir, workspace_root, on_before_claim,
    on_after_claim_before_apply, progress_cb,
):
    with hub._exclusive_lock(Path(home) / "sync_journals" / f"{pid}.lock"):
        existing = _read_file(_status_file(home, pid))
        if existing.get("status") not in (None, "completed"):
            raise sync.SyncError("apply_pending", "Còn thao tác đồng bộ chờ phục hồi.")
        response = v2.ext_get_checkpoint(transport, project_id=pid)
        project = response["project"]
        cp = project.get("published_checkpoint")
        if not project.get("sync_enabled") or project.get("protected_production") or not cp:
            raise sync.SyncError("not_receivable", "Dự án đã tắt, được bảo vệ hoặc chưa có checkpoint.")
        cfg = sync.load_machine_config(home)
        target = sync.get_local_project_path(home, pid)
        fresh = target is None
        if target is None:
            target = Path(target_dir) if target_dir else Path(workspace_root or cfg["workspace_root"]) / pid
        target = target.expanduser().absolute()
        base = _read_file(_base_file(home, pid))
        work = _workspace(target, pid, f"rev-{cp['rev']}-{cp['checkpoint_hash'][:16]}")
        store, manifest_store = _stores(home, project)
        _emit(progress_cb, "Drive", "Đang lấy manifest và kiểm tệp cần nhận.")
        manifest, source_manifest = _fetch_manifest(manifest_store, cp, work)
        if manifest.get("project_id") != pid or manifest.get("kind") != project["kind"]:
            raise sync.SyncError("invalid_manifest", "Manifest không thuộc dự án đã chọn.")
        base_hash = base.get("checkpoint_hash", "")
        if project["kind"] == "docs" and base_hash and base_hash != manifest.get("base_checkpoint_hash"):
            raise sync.SyncError("local_base_mismatch", "Mốc cục bộ khác mốc cha; chưa thể áp delta an toàn.")
        if project["kind"] == "git":
            _prepare_git(store, target, cp, project, manifest, work, fresh)
        else:
            for loc in manifest["doc_files"]:
                store.require_locator(loc)
            plan = plan_document_delta(
                target, base.get("doc_files", []), manifest["doc_files"],
                manifest["removed_files"] if base_hash else [],
            )
            blobs = store.download(plan.required_blobs.values(), work / "objects")
        history = work / "history"
        (history / "threads").mkdir(parents=True, exist_ok=True)
        (history / "attachments").mkdir(exist_ok=True)
        shutil.copy2(source_manifest, history / "manifest.json")
        _fetch_history(transport, pid, cp, manifest, history)
        if on_before_claim is not None:
            on_before_claim(project, work)
        document_apply = DocumentApply.prepare(target, work, plan, blobs) if project["kind"] == "docs" else None
        nonce = v2.new_nonce("clm")
        state = _save_status(
            home, pid, status="claiming", nonce=nonce, workspace=str(work), target=str(target),
            recovery_path=str(work), manifest=manifest, checkpoint_hash=cp["checkpoint_hash"], fresh=fresh,
        )
        try:
            reply = v2.ext_claim_with_receipt(
                transport, project_id=pid, expected_revision=project["revision"],
                expected_checkpoint_hash=cp["checkpoint_hash"], claim_nonce=nonce,
            )
        except sync.SyncError as exc:
            if not exc.details.get("uncertain_delivery"):
                if document_apply is not None:
                    # Local apply never started. Keep the verified downloads available for retry.
                    document_apply.journal_path.unlink(missing_ok=True)
                _save_status(home, pid, status="completed")
            raise
        claimed = reply["project"]
        _save_status(home, pid, **dict(state, status="applying"))
        if on_after_claim_before_apply is not None:
            on_after_claim_before_apply(claimed, target, work)
        _emit(progress_cb, "Áp dụng", "Đang áp delta vào cây tạm trên cùng ổ.")
        return _receive_finish(home, transport, claimed, state)


def recover(home, transport, pid, progress_cb=None):
    with hub._exclusive_lock(Path(home) / "sync_journals" / f"{pid}.lock"):
        state = _read_file(_status_file(home, pid))
        status = state.get("status")
        if status not in ("publishing", "claiming", "applying"):
            return {"recovered": False, "project_id": pid}
        receipt_op = "ext_publish" if status == "publishing" else "claim"
        result = v2.get_receipt(transport, project_id=pid, nonce=state["nonce"], receipt_op=receipt_op)
        current = result["project"]
        cp = current.get("published_checkpoint") or {}
        if not result["found"]:
            raise sync.SyncError(
                "receipt_missing", "Hub chưa xác nhận thao tác. Giữ vùng tạm và kiểm trạng thái trước khi gửi lại.",
            )
        if status == "publishing":
            if cp.get("manifest_sha256") != state["manifest_sha256"] or cp.get("publish_nonce") != state["nonce"]:
                raise sync.SyncError("readback_mismatch", "Biên nhận công bố không còn trùng mốc hiện tại.")
            _finalize_local(home, current, Path(state["target"]), state["manifest"])
            return {"recovered": True, "project": current}
        if cp.get("checkpoint_hash") != state["checkpoint_hash"] or current.get("active_host") != transport.machine_id:
            raise sync.SyncError("claim_changed", "Quyền hoặc checkpoint đã đổi. Giữ cây tạm để khôi phục.")
        if state["manifest"]["kind"] == "docs":
            op = DocumentApply.load(Path(state["target"]), Path(state["workspace"]))
            if op.journal["phase"] == "rolled_back":
                state = _prepare_rolled_back_retry(home, transport, current, state, op)
        _emit(progress_cb, "Phục hồi", "Đang áp dụng đúng mốc Hub đã cấp quyền.")
        return _receive_finish(home, transport, current, state)


def _prepare_rolled_back_retry(home, transport, project, state, previous):
    pid = project["project_id"]
    if not project.get("sync_enabled"):
        raise sync.SyncError("sync_disabled", "Đồng bộ đang tắt. Cây cũ đã được phục hồi.")
    if (project.get("last_claim") or {}).get("claim_nonce") != state["nonce"]:
        raise sync.SyncError("claim_changed", "Biên nhận cũ không còn là lượt nhận quyền hiện hành.")

    # The old apply journal and retained bytes survive until the new plan is fully verified.
    work = Path(tempfile.mkdtemp(prefix="retry-", dir=previous.workspace.parent))
    store, _ = _stores(home, project)
    for locator in previous.plan.required_blobs.values():
        store.require_locator(locator)
    blobs = store.download(previous.plan.required_blobs.values(), work / "objects")
    DocumentApply.prepare(previous.target, work, previous.plan, blobs)
    current = v2.ext_get_checkpoint(transport, project_id=pid)["project"]
    if current["revision"] != project["revision"]:
        raise sync.SyncError("claim_changed", "Revision đổi trong lúc chuẩn bị áp lại. Cây cũ vẫn nguyên trạng.")

    return _save_status(home, pid, **dict(
        state, status="applying", workspace=str(work), recovery_path=str(work),
        history_source=state.get("history_source", str(previous.workspace / "history")),
    ))


def send_git(
    home, transport, project, target, tmp_dir, *, branch, commit_sha, tree_sha, summary,
    threads, attachments, open_items, excluded, on_before_publish, progress_cb,
):
    pid = project["project_id"]
    with hub._exclusive_lock(Path(home) / "sync_journals" / f"{pid}.lock"):
        if _read_file(_status_file(home, pid)).get("status") not in (None, "completed"):
            raise sync.SyncError("apply_pending", "Còn giao dịch kiểm biên nhận trước khi gửi Git.")
        store, manifest_store = _stores(home, project)
        approved_origin = project.get("approved_origin") or ""
        ref = f"refs/heads/{branch}"
        remote_tip = ""
        if approved_origin:
            status = sync._run_git(target, ["ls-remote", "--exit-code", approved_origin, ref], check=False)
            if status.returncode == 0 and len(status.stdout.splitlines()) == 1:
                remote_tip = status.stdout.split("\t", 1)[0]
        base_hash = (project.get("published_checkpoint") or {}).get("checkpoint_hash", "")
        checkpoint = {
            "base_checkpoint_hash": base_hash, "branch": branch, "commit_sha": commit_sha,
            "tree_sha": tree_sha, "git_source": "remote", "summary": summary,
            "open_items": open_items, "excluded_items": excluded,
        }
        if remote_tip != commit_sha:
            _emit(progress_cb, "Đóng gói Git", "Đang chuẩn bị bundle hoàn chỉnh cho checkpoint Git.")
            bundle = tmp_dir / "repo.bundle"
            sync._run_git(target, ["bundle", "create", str(bundle), ref])
            sync._run_git(target, ["bundle", "verify", str(bundle)])
            fingerprint = file_fingerprint(bundle)
            observed = store.upload(
                [(bundle, fingerprint)], tmp_dir,
                check_writable=lambda: v2.verify_publish_lease(
                    transport, project_id=pid, expected_revision=project["revision"],
                ),
            )
            checkpoint["git_source"] = "external_bundle"
            checkpoint["git_bundle_locator"] = dict(
                store.locator(fingerprint, observed[fingerprint["sha256"]]), bundle_ref=ref,
            )
        manifest = {
            "schema": 2, "project_id": pid, "kind": "git", "base_checkpoint_hash": base_hash,
            "branch": branch, "commit_sha": commit_sha, "tree_sha": tree_sha,
            "git_source": checkpoint["git_source"], "git_bundle_locator": checkpoint.get("git_bundle_locator"),
            "open_items": open_items, "excluded_items": excluded,
            "threads": [{key: row[key] for key in ("thread_id", "sha256", "size")} for row in threads],
            "attachments": [{key: row[key] for key in ("sha256", "name", "size")} for row in attachments],
        }
        return _send_metadata(
            home, transport, project, target, manifest, checkpoint, manifest_store, tmp_dir,
            threads, attachments, on_before_publish,
        )


def _verify_git_target(target, checkpoint):
    wt = sync.inspect_working_tree(target)
    if not wt["clean"]:
        raise sync.SyncError("dirty_checkout", "Checkout Git có thay đổi cục bộ. Giữ nguyên bản làm việc.")
    commit, branch = checkpoint["commit_sha"], checkpoint["branch"]
    branch_head = sync._resolve_branch_sha(target, branch)
    for older in (wt["head_sha"], branch_head):
        if older and older != commit and not sync._is_ancestor(target, older, commit):
            raise sync.SyncError("diverged_checkout", "HEAD hoặc nhánh đích đã rẽ nhánh, từ chối ghi đè.")
    return branch_head


def _verify_git_identity(repo, checkpoint, ref):
    commit = sync._run_git(repo, ["rev-parse", "--verify", ref]).stdout.strip()
    tree = sync._run_git(repo, ["rev-parse", "--verify", f"{ref}^{{tree}}"]).stdout.strip()
    if commit != checkpoint["commit_sha"] or tree != checkpoint["tree_sha"]:
        raise sync.SyncError("git_checkpoint_mismatch", "Commit/tree tải được khác checkpoint.")
    sync._run_git(repo, ["fsck", "--connectivity-only", "--no-dangling", commit])


def _prepare_git(store, target, checkpoint, project, manifest, work, fresh):
    if any(manifest.get(k) != checkpoint.get(k) for k in (
        "branch", "commit_sha", "tree_sha", "git_source", "git_bundle_locator",
    )):
        raise sync.SyncError("git_checkpoint_mismatch", "Manifest Git khác locator tại Hub.")
    if checkpoint["git_source"] == "external_bundle":
        loc = checkpoint["git_bundle_locator"]
        store.require_locator(loc)
        source = str(store.download([loc], work / "bundle")[loc["sha256"]])
        ref = loc["bundle_ref"]
    else:
        source = project.get("approved_origin")
        if not source:
            raise sync.SyncError("missing_approved_origin", "Chưa có remote Git đã duyệt.")
        ref = f"refs/heads/{checkpoint['branch']}"

    prepared = work / "prepared-git"
    if fresh:
        if not sync._dir_is_empty_or_missing(target):
            raise sync.SyncError("target_dir_not_empty", "Thư mục Git nhận lần đầu đang có dữ liệu.")
        if not prepared.exists():
            sync._run_git(work, ["init", str(prepared)])
        repository = prepared
    else:
        if not sync.inspect_working_tree(target)["clean"]:
            raise sync.SyncError("dirty_checkout", "Checkout Git có thay đổi cục bộ. Giữ nguyên bản làm việc.")
        repository = target
    sync._run_git(repository, ["fetch", "--no-tags", source, ref])
    _verify_git_identity(repository, checkpoint, "FETCH_HEAD")
    if fresh:
        branch = checkpoint["branch"]
        if sync._resolve_branch_sha(repository, branch) is None:
            sync._run_git(repository, ["checkout", "-b", branch, checkpoint["commit_sha"]])
        _verify_git_identity(repository, checkpoint, "HEAD")
        origin = project.get("approved_origin")
        if origin and not sync._run_git(repository, ["remote", "get-url", "origin"], check=False).stdout.strip():
            sync._run_git(repository, ["remote", "add", "origin", origin])
    else:
        _verify_git_target(target, checkpoint)
    if project.get("approved_hook"):
        sync.verify_and_apply_approved_hook(repository, project["approved_hook"], apply_config=fresh)


def _finish_git(target, work, project):
    from traodoi_sync_apply import _move_without_replace

    checkpoint = project["published_checkpoint"]
    prepared = work / "prepared-git"
    commit, branch = checkpoint["commit_sha"], checkpoint["branch"]
    if prepared.is_dir():
        if not sync._dir_is_empty_or_missing(target):
            raise sync.SyncError("target_changed_before_apply", "Thư mục đích đã được dùng trong lúc nhận.")
        _verify_git_identity(prepared, checkpoint, "HEAD")
        if target.is_dir():
            target.rmdir()
        _move_without_replace(prepared, target)
    else:
        ref = _verify_git_target(target, checkpoint)
        if ref is None:
            sync._run_git(target, ["checkout", "-b", branch, commit])
        else:
            sync._run_git(target, ["checkout", branch])
            if ref != commit:
                sync._run_git(target, ["merge", "--ff-only", commit])
    _verify_git_identity(target, checkpoint, "HEAD")
    if project.get("approved_hook"):
        sync.verify_and_apply_approved_hook(target, project["approved_hook"], apply_config=True)
