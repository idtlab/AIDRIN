import logging
import os
import tempfile
import time
import uuid

import pandas as pd
from flask import (
    Blueprint,
    abort,
    current_app,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    send_from_directory,
    session,
    url_for,
)
from aidrin.file_handling.file_parser import (
    GLOBUS_FILE_TYPES,
    READER_MAP,
    SUPPORTED_FILE_TYPES,
)
from aidrin.file_handling.hashable_utils import hashable_series, safe_nunique
from aidrin.file_handling.readers.hdf5_reader import hdf5Reader
from aidrin.file_handling.readers.root_reader import rootReader
from aidrin.file_handling.readers.structured import dropped_columns
from aidrin.structured_data_metrics.grouped_time_series import suggest_time_column
from web.routes.grouped_interval import remember_interval_sample
from web.routes.utils import (
    build_file_info,
    categorical_bars,
    dataset_cache_identity,
    clear_all_user_cache,
    confine_to_upload_folder,
    continuous_bars,
    describe_loader_error,
    ensure_json_serializable,
    generate_metric_cache_key,
    get_current_user_id,
    infer_column_roles,
    is_metric_cache_valid,
    load_dataframe,
    summary_histograms,
)

from aidrin.file_handling.workspace_summary import summarize_workspace_file
from web.routes.workspace_files import (
    activate_workspace_file,
    add_custom_workspace_upload,
    add_workspace_uploads,
    advance_workspace_input_revision,
    available_workspace_file,
    clear_workspace_uploads,
    init_workspace,
    remove_workspace_file,
    reset_workspace_selection,
    save_workspace_upload,
    workspace_files,
)


core_bp = Blueprint("core", __name__)

file_upload_time_log = logging.getLogger("file_upload")


@core_bp.before_app_request
def check_inspector_file():
    """Reject requests from a tab displaying an outdated workspace selection."""
    file_id = request.headers.get("X-AIDRIN-Workspace-File")
    if file_id is None:
        return None
    revision = request.headers.get("X-AIDRIN-Workspace-Revision")
    if file_id == session.get("active_workspace_file_id") and (
        revision is None or revision == session.get("workspace_input_revision")
    ):
        try:
            entry = next((item for item in workspace_files() if item["id"] == file_id), None)
        except (OSError, ValueError):
            # An inventory the confinement guard rejects means this tab's selection
            # is stale, not that the server broke. This hook runs before every
            # request, so letting the error escape would 500 the whole Inspector.
            file_upload_time_log.warning("Workspace inventory could not be loaded", exc_info=True)
            entry = None
        if entry and available_workspace_file(entry):
            return None
    message = "The active file changed or expired. Reload the Inspector and try again."
    return jsonify({"message": message}), 409, {"X-AIDRIN-Workspace-Stale": "1"}


@core_bp.after_app_request
def publish_workspace_revision(response):
    if request.headers.get("X-AIDRIN-Workspace-File") == session.get("active_workspace_file_id") and (
        "X-AIDRIN-Workspace-Stale" not in response.headers
    ):
        revision = session.get("workspace_input_revision")
        if revision:
            response.headers["X-AIDRIN-Workspace-Revision"] = revision
    return response


@core_bp.route("/")
def homepage():
    return redirect(url_for("core.inspector"))


