"""Workspace and cross-file Data Quality behavior through the Inspector routes."""

import io

import pytest


def upload(client, *files):
    return client.post(
        "/inspector", data={"fileTypeSelector": "auto", "file": [(io.BytesIO(body), name) for name, body in files]},
        content_type="multipart/form-data",
    )


def workspace(client):
    return client.get("/workspace/summary").get_json()["files"]


def data_quality(client, **fields):
    return client.post("/data-quality?return_type=json", data=fields).get_json()


def duplicity(result):
    return result["Duplicity scores"]["Overall duplicity of the dataset"]


def test_single_file_checks_follow_the_active_file_across_uploads(client):
    assert upload(client, ("same.csv", b"x,y\n1,2\n1,2\n")).status_code == 302
    first = workspace(client)[0]
    selected = {"completeness": "yes", "duplicity": "yes", "outliers": "yes"}
    original = data_quality(client, **selected)
    assert set(original) == {"Completeness", "Duplicity", "Outliers"}
    assert duplicity(original["Duplicity"]) == .5

    assert upload(client, ("same.csv", b"x,y\n1,2\n3,4\n")).status_code == 302
    _, second = workspace(client)
    assert first["id"] != second["id"]
    assert duplicity(data_quality(client, **selected)["Duplicity"]) == 0
    assert client.post("/inspector", data={"active_file_id": first["id"]}).status_code == 302
    reopened = data_quality(client, **selected)
    assert reopened["Completeness"]["Completeness scores"] == original["Completeness"]["Completeness scores"]
    assert reopened["Outliers"]["Outlier scores"] == original["Outliers"]["Outlier scores"]
    assert duplicity(reopened["Duplicity"]) == .5


def test_mixed_upload_overview_and_session_scoped_removal(client, app):
    assert upload(client, ("a.csv", b"x,flag\n1,true\n2,false\n"), ("b.json", b'[{"x": 5, "flag": true}]')).status_code == 302
    first, second = workspace(client)
    assert [(row["name"], row["records"], row["numerical"], row["categorical"]) for row in (first, second)] == [
        ("a.csv", 2, 1, 1), ("b.json", 1, 1, 1),
    ]
    foreign = app.test_client()
    assert foreign.post(f"/workspace/files/{first['id']}/remove").status_code == 404
    assert client.post(f"/workspace/files/{first['id']}/remove").status_code == 302
    assert [row["id"] for row in workspace(client)] == [second["id"]]
    assert client.get("/retrieve-uploaded-file").data == b'[{"x": 5, "flag": true}]'
    assert client.post(f"/workspace/files/{second['id']}/remove").status_code == 302
    assert workspace(client) == []


@pytest.mark.parametrize("mode, expected", [("independent", 0), ("stacked", .25)])
def test_cross_file_data_quality_and_other_checks_use_different_scopes(client, mode, expected):
    assert upload(client, ("a.csv", b"x,y\n1,2\n2,3\n"), ("b.csv", b"x,y\n1,2\n8,9\n")).status_code == 302
    first, second = workspace(client)
    result = data_quality(client, **{
        "completeness": "yes", "duplicity": "yes", "outliers": "yes",
        "row level completeness": "yes", "required columns for row level completeness": "x",
        "collection_scope": "all", "collection_file_order": [second["id"], first["id"]], "collection_mode": mode,
    })
    assert result["Row-Level Completeness"]["Row-Level Completeness (%)"] == 100
    assert "Duplicity" not in result
    collection = result["Cross-file Data Quality"]
    assert [row["id"] for row in collection["selection"]] == [second["id"], first["id"]]
    assert all(set(dataset["metrics"]) == {"completeness", "duplicity", "outliers"} for dataset in collection["datasets"])
    assert all(duplicity(dataset["metrics"]["duplicity"]) == expected for dataset in collection["datasets"])


def test_invalid_or_stale_selection_does_not_use_active_file(client):
    upload(client, ("a.csv", b"x\n1\n"), ("b.csv", b"x\n2\n"))
    first, _ = workspace(client)
    for fields in (
        {"collection_scope": "selected", "collection_file_id": "unknown"},
        {"collection_scope": "all", "collection_file_order": first["id"]},
    ):
        result = data_quality(client, duplicity="yes", **fields)
        assert "Error" in result["Cross-file Data Quality"]
        assert "Duplicity" not in result