@core_bp.route("/inspector", methods=["GET", "POST"])
def inspector():
    init_workspace()
    if request.method == "POST":
        if "active_file_id" in request.form:
            file_id = request.form["active_file_id"]
            entry = next((entry for entry in workspace_files() if entry["id"] == file_id), None)
            if not entry or not available_workspace_file(entry):
                abort(404)
            if entry["id"] != session.get("active_workspace_file_id"):
                activate_workspace_file(entry)
            return redirect(url_for("core.inspector"))

        file_upload_time_log.info("File upload initiated (workspace)")
        session.pop("upload_error_tab", None)
        uploads = [file for file in request.files.getlist("file") if file and file.filename]
        selected_type = (request.form.get("fileTypeSelector") or "").strip()
        if selected_type != ".custom" and uploads:
            try:
                activate_workspace_file(add_workspace_uploads(uploads, selected_type))
            except (OSError, ValueError) as exc:
                session["upload_error"] = str(exc) if isinstance(exc, ValueError) else "Unable to save the uploaded files."
                file_upload_time_log.warning("Workspace upload failed", exc_info=True)
                return redirect(url_for("core.inspector", upload=1))
            return redirect(url_for("core.inspector"))
        if selected_type == ".custom" and not current_app.config.get("ENABLE_WEB_CUSTOM_LOADERS"):
            abort(403)
        if selected_type == ".custom":
            session["upload_error_tab"] = "custom"
        if selected_type == ".custom" and len(uploads) > 1:
            session["upload_error"] = "Upload one file at a time with a custom loader."
            return redirect(url_for("core.inspector", upload=1))

        if uploads:
            file = uploads[0]
            clear_all_user_cache()
            display_name = file.filename
            upload_entry = save_workspace_upload(file, selected_type)
            file_path = upload_entry["path"]
            loader_code = (request.form.get("loader_code") or "").strip()
            _, ext = os.path.splitext(display_name or "")
            file_type = (ext or "").lower() or ".custom"
            if not loader_code:
                try:
                    os.remove(file_path)
                except OSError:
                    pass
                session["upload_error"] = (
                    "Custom loader code is required when using "
                    "'Other / custom loader'. Define load(path, **kwargs) "
                    "that returns a pandas DataFrame."
                )
                return redirect(url_for("core.inspector"))

            from aidrin.file_handling.custom_loader import (
                CustomLoaderError,
                load_dataframe as load_via_custom_loader,
            )

            loaders_folder = current_app.config.get("CUSTOM_LOADERS_FOLDER")
            if not loaders_folder:
                loaders_folder = os.path.join(
                    tempfile.gettempdir(), "aidrin_custom_loaders",
                )
            os.makedirs(loaders_folder, exist_ok=True)
            # One script per upload: Celery tasks queued for an earlier
            # dataset keep running the loader they were submitted with.
            loader_path = os.path.join(
                loaders_folder, f"custom_loader_{uuid.uuid4().hex}.py"
            )
            with open(loader_path, "w", encoding="utf-8") as handle:
                handle.write(loader_code)
            spec = f"{loader_path}:load"
            try:
                load_via_custom_loader(spec, file_path)
                upload_entry["file_type"] = file_type
                entry = add_custom_workspace_upload(upload_entry, spec)
            except Exception as exc:
                # Remove only this attempt's files; the previous dataset
                # and its loader stay active.
                for path in (file_path, loader_path):
                    try:
                        os.remove(path)
                    except OSError:
                        pass
                if isinstance(exc, CustomLoaderError):
                    session["upload_error"] = describe_loader_error(exc, file_path, display_name)
                else:
                    session["upload_error"] = (
                        f"Custom loader failed for '{display_name}': "
                        f"{type(exc).__name__}: {exc}"
                    )
                file_upload_time_log.error(
                    "Upload custom loader failed: %s", exc, exc_info=True
                )
                return redirect(url_for("core.inspector"))
            activate_workspace_file(entry)

            return redirect(url_for("core.inspector"))

    uploaded_file_name = session.get("uploaded_file_name", "")
    uploaded_file_path = session.get("uploaded_file_path", "")
    file_type = session.get("uploaded_file_type", "")

    # Validate session: clear stale data if file no longer exists or type is missing
    if uploaded_file_path and (
        not os.path.exists(uploaded_file_path) or not file_type
    ):
        file_upload_time_log.warning(
            "Stale session detected (file=%s, type=%s). Clearing.",
            uploaded_file_path,
            file_type,
        )
        session.pop("uploaded_file_path", None)
        session.pop("uploaded_file_name", None)
        session.pop("uploaded_file_type", None)
        uploaded_file_path = ""
        uploaded_file_name = ""
        file_type = ""

    try:
        files = workspace_files()
    except (OSError, ValueError):
        file_upload_time_log.warning("Workspace inventory could not be loaded", exc_info=True)
        files = []
    active_id = session.get("active_workspace_file_id")
    if active_id and not any(entry["id"] == active_id for entry in files):
        reset_workspace_selection()
        session["upload_error"] = "The file workspace expired. Upload or import your files again."
        uploaded_file_path = uploaded_file_name = file_type = ""
    if not uploaded_file_path and not session.get("globus_file_path"):
        available = [entry for entry in files if available_workspace_file(entry)]
        active_id = session.get("active_workspace_file_id")
        entry = next((entry for entry in available if entry["id"] == active_id), available[0] if available else None)
        if entry:
            activate_workspace_file(entry)
            uploaded_file_path = session.get("uploaded_file_path", "")
            uploaded_file_name = session.get("uploaded_file_name", "")
            file_type = session.get("uploaded_file_type", "")

    show_upload = request.args.get("upload") == "1" or bool(session.get("upload_error"))
    file_preview = None
    current_checked_keys = None

    if uploaded_file_path and file_type in [".h5", ".json", ".npz", ".root"]:
        try:
            if file_type in READER_MAP:
                reader = READER_MAP[file_type](uploaded_file_path, file_upload_time_log)
                try:
                    file_preview = reader.parse()
                    if file_preview and isinstance(file_preview, list):
                        file_preview = [str(key) for key in file_preview if key is not None]
                except Exception as parse_error:
                    file_upload_time_log.error("Error parsing file: %s", parse_error)
                    file_preview = []

                current_checked_keys = session.get("selected_keys", [])
                if isinstance(current_checked_keys, str):
                    current_checked_keys = (
                        current_checked_keys.split(",") if current_checked_keys else []
                    )
                elif not isinstance(current_checked_keys, list):
                    current_checked_keys = []
        except Exception as e:
            file_upload_time_log.error("Error generating file preview: %s", e)
            file_preview = None
            current_checked_keys = None

    # Check if Globus Compute is available
    from web.globus import (
        is_globus_available,
        is_globus_web_auth_configured,
        globus_web_auth_uses_aidrin_default_client,
        resolve_globus_redirect_uri,
    )
    globus_available = is_globus_available()
    globus_redirect_uri = resolve_globus_redirect_uri(
        url_for("globus.callback", _external=True),
    )
    globus_web_auth_configured = is_globus_web_auth_configured(globus_redirect_uri)
    globus_web_auth_uses_aidrin_default = globus_web_auth_uses_aidrin_default_client()

    # Check if LLM explanations are available
    from web.llm import is_llm_available
    llm_available = is_llm_available()
    llm_configured = bool(session.get("llm_config", {}).get("api_key"))

    # Intent-based metric recommendations (needs no LLM)
    from aidrin.intent import CUSTOM_PROFILE_OPTION_VALUE, INTENTS
    globus_authenticated = session.get("globus_authenticated", False)

    # Globus remote file — treat as "uploaded" for sidebar/panels visibility
    globus_file_path = session.get("globus_file_path", "")
    globus_file_name = session.get("globus_file_name", "")
    globus_file_type = session.get("globus_file_type", "")
    globus_endpoint_id = session.get("globus_endpoint_id", "")
    globus_capabilities = session.get("globus_capabilities", [])
    globus_mode = bool(globus_file_path and globus_authenticated)

    # If Globus mode, use globus file info for template (shows sidebar + panels)
    effective_file_path = globus_file_path if globus_mode else uploaded_file_path
    effective_file_name = globus_file_name if globus_mode else uploaded_file_name
    effective_file_type = globus_file_type if globus_mode else file_type

    try:
        upload_error = session.pop("upload_error", None)
        upload_error_tab = session.pop("upload_error_tab", None)
        return render_template(
            "inspector.html",
            uploaded_file_path="" if show_upload else effective_file_path or "",
            show_upload=show_upload,
            workspace_files=[{key: entry[key] for key in ("id", "name", "file_type", "source")} for entry in files],
            local_workspace_files=[{"id": entry["id"], "name": entry["name"]} for entry in files
                                   if entry["source"] == "local" and not entry.get("custom_loader_spec")],
            active_file_id=session.get("active_workspace_file_id"),
            workspace_input_revision=session.get("workspace_input_revision", ""),
            uploaded_file_name=effective_file_name or "",
            file_type=effective_file_type or "",
            supported_file_types=SUPPORTED_FILE_TYPES,
            upload_file_types=list(SUPPORTED_FILE_TYPES),
            custom_loaders_enabled=current_app.config.get("ENABLE_WEB_CUSTOM_LOADERS", False),
            upload_error=upload_error,
            upload_error_tab=upload_error_tab,
            globus_file_types=GLOBUS_FILE_TYPES,
            file_preview=file_preview if file_preview is not None else [],
            current_checked_keys=current_checked_keys
            if current_checked_keys is not None
            else [],
            globus_available=globus_available,
            globus_web_auth_configured=globus_web_auth_configured,
            globus_web_auth_uses_aidrin_default=globus_web_auth_uses_aidrin_default,
            globus_authenticated=globus_authenticated,
            globus_mode=globus_mode and not show_upload,
            globus_endpoint_id=globus_endpoint_id,
            globus_capabilities=globus_capabilities,
            llm_available=llm_available,
            llm_configured=llm_configured,
            intent_options=INTENTS,
            custom_profile_option_value=CUSTOM_PROFILE_OPTION_VALUE,
            intent_asked=bool(session.get("intent")),
        )
    except Exception as e:
        file_upload_time_log.error("Error rendering workspace: %s", e, exc_info=True)
        return "<h1>Workspace render error</h1>", 500