def test_globus_directory_import_shares_the_inventory_without_local_reads(client, app, monkeypatch, tmp_path):
    import os
    import time
    from aidrin.compute.remote import remote_metric_runner
    from web.routes.globus import globus_bp
    from worker.tasks import prune_upload_folder

    if globus_bp.name not in app.blueprints:
        app.register_blueprint(globus_bp)

    source = tmp_path / "remote.csv"
    source.write_text("x,y\n1,2\n", encoding="utf-8")
    (tmp_path / "ignored.txt").write_text("ignored", encoding="utf-8")
    listing = remote_metric_runner("workspace_directory", str(tmp_path), "", "", limit=2)
    assert [entry["name"] for entry in listing["files"]] == ["remote.csv"]

    with client.session_transaction() as session:
        session["globus_authenticated"] = True
    monkeypatch.setattr("web.routes.globus.get_compute_client", lambda tokens: object())
    monkeypatch.setattr("web.routes.globus._fresh_negotiation",
                        lambda *args: ({"capabilities": ["workspace_directory_v1"]}, {}))
    monkeypatch.setattr("web.routes.globus.submit_metric", lambda *args, **kwargs: "directory-task")
    monkeypatch.setattr("web.routes.globus.check_task", lambda *args: {"status": "completed", "result": listing})

    assert upload(client, ("local.csv", b"x\n5\n")).status_code == 302
    assert client.post("/globus/import-directory", json={"endpoint_id": "endpoint", "directory": "/remote"}).json["task_id"] == "directory-task"
    assert client.get("/globus/check-task/directory-task").json == {"status": "completed", "file_count": 1}
    local, remote = workspace(client)
    assert (remote["source"], remote["records"]) == ("globus", 1)
    with client.session_transaction() as session:
        assert session["globus_file_path"] == str(source)
        assert "uploaded_file_path" not in session
        manifest = session["collection_manifest"]
    old = time.time() - 3590
    os.utime(manifest, (old, old))
    assert [file["id"] for file in workspace(client)] == [local["id"], remote["id"]]
    prune_upload_folder(app.config["UPLOAD_FOLDER"], max_age_seconds=3600, now=time.time() + 20)
    assert [file["id"] for file in workspace(client)] == [local["id"], remote["id"]]
    assert client.post(f"/workspace/files/{remote['id']}/remove").status_code == 302
    assert source.is_file()
    assert [file["id"] for file in workspace(client)] == [local["id"]]
    assert client.get("/retrieve-uploaded-file").data == b"x\n5\n"


def test_workspace_tab_and_cache_are_scoped_to_active_id(client, app):
    upload(client, ("same.csv", b"x\n1\n1\n"), ("same.csv", b"x\n1\n2\n"))
    first, second = workspace(client)
    page = client.get("/inspector").get_data(as_text=True)
    assert f'data-workspace-file-id="{first["id"]}"' in page
    stale_header = {"X-AIDRIN-Workspace-File": first["id"]}
    assert duplicity(data_quality(client, duplicity="yes")["Duplicity"]) == .5
    old_worker_cache = dict(app.TEMP_RESULTS_CACHE)
    assert client.post("/inspector", data={"active_file_id": second["id"]}).status_code == 302
    app.TEMP_RESULTS_CACHE.update(old_worker_cache)  # Another worker did not see the switch.
    assert client.get("/cached-result/data_quality").json == {"cached": False}

    response = client.post("/data-quality?return_type=json", data={"duplicity": "yes"}, headers=stale_header)
    assert response.status_code == 409
    assert response.headers["X-AIDRIN-Workspace-Stale"] == "1"
    assert client.get("/readiness-report/pdf", headers=stale_header).status_code == 409
    response = client.post("/data-quality?return_type=json", data={"duplicity": "yes"},
                           headers={"X-AIDRIN-Workspace-File": second["id"]})
    assert duplicity(response.json["Duplicity"]) == 0


def test_active_hdf5_selection_is_ignored_by_collection_and_batch_overview(client, tmp_path):
    h5py = pytest.importorskip("h5py")
    files = []
    for name, values in (("a.h5", [1, 1]), ("b.h5", [1, 2])):
        path = tmp_path / name
        with h5py.File(path, "w") as handle:
            handle["x"] = values
            handle["y"] = [2, 3, 4]
        files.append((name, path.read_bytes()))
    files.append(("c.csv", b"x\n1\n2\n"))
    upload(client, *files)
    _, second, third = workspace(client)
    assert client.post("/filter-file", json={"keys": ["x"]}).json["success"]
    assert duplicity(data_quality(client, duplicity="yes")["Duplicity"]) == .5
    assert workspace(client)[1]["error"]
    result = data_quality(client, duplicity="yes", collection_scope="selected",
                          collection_file_id=[second["id"], third["id"]])["Cross-file Data Quality"]
    assert [dataset["status"] for dataset in result["datasets"]] == ["error", "ok"]


def test_expired_uploads_do_not_block_replacement(client, app):
    import json
    from pathlib import Path

    app.config["AIDRIN_MAX_UPLOAD_FILES"] = 2
    upload(client, ("expired.csv", b"x\n1\n"), ("kept.csv", b"x\n2\n"))
    with client.session_transaction() as session:
        manifest = Path(session["collection_manifest"])
    Path(json.loads(manifest.read_text(encoding="utf-8"))[0]["path"]).unlink()
    assert upload(client, ("new.csv", b"x\n3\n")).status_code == 302
    assert [row["name"] for row in workspace(client)] == ["kept.csv", "new.csv"]


def test_globus_directory_capability_is_refreshed_and_reserved(client, app, monkeypatch):
    from web.routes.globus import globus_bp

    if globus_bp.name not in app.blueprints:
        app.register_blueprint(globus_bp)
    calls = []
    with client.session_transaction() as session:
        session["globus_authenticated"] = True
        session["globus_endpoint_negotiation"] = {"endpoint_id": "endpoint", "checked_at": 0, "capabilities": []}
    monkeypatch.setattr("web.routes.globus.get_compute_client", lambda tokens: object())

    def probe(*args):
        calls.append("probe")
        return {"compatible": True, "remote": {"capabilities": ["workspace_directory_v1"]}}

    def submit(*args, **kwargs):
        calls.append(kwargs["limit"])
        return "directory-task"

    monkeypatch.setattr("web.routes.globus.check_endpoint_compatibility", probe)
    monkeypatch.setattr("web.routes.globus.submit_metric", submit)
    data = {"endpoint_id": "endpoint", "file_path": "/remote", "file_type": ".csv", "metric_name": "workspace_directory"}
    assert client.post("/globus/submit", json=data).status_code == 400
    assert calls == []
    assert client.post("/globus/import-directory", json={"endpoint_id": "endpoint", "directory": "/remote"}).status_code == 200
    assert calls == ["probe", 50]


def test_cached_collection_expires_when_another_worker_removes_a_file(client, app):
    upload(client, ("a.csv", b"x\n1\n"), ("b.csv", b"x\n2\n"))
    first, second = workspace(client)
    header = {"X-AIDRIN-Workspace-File": first["id"]}
    data_quality(client, duplicity="yes", collection_scope="all", collection_mode="stacked")
    assert client.get("/cached-result/data_quality", headers=header).json["cached"]
    old_worker_cache = dict(app.TEMP_RESULTS_CACHE)
    assert client.post(f"/workspace/files/{second['id']}/remove").status_code == 302
    app.TEMP_RESULTS_CACHE.update(old_worker_cache)
    assert client.get("/cached-result/data_quality", headers=header).json == {"cached": False}


def test_column_roles_reset_on_upload_and_active_file_changes(client):
    contents = b"category,value\nA,1\nB,2\n"
    assert upload(client, ("first.csv", contents)).status_code == 302
    first = workspace(client)[0]
    assert client.post("/column-roles", json={"column_roles": {"category": "identifier"}}).json["success"]
    assert client.get("/summary-statistics").json["column_roles"]["category"] == "identifier"

    assert upload(client, ("second.csv", contents)).status_code == 302
    assert client.get("/summary-statistics").json["column_roles"]["category"] == "categorical"
    assert client.post("/column-roles", json={"column_roles": {"category": "identifier"}}).json["success"]
    assert client.post("/inspector", data={"active_file_id": first["id"]}).status_code == 302
    assert client.get("/summary-statistics").json["column_roles"]["category"] == "categorical"


def workspace_headers(client):
    with client.session_transaction() as session:
        return {"X-AIDRIN-Workspace-File": session["active_workspace_file_id"],
                "X-AIDRIN-Workspace-Revision": session["workspace_input_revision"]}