_SAMPLE_DATA_TYPES = {
    "csv", "json", "h5", "parquet", "xlsx", "npz", "dcat", "root",
    "croissant", "rocrate", "datacite",
}


@core_bp.route("/sample-data/<file_type>/<path:filename>")
def sample_data(file_type, filename):
    if file_type not in _SAMPLE_DATA_TYPES:
        return jsonify({"error": "Invalid file type"}), 400
    base = current_app.config["SAMPLE_DATA_FOLDER"]
    return send_from_directory(os.path.join(base, file_type), filename, as_attachment=True)


@core_bp.route("/upload-file", methods=["GET", "POST"])
def upload_file():
    """Legacy route — redirects to the inspector."""
    return redirect(url_for("core.inspector"))


@core_bp.route("/retrieve-uploaded-file", methods=["GET"])
def retrieve_uploaded_file():
    file_upload_time_log.info("Retrieving File")
    uploaded_file_path = session.get("uploaded_file_path")
    if uploaded_file_path:
        if os.path.exists(uploaded_file_path):
            file_upload_time_log.info("File Successfully Found")
            return send_file(uploaded_file_path, as_attachment=True)
        file_upload_time_log.info("File not found in os")
        return jsonify({"error": "File not found in os"}), 404
    file_upload_time_log.info("No file path found")
    return jsonify({"error": "No file path found"}), 404