@pytest.mark.parametrize("damage", ["truncated", "outside_upload_folder"])
def test_unreadable_inventory_makes_workspace_requests_stale_not_server_errors(client, tmp_path, damage):
    import json

    upload(client, ("a.csv", b"x\n1\n2\n"), ("b.csv", b"x\n3\n4\n"))
    headers = workspace_headers(client)
    with client.session_transaction() as session:
        manifest = session["collection_manifest"]
    with open(manifest, encoding="utf-8") as handle:
        text = handle.read()
    if damage == "truncated":
        text = text[: len(text) // 2]
    else:
        entries = json.loads(text)
        entries[0]["path"] = str(tmp_path / "elsewhere.csv")
        text = json.dumps(entries)
    with open(manifest, "w", encoding="utf-8") as handle:
        handle.write(text)

    response = client.get("/cached-result/data_quality", headers=headers)
    assert response.status_code == 409
    assert response.headers["X-AIDRIN-Workspace-Stale"] == "1"


def test_input_revision_rejects_reopened_file_tabs_and_old_worker_cache(client, app):
    upload(client, ("a.csv", b"x\n1\n1\n"), ("b.csv", b"x\n2\n3\n"))
    first, second = workspace(client)
    original = workspace_headers(client)
    data_quality(client, duplicity="yes")
    saved = dict(app.TEMP_RESULTS_CACHE)
    client.post("/inspector", data={"active_file_id": second["id"]})
    client.post("/inspector", data={"active_file_id": first["id"]})
    assert workspace_headers(client) != original
    assert client.post("/data-quality", data={"duplicity": "yes"}, headers=original).status_code == 409
    app.TEMP_RESULTS_CACHE.update(saved)
    assert client.get("/cached-result/data_quality", headers=workspace_headers(client)).json == {"cached": False}


def test_column_role_revision_invalidates_tabs_and_worker_cache(client, app):
    upload(client, ("a.csv", b"x\n1\n1\n"))
    original = workspace_headers(client)
    data_quality(client, duplicity="yes")
    saved = dict(app.TEMP_RESULTS_CACHE)
    response = client.post("/column-roles", json={"column_roles": {"x": "identifier"}}, headers=original)
    assert response.json["success"]
    assert response.headers["X-AIDRIN-Workspace-Revision"] == workspace_headers(client)["X-AIDRIN-Workspace-Revision"]
    assert workspace_headers(client) != original
    assert client.get("/summary-statistics", headers=original).status_code == 409
    assert client.post("/column-roles", json={"column_roles": {"x": "continuous"}}, headers=original).status_code == 409
    with client.session_transaction() as session:
        assert session["column_roles"] == {"x": "identifier"}
    app.TEMP_RESULTS_CACHE.update(saved)
    assert client.get("/cached-result/data_quality", headers=workspace_headers(client)).json == {"cached": False}


@pytest.mark.parametrize("file_type", [".h5", ".root"])
def test_dataset_selection_revision_rejects_old_tabs(client, tmp_path, file_type):
    import numpy as np

    path = tmp_path / f"datasets{file_type}"
    if file_type == ".h5":
        h5py = pytest.importorskip("h5py")
        with h5py.File(path, "w") as handle:
            handle.create_dataset("first", data=np.array([1., 2., 3.]))
            handle.create_dataset("second", data=np.array([4., 5.]))
    else:
        uproot = pytest.importorskip("uproot")
        with uproot.recreate(path) as handle:
            handle.mktree("first", {"x": np.array([1., 2., 3.])})
            handle.mktree("second", {"x": np.array([4., 5., 6.])})
    with path.open("rb") as handle:
        assert client.post("/inspector", data={"file": (handle, path.name), "fileTypeSelector": file_type}).status_code == 302
    original = workspace_headers(client)
    response = client.post("/filter-file", json={"keys": ["first"]}, headers=original)
    assert response.json["success"]
    first = workspace_headers(client)
    assert first != original
    response = client.post("/filter-file", json={"keys": ["second"]}, headers=first)
    assert response.json["success"]
    assert client.post("/data-quality", data={"completeness": "yes"}, headers=first).status_code == 409
    current = workspace_headers(client)
    assert client.post("/clear-dataset-selection", headers=current).json["success"]
    assert workspace_headers(client) != current


def test_custom_upload_identity_survives_switching_and_stays_out_of_collections(client):
    loader = 'import pandas as pd\ndef load(path):\n    return pd.DataFrame({"custom": [1, 1]})\n'
    response = client.post("/inspector", data={
        "fileTypeSelector": ".custom", "file": (io.BytesIO(b"native input"), "custom.native"), "loader_code": loader,
    })
    assert response.status_code == 302
    custom = workspace(client)[0]
    assert custom["records"] == 2
    custom_header = workspace_headers(client)
    upload(client, ("regular.csv", b"ordinary\n1\n2\n"))
    assert client.post("/data-quality", data={"completeness": "yes"}, headers=custom_header).status_code == 409
    result = data_quality(client, duplicity="yes", collection_scope="all", collection_mode="independent")["Cross-file Data Quality"]
    assert [source["name"] for source in result["selection"]] == ["regular.csv"]
    assert "Error" in data_quality(client, duplicity="yes", collection_scope="selected",
                                   collection_file_id=custom["id"])["Cross-file Data Quality"]
    assert client.post("/inspector", data={"active_file_id": custom["id"]}).status_code == 302
    assert client.post("/feature-set", headers=workspace_headers(client)).json["all_features"] == ["custom"]
    assert duplicity(data_quality(client, duplicity="yes")["Duplicity"]) == .5


@pytest.mark.parametrize("loader", ["", "def load(path, **kwargs):\n    raise ValueError('bad input')\n"])
def test_failed_upload_more_keeps_custom_error_visible(client, loader):
    upload(client, ("kept.csv", b"x\n1\n"))
    original = workspace_headers(client)
    response = client.post("/inspector", data={
        "fileTypeSelector": ".custom", "file": (io.BytesIO(b"wrong"), "failed.native"), "loader_code": loader,
    }, follow_redirects=True)
    assert response.status_code == 200
    assert 'id="uploadForm"' in response.text
    assert "custom loader" in response.text.lower()
    assert workspace_headers(client) == original
    assert client.get("/retrieve-uploaded-file").data == b"x\n1\n"


@pytest.mark.parametrize("cached", [False, True])
def test_individual_globus_load_has_identity_and_rejects_stale_summary_writes(client, app, monkeypatch, cached):
    from web.routes.globus import globus_bp

    if globus_bp.name not in app.blueprints:
        app.register_blueprint(globus_bp)
    upload(client, ("local.csv", b"x\n1\n"))
    with client.session_transaction() as session:
        session["globus_authenticated"] = True
    monkeypatch.setattr("web.routes.globus.get_compute_client", lambda *_: object())
    monkeypatch.setattr("web.routes.globus._submission_negotiation",
                        lambda *_: ({"capabilities": [], "fingerprint": "test"}, None))
    monkeypatch.setattr("web.routes.globus.submit_metric", lambda *args, **kwargs: "task")
    if cached:
        app.TEMP_RESULTS_CACHE["globus_summary:endpoint:/remote/a.csv"] = {"data": {"records_count": 2}}
    payload = {"endpoint_id": "endpoint", "file_path": "/remote/a.csv", "file_type": ".csv", "metric_name": "summary_statistics"}
    assert client.post("/globus/submit", json=payload).status_code == 200
    remote = workspace(client)[1]
    assert remote["name"] == "a.csv" and remote["source"] == "globus"
    original = workspace_headers(client)
    assert client.post("/globus/submit", json=payload, headers=original).status_code == 200
    assert workspace_headers(client) == original
    assert client.post("/globus/submit", json={**payload, "file_path": "/remote/b.csv"}).status_code == 200
    assert client.post("/globus/cache-summary", json={"wrong": True}, headers=original).status_code == 409
    assert client.get("/cached-result/data_quality", headers=original).status_code == 409
    assert "globus_summary:endpoint:/remote/b.csv" not in app.TEMP_RESULTS_CACHE


def test_unreachable_inventory_path_is_stale_not_a_server_error(client):
    """check_inspector_file runs before every request: a rejected inventory
    path must return the 409 "reload" answer, never a 500."""
    import json

    assert upload(client, ("a.csv", b"x,y\n1,2\n")).status_code == 302
    with client.session_transaction() as session:
        manifest = session["collection_manifest"]
        file_id = session["active_workspace_file_id"]

    # The manifest still resolves, but an entry now points outside UPLOAD_FOLDER,
    # so confine_to_upload_folder rejects it and workspace_files() raises.
    with open(manifest, encoding="utf-8") as handle:
        entries = json.load(handle)
    entries[0]["path"] = "/etc/hosts"
    with open(manifest, "w", encoding="utf-8") as handle:
        json.dump(entries, handle)

    response = client.get("/workspace/summary", headers={"X-AIDRIN-Workspace-File": file_id})
    assert response.status_code == 409
    assert response.headers["X-AIDRIN-Workspace-Stale"] == "1"


@pytest.mark.parametrize("mode", ["independent", "stacked"])
def test_collection_data_quality_hides_server_paths_for_unreadable_hdf5(client, app, tmp_path, caplog, mode):
    import json
    import os
    from pathlib import Path

    h5py = pytest.importorskip("h5py")
    h5_path = tmp_path / "multi.h5"
    with h5py.File(h5_path, "w") as handle:
        handle["x"] = [1, 2]
        handle["y"] = [3, 4, 5]

    assert upload(client, ("good.csv", b"x\n1\n2\n"), ("multi.h5", h5_path.read_bytes())).status_code == 302
    with client.session_transaction() as session:
        manifest = json.loads(Path(session["collection_manifest"]).read_text(encoding="utf-8"))
    stored_path = next(entry["path"] for entry in manifest if entry["name"] == "multi.h5")
    stored_name = os.path.basename(stored_path)
    upload_folder = str(app.config["UPLOAD_FOLDER"])

    caplog.clear()
    response = data_quality(
        client, duplicity="yes", collection_scope="all", collection_mode=mode,
    )
    payload = json.dumps(response)
    assert upload_folder not in payload
    assert stored_name not in payload
    assert "aidrin inventory" not in payload
    assert stored_name in caplog.text

    collection = response["Cross-file Data Quality"]
    if mode == "independent":
        assert [dataset["status"] for dataset in collection["datasets"]] == ["ok", "error"]
        assert "multiple datasets" in collection["datasets"][1]["errors"]["input"]
    else:
        assert "multiple datasets" in collection["Error"]


def test_collection_metric_errors_hide_raw_exceptions_but_preserve_public_validation(client, caplog, monkeypatch):
    import aidrin.headless.api as headless_api
    from aidrin.errors import PublicValidationError

    upload(client, ("a.csv", b"x\n1\n2\n"))
    secret = "secret-detail-/srv/aidrin/private"

    def _fail_internal(*_args, **_kwargs):
        raise ValueError(secret)

    monkeypatch.setattr(headless_api, "run_metric", _fail_internal)
    caplog.clear()
    result = data_quality(client, duplicity="yes", collection_scope="all", collection_mode="independent")
    err = result["Cross-file Data Quality"]["datasets"][0]["errors"]["duplicity"]
    assert secret not in err
    assert secret in caplog.text

    public_msg = "Choose Numeric time or Date and time to continue."

    def _fail_public(*_args, **_kwargs):
        raise PublicValidationError(public_msg)

    monkeypatch.setattr(headless_api, "run_metric", _fail_public)
    result = data_quality(client, duplicity="yes", collection_scope="all", collection_mode="independent")
    assert result["Cross-file Data Quality"]["datasets"][0]["errors"]["duplicity"] == public_msg


def test_collection_custom_loader_error_strips_stored_filename_and_cli_keeps_detail(tmp_path):
    from aidrin.file_handling.collection import CollectionMember
    from aidrin.file_handling.custom_loader import CustomLoaderError
    from aidrin.headless.collection import run_collection_metrics
    from web.routes.metrics import _public_collection_input_error

    h5py = pytest.importorskip("h5py")
    h5_path = tmp_path / "abc123_multi.h5"
    with h5py.File(h5_path, "w") as handle:
        handle["x"] = [1, 2]
        handle["y"] = [3, 4, 5]

    member = CollectionMember("m1", str(h5_path), "multi.h5", ".h5")
    cli_result = run_collection_metrics([member], [{"name": "duplicity"}], mode="independent")
    assert "aidrin inventory" in cli_result["datasets"][0]["errors"]["input"]
    assert str(h5_path) in cli_result["datasets"][0]["errors"]["input"]
    with pytest.raises(ValueError, match="aidrin inventory"):
        run_collection_metrics([member], [{"name": "duplicity"}], mode="stacked")

    raw_loader = CustomLoaderError(
        "Custom loader 'custom_loader_0123456789abcdef0123456789abcdef.py:load' failed on abc123_multi.h5. "
        "Original error: secret /srv/path"
    )
    try:
        raise ValueError("wrapped") from raw_loader
    except ValueError as wrapped_exc:
        sanitized = _public_collection_input_error(member, wrapped_exc)
    assert "abc123_multi.h5" not in sanitized
    assert "0123456789abcdef" not in sanitized
    assert "secret /srv/path" not in sanitized
    assert "multi.h5" in sanitized