# Session keys /clear keeps: user-level settings and credentials that are not
# tied to the dataset being cleared.
PRESERVED_ON_CLEAR = ("llm_config", "globus_tokens", "globus_authenticated")


@core_bp.get("/workspace/summary")
def workspace_summary():
    from aidrin.file_handling.custom_loader import using_builtin_readers

    files = []
    with using_builtin_readers():
        for entry in workspace_files():
            row = {key: entry[key] for key in ("id", "name", "file_type", "source")}
            if entry["source"] == "local":
                row.update(summarize_workspace_file(entry["path"], entry["name"], entry["file_type"], loader=entry.get("custom_loader_spec")))
            else:
                row.update(entry["summary"])
            files.append(row)
    return jsonify({
        "files": files,
        "totals": {key: sum(file.get(key, 0) for file in files) for key in ("records", "size")},
    })


@core_bp.post("/workspace/files/<file_id>/remove")
def remove_file(file_id):
    if not remove_workspace_file(file_id):
        abort(404)
    return redirect(url_for("core.inspector", _anchor="batch-overview" if workspace_files() else None))


@core_bp.route("/clear", methods=["GET", "POST"])
def clear_file():
    file_upload_time_log.info("Clearing File")

    # Cancel any active Globus Compute tasks and clear cached summary
    from web.globus import is_globus_available
    if is_globus_available():
        endpoint_id = session.get("globus_endpoint_id", "")
        file_path = session.get("globus_file_path", "")
        if endpoint_id and file_path:
            cache_key = f"globus_summary:{endpoint_id}:{file_path}"
            current_app.TEMP_RESULTS_CACHE.pop(cache_key, None)
        if session.get("globus_active_tasks"):
            try:
                from web.routes.globus import _cancel_active_globus_tasks
                _cancel_active_globus_tasks()
            except Exception as e:
                file_upload_time_log.warning("Failed to cancel Globus tasks on clear: %s", e)

    clear_workspace_uploads()

    # State that belongs to the user rather than to the dataset being cleared,
    # so it survives starting a new configuration. Globus sign-out has its own
    # explicit action (/globus/disconnect), as does the LLM key (/llm/disconnect).
    preserved = {
        key: session[key] for key in PRESERVED_ON_CLEAR if key in session
    }

    session.pop("uploaded_file_path", None)
    session.pop("uploaded_file_name", None)
    session.pop("uploaded_file_type", None)
    session.pop("minimize_preview", None)
    session.clear()

    session.update(preserved)

    return redirect(url_for("core.inspector"))


def _selection_inventory(file_path, file_type):
    reader = rootReader if file_type == ".root" else hdf5Reader
    return reader(file_path, file_upload_time_log).inventory()


def _selection_message(file_type):
    if file_type == ".root":
        return "This ROOT file contains multiple trees. Select one tree to analyze."
    return (
        "This HDF5 file contains multiple datasets with different shapes. "
        "Select 1D datasets of the same length, or fields that share a grid, to analyze."
    )


@core_bp.route("/filter-file", methods=["POST"])
def filter_file():
    try:
        data = request.get_json()
        keys = data.get("keys", "")

        if not keys:
            return jsonify({"success": False, "error": "No keys provided"}), 400

        if isinstance(keys, str):
            keys_list = [key.strip() for key in keys.split(",") if key.strip()]
        elif isinstance(keys, list):
            keys_list = [str(key) for key in keys if key]
        else:
            keys_list = [str(keys)]

        file_path = confine_to_upload_folder(session.get("uploaded_file_path"))
        file_type = session.get("uploaded_file_type")
        if file_type == ".root":
            if not file_path or not os.path.isfile(file_path):
                return jsonify({"success": False, "error": "No ROOT file in session"}), 400
            if len(keys_list) != 1:
                return jsonify({"success": False, "error": "Select exactly one ROOT tree."}), 400
            inv = _selection_inventory(file_path, file_type)
            if keys_list[0] not in {ds["path"] for ds in inv["datasets"]}:
                return jsonify({"success": False, "error": "The selected ROOT tree was not found."}), 400
            clear_all_user_cache()

        if file_path and file_type == ".h5":
            reader = hdf5Reader(file_path, file_upload_time_log)
            if reader.inventory()["type"] == "multi_dataset":
                # The reader owns what a usable selection is. Keeping a second
                # copy of the rule here is what let the picker keep rejecting
                # grid selections after the reader learned to read them.
                error = reader.validate_selection(keys_list)
                if error:
                    return jsonify({"success": False, "error": error}), 400

        if session.get("selected_keys") != keys_list:
            advance_workspace_input_revision()
        session["selected_keys"] = keys_list
        session["minimize_preview"] = True
        # Recommendations were computed for the previous column selection.
        session.pop("intent", None)
        # The file name is unchanged across an HDF5 key switch, so the cached
        # recommendation payload (keyed on file name, not selected_keys) would
        # otherwise survive and be served back on the next panel restore.
        file_name = session.get("uploaded_file_name")
        if file_name:
            current_app.TEMP_RESULTS_CACHE.pop(
                f"user:{get_current_user_id()}:{dataset_cache_identity(file_name)}:intent", None
            )

        return jsonify({"success": True, "message": "File filtered successfully"})
    except Exception as e:
        file_upload_time_log.error("Error in filter_file: %s", e, exc_info=True)
        return jsonify({"success": False, "error": "An internal error occurred"}), 500


@core_bp.route("/clear-dataset-selection", methods=["POST"])
def clear_dataset_selection():
    """Clear dataset selection so the user can pick different arrays or trees."""
    try:
        file_path = confine_to_upload_folder(session.get("uploaded_file_path"))
        file_type = session.get("uploaded_file_type")
        if not file_path or file_type not in {".h5", ".root"}:
            return jsonify({"success": False, "message": "No HDF5 or ROOT file in session"}), 400

        previous = session.get("selected_keys") or []
        if isinstance(previous, str):
            previous = [key.strip() for key in previous.split(",") if key.strip()]
        session.pop("selected_keys", None)
        if previous:
            advance_workspace_input_revision()
        session.pop("minimize_preview", None)
        session.pop("intent", None)

        cleared_count = clear_all_user_cache()
        file_upload_time_log.info(
            "Dataset selection cleared (%d cache entries removed)", cleared_count
        )

        inv = _selection_inventory(file_path, file_type)
        if inv["type"] != "multi_dataset":
            return jsonify(
                {"success": False, "message": "This file does not require dataset selection"}
            ), 400

        return jsonify(
            ensure_json_serializable({
                "success": True,
                "needs_dataset_selection": True,
                "datasets": inv["datasets"],
                "groups": inv.get("groups", []),
                "current_checked_keys": previous,
                "file_type": file_type,
                "message": _selection_message(file_type),
            })
        )
    except Exception as e:
        file_upload_time_log.error("Error in clear_dataset_selection: %s", e, exc_info=True)
        return jsonify({"success": False, "message": "An internal error occurred"}), 500


@core_bp.route("/my-cache", methods=["GET"])
def my_cache():
    try:
        user_id = get_current_user_id()
        cache = current_app.TEMP_RESULTS_CACHE
        user_prefix = f"user:{user_id}"

        # Collect user-specific cached metric results (keyed with user: prefix)
        user_cache_keys = [key for key in cache if key.startswith(user_prefix)]

        # Also count transient result entries (UUID keys from store_result)
        transient_keys = [key for key in cache if not key.startswith("user:")]

        total_user_entries = len(user_cache_keys)
        global_cache_size = len(cache)
        user_cache_percentage = round(
            (total_user_entries / global_cache_size * 100) if global_cache_size > 0 else 0, 2
        )
        cache_info = {
            "user_id": user_id,
            "total_user_entries": total_user_entries,
            "global_cache_size": global_cache_size,
            "user_cache_percentage": user_cache_percentage,
            "user_cache_keys": user_cache_keys,
            "transient_entries": len(transient_keys),
        }
        return render_template("my_cache.html", cache_info=cache_info)
    except Exception as e:
        return render_template("my_cache.html", cache_info=None, error=str(e))


@core_bp.route("/clear-cache", methods=["POST"])
def clear_cache():
    try:
        removed_count = clear_all_user_cache()
        return jsonify(
            {
                "success": True,
                "message": f"Cache cleared successfully! Removed {removed_count} entries.",
                "removed_count": removed_count,
            }
        )
    except Exception as e:
        file_upload_time_log.error("Error clearing cache: %s", e, exc_info=True)
        return jsonify({"success": False, "message": "An internal error occurred"}), 500


@core_bp.route("/cached-result/<metric_name>")
def cached_result(metric_name):
    """Return cached metric results for the current user and file, if available."""
    user_id = get_current_user_id()
    file_name = (
        session.get("uploaded_file_name")
        or session.get("globus_file_name")
        or ""
    )
    if not file_name:
        return jsonify({"cached": False})

    if metric_name == "readiness_report":
        from web.routes.metrics import get_cached_readiness_report

        cached_report = get_cached_readiness_report(file_name)
        if cached_report:
            return jsonify(ensure_json_serializable(cached_report))
        return jsonify({"cached": False})

    if metric_name == "readiness_report_fair":
        from web.routes.metrics import get_cached_readiness_fair_report

        cached_fair = get_cached_readiness_fair_report(file_name)
        if cached_fair:
            return jsonify(ensure_json_serializable(cached_fair))
        return jsonify({"cached": False})

    cache_key = f"user:{user_id}:{dataset_cache_identity(file_name)}:{metric_name}"
    entry = current_app.TEMP_RESULTS_CACHE.get(cache_key)
    if entry and entry.get("data"):
        selection = entry.get("collection_file_ids")
        if selection is not None:
            current = {file["id"] for file in workspace_files() if file["source"] == "local" and available_workspace_file(file)}
            if not selection <= current or (entry.get("collection_scope") == "all" and selection != current):
                current_app.TEMP_RESULTS_CACHE.pop(cache_key, None)
                return jsonify({"cached": False})
        resp = {"cached": True, "data": entry["data"]}
        if entry.get("_llm_explanations"):
            resp["llm_explanations"] = entry["_llm_explanations"]
        return jsonify(resp)
    return jsonify({"cached": False})


@core_bp.route("/summary-statistics", methods=["GET", "POST"])
def summary_statistics():
    if request.method == "POST":
        try:
            uploaded_file_path = session.get("uploaded_file_path")
            if uploaded_file_path and os.path.exists(uploaded_file_path):
                return redirect(url_for("core.summary_statistics"))
            return redirect(url_for("core.inspector"))
        except Exception as e:
            file_upload_time_log.error("Error in summary_statistics POST: %s", e, exc_info=True)
            return jsonify({"success": False, "message": "An internal error occurred"})

    try:
        file_path = confine_to_upload_folder(session.get("uploaded_file_path"))
        file_name = session.get("uploaded_file_name")
        file_type = session.get("uploaded_file_type")

        if not file_path or not os.path.exists(file_path):
            return jsonify({"success": False, "message": "No file uploaded or file not found"}), 200
        if not file_type:
            return jsonify({"success": False, "message": "File type not set in session"}), 200

        selected = []
        if file_type in {".h5", ".root"}:
            selected = session.get("selected_keys") or []
            if isinstance(selected, str):
                selected = [key.strip() for key in selected.split(",") if key.strip()]

        cache_key = generate_metric_cache_key(file_name, "summarystats", selected_keys=selected)
        cached_entry = current_app.TEMP_RESULTS_CACHE.get(cache_key)
        if cached_entry and is_metric_cache_valid(cached_entry):
            current_app.TEMP_RESULTS_CACHE[cache_key] = {
                "data": cached_entry["data"],
                "timestamp": time.time(),
                "expires_at": time.time() + (30 * 60),
            }
            return jsonify(cached_entry["data"])
        if cached_entry:
            current_app.TEMP_RESULTS_CACHE.pop(cache_key, None)

        if file_type in {".h5", ".root"}:
            inv = _selection_inventory(file_path, file_type)
            if inv["type"] == "multi_dataset" and not selected:
                return jsonify(
                    ensure_json_serializable({
                        "success": False,
                        "needs_dataset_selection": True,
                        "datasets": inv["datasets"],
                        "groups": inv.get("groups", []),
                        "current_checked_keys": selected,
                        "file_type": file_type,
                        "message": _selection_message(file_type),
                    })
                ), 200

        file_info = build_file_info(file_path, file_name, file_type, selected)
        df, load_error = load_dataframe(file_info)
        if load_error:
            return jsonify({"success": False, "message": load_error}), 200

        # Classify columns by *semantic role* rather than raw dtype, so numeric
        # codes (e.g. a class label) and identifiers (e.g. a near-unique index)
        # are not summarized as if they were continuous measurements. User
        # overrides stored in the session take precedence over the heuristic.
        role_overrides = session.get("column_roles", {})
        column_roles = infer_column_roles(df, role_overrides)
        continuous_columns = [c for c in df.columns if column_roles[c] == "continuous"]
        categorical_columns = [c for c in df.columns if column_roles[c] == "categorical"]
        identifier_columns = [c for c in df.columns if column_roles[c] == "identifier"]

        # describe() runs only on continuous columns. Datasets with no continuous
        # features simply get an empty numerical summary (issue #125).
        #
        # A column's role can be a user override rather than the inferred dtype
        # (e.g. forcing a text column to "continuous"), so coerce to numeric here
        # too — the same treatment summary_histograms/continuous_bars already
        # give it — rather than handing describe() raw strings: its "top"/"freq"
        # stats for an object column reach the formatter below, whose abs(x)
        # raises TypeError on a string and 500s the whole overview.
        numeric_df = df[continuous_columns].apply(lambda s: pd.to_numeric(s, errors="coerce"))
        # A column that coerced to all-NaN has nothing to summarize; keeping it
        # would describe() it into a column of literal "nan" strings.
        numeric_df = numeric_df.dropna(axis=1, how="all")
        if numeric_df.shape[1] == 0:
            summary_statistics = {}
        else:
            summary_statistics = numeric_df.describe().map(
                lambda x: round(x, 2) if x == 0 or abs(x) >= 0.001 else f"{x:.2e}"
            ).to_dict()

        # KDE curves for continuous columns; value-count bars for categorical
        # ones (a KDE of a discrete code is meaningless). Identifiers get neither.
        histograms = summary_histograms(df, columns=continuous_columns)
        categorical_histograms = categorical_bars(df, categorical_columns)
        # Binned twin of each KDE curve, so the reader can switch a continuous
        # chart to bars when the data is effectively discrete (issue #212).
        histogram_bars = continuous_bars(df, columns=continuous_columns)

        for v in summary_statistics.values():
            for old_key in list(v.keys()):
                if old_key in ["25%", "50%", "75%"]:
                    new_key = old_key.replace("%", "th percentile")
                    v[new_key] = v.pop(old_key)

        hdf5_multi_dataset = file_type == ".h5" and bool(selected)
        selected_dataset_keys = selected

        # Per-column summary for categorical features (numeric codes included).
        # Reports non-null count, distinct values, the most frequent value, its
        # frequency, and that frequency as a percentage of the non-null values.
        categorical_summary = {}
        for col in categorical_columns:
            # value_counts() and nunique() both hash, so a column holding
            # arrays/lists/dicts (parquet/HDF5/JSON) would raise and take the
            # whole summary down. Normalize such columns first.
            series = hashable_series(df[col])
            counts = series.value_counts(dropna=True)
            count = int(series.notna().sum())
            freq = int(counts.iloc[0]) if not counts.empty else 0
            top = str(counts.index[0]) if not counts.empty else "—"
            if len(top) > 80:
                top = top[:77] + "..."
            categorical_summary[str(col)] = {
                "count": count,
                "unique": safe_nunique(series, dropna=True),
                "top": top,
                "freq": freq,
                "freq_pct": round(freq / count * 100, 1) if count else 0.0,
            }

        # Compact per-identifier note (excluded from stats/plots).
        identifier_summary = {
            str(col): {
                "count": int(df[col].notna().sum()),
                "unique": int(df[col].nunique(dropna=True)),
            }
            for col in identifier_columns
        }

        all_features = continuous_columns + categorical_columns

        response_data = ensure_json_serializable({
            "success": True,
            "message": "File uploaded successfully",
            "records_count": len(df),
            "features_count": len(df.columns),
            "categorical_features": list(categorical_columns),
            "numerical_features": list(continuous_columns),
            "identifier_features": list(identifier_columns),
            "all_features": all_features,
            "column_roles": {str(c): r for c, r in column_roles.items()},
            "summary_statistics": summary_statistics,
            "categorical_summary": categorical_summary,
            "identifier_summary": identifier_summary,
            "histograms": histograms,
            "categorical_histograms": categorical_histograms,
            "histogram_bars": histogram_bars,
            "hdf5_multi_dataset": hdf5_multi_dataset,
            # Columns the reader had to exclude to produce a tabular frame
            # (e.g. array-valued ROOT branches); disclosed so features_count
            # is not read as the whole dataset.
            "excluded_columns": dropped_columns(df),
            "root_tree_selected": file_type == ".root" and bool(selected),
            "selected_dataset_keys": selected_dataset_keys,
        })
        current_app.TEMP_RESULTS_CACHE[cache_key] = {
            "data": response_data,
            "timestamp": time.time(),
            "expires_at": time.time() + (30 * 60),
        }
        return jsonify(response_data)
    except Exception as e:
        file_upload_time_log.error("Error computing summary statistics: %s", e, exc_info=True)
        return jsonify({"success": False, "message": "An internal error occurred"})


@core_bp.route("/column-roles", methods=["POST"])
def set_column_roles():
    """Persist user overrides of inferred column roles for the current session.

    Accepts a JSON body ``{"column_roles": {col: role}}`` (or a bare
    ``{col: role}`` map). The full override set replaces any previous one, so
    sending ``{}`` resets to the inferred defaults. The Data Overview re-fetches
    ``/summary-statistics`` afterwards to recompute with the new roles.
    """
    try:
        data = request.get_json(silent=True) or {}
        overrides = data.get("column_roles", data)
        if not isinstance(overrides, dict):
            return jsonify({"success": False, "message": "Invalid payload"}), 200
        valid_roles = {"continuous", "categorical", "identifier"}
        cleaned = {str(c): r for c, r in overrides.items() if r in valid_roles}
        if session.get("column_roles", {}) != cleaned:
            advance_workspace_input_revision()
        session["column_roles"] = cleaned
        # Overrides change which columns each metric treats as numeric/categorical,
        # so any cached metric results are now stale.
        clear_all_user_cache()
        return jsonify({"success": True, "column_roles": cleaned})
    except Exception as e:
        file_upload_time_log.error("Error setting column roles: %s", e, exc_info=True)
        return jsonify({"success": False, "message": "An internal error occurred"}), 200


@core_bp.route("/feature-set", methods=["POST"])
def extract_features():
    try:
        file_path = confine_to_upload_folder(session.get("uploaded_file_path"))
        file_name = session.get("uploaded_file_name")
        file_type = session.get("uploaded_file_type")

        if not file_path or not os.path.exists(file_path):
            return jsonify({"success": False, "message": "No file uploaded or file not found"}), 200
        if not file_type:
            return jsonify({"success": False, "message": "File type not set in session"}), 200

        file_info = build_file_info(file_path, file_name, file_type)
        df, load_error = load_dataframe(file_info)
        if load_error:
            return jsonify({"success": False, "message": load_error}), 200

        remember_interval_sample(file_info, df)

        numerical_columns = [
            col for col, dtype in df.dtypes.items() if pd.api.types.is_numeric_dtype(dtype)
        ]
        categorical_columns = [
            col for col, dtype in df.dtypes.items() if pd.api.types.is_string_dtype(dtype)
        ]
        all_features = numerical_columns + categorical_columns
        datetime_features = [col for col, dtype in df.dtypes.items() if pd.api.types.is_datetime64_any_dtype(dtype)]

        class_imbalance_features = [
            col for col in all_features if safe_nunique(df[col]) <= 30
        ]

        response_data = {
            "success": True,
            "message": "File uploaded successfully",
            "records_count": len(df),
            "features_count": len(df.columns),
            "categorical_features": list(categorical_columns),
            "numerical_features": list(numerical_columns),
            "all_features": all_features,
            "datetime_features": datetime_features,
            "grouped_columns": [name for name in df.columns if isinstance(name, str)],
            "suggested_time_column": suggest_time_column(df, all_features, datetime_features, categorical_columns),
            "class_imbalance_features": class_imbalance_features,
        }
        return jsonify(response_data)
    except Exception as e:
        file_upload_time_log.error("Error extracting features: %s", e, exc_info=True)
        return jsonify({"success": False, "message": f"{type(e).__name__}: {e}"})
