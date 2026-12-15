import logging
import os
import tempfile
from contextlib import contextmanager
from contextvars import ContextVar
import uuid

from aidrin.file_handling.readers.base_reader import exact_integer_values
from aidrin.file_handling.readers.csv_reader import csvReader
from aidrin.file_handling.readers.excel_reader import excelReader
from aidrin.file_handling.readers.hdf5_reader import hdf5Reader
from aidrin.file_handling.readers.json_reader import jsonReader
from aidrin.file_handling.readers.npz_reader import npzReader
from aidrin.file_handling.readers.parquet_reader import parquetReader
from aidrin.file_handling.readers.pdc_reader import PDCError, pdcReader
from aidrin.file_handling.readers.root_reader import rootReader
from aidrin.file_handling.readers.zarr_reader import zarrReader


_loaded_table = ContextVar("aidrin_loaded_table", default=None)


@contextmanager
def using_loaded_table(frame, file_info=None):
    """Bind one in-memory table to a unique input for synchronous metric calls.

    Each read gets a private copy, as when reading an ordinary cached file.
    Omit file_info for synthetic inputs, or supply the exact reader input
    whose table was already parsed in the same request.
    """
    if file_info is None:
        file_info = (f"collection:{uuid.uuid4().hex}", "Collection", ".collection")
    token = _loaded_table.set((file_info, frame))
    try:
        yield file_info
    finally:
        _loaded_table.reset(token)


# Notes:
# To add support for new file types:
# - Add a new subclass of BaseFileReader with a .read() method
#       (and optionally .parse(), .filter()) to 'file_readers'.
# - Register the class in READER_MAP.
# - Add a display name and extension to SUPPORTED_FILE_TYPES for the front end.
# - Formats that are CLI/library/Globus-only (e.g. Zarr directories) go in
#   GLOBUS_FILE_TYPES but not SUPPORTED_FILE_TYPES (local upload dropdown).
# - PDC (.pdc descriptors naming objects on a running PDC server) is
#   CLI/library-only: it needs a reachable server, so it is in neither list.

# Reader Map. Used to create file type specific parsing
READER_MAP = {
    ".csv": csvReader,
    ".npz": npzReader,
    ".xls, .xlsb, .xlsx, .xlsm": excelReader,
    ".json": jsonReader,
    ".h5": hdf5Reader,
    ".parquet": parquetReader,
    ".root": rootReader,
    ".zarr": zarrReader,
    ".pdc": pdcReader,
    # Add additional file types here
}

# Supported file types. Read on front end to create local upload select features.
SUPPORTED_FILE_TYPES = [
    (".csv", "CSV"),
    (".xls, .xlsb, .xlsx, .xlsm", "Excel"),
    (".json", "JSON"),
    (".npz", "NumPy"),
    (".h5", "HDF5"),
    (".parquet", "Parquet"),
    (".root", "ROOT"),
    # Add additional file types here using the format:
    # (file_type,file_type_name)
]

# Extra extensions the browser file dialog should offer for a given type. The
# READER_MAP key stays canonical (".h5"), so nothing downstream changes; these
# are only the other spellings the same format is published under. HDF5 ships as
# both ".h5" and ".hdf5", and an accept filter of ".h5" alone greys the other out.
FILE_TYPE_ACCEPT_EXTENSIONS = {
    ".h5": ".h5,.hdf5",
}


def accept_extensions_for(file_type):
    """Browser ``accept`` value for a supported file type."""
    return FILE_TYPE_ACCEPT_EXTENSIONS.get(file_type, file_type)


# Globus (and other path-based surfaces) may include directory-shaped formats
# that are not offered in the local browser upload dropdown.
GLOBUS_FILE_TYPES = SUPPORTED_FILE_TYPES + [
    (".zarr", "Zarr"),
]

# File types that accept selected_keys for multi-array / multi-dataset selection.
_SELECTION_FILE_TYPES = {".h5", ".root", ".zarr", ".pdc"}


class ReaderReturnedNone(RuntimeError):
    """A reader parsed the source but produced no DataFrame.

    Raised only for formats where returning ``None`` would be misread as
    "unsupported file type" (see ``_RAISE_ON_EMPTY_FILE_TYPES``).
    """


# Formats whose readers legitimately refuse ambiguous inputs (a multi-array
# HDF5/Zarr store, a multi-tree ROOT file, or PDC objects, needing
# selected_keys). Returning None there is indistinguishable from "unsupported
# type", so raise instead and let the CLI print one error.
_RAISE_ON_EMPTY_FILE_TYPES = {".h5", ".root", ".zarr", ".pdc"}

# logger config
file_upload_time_log = logging.getLogger("file_upload")

# ---------------------------------------------------------------------------
# Frame cache
#
# The first ``read_file`` for an upload materialises the parsed DataFrame into an
# on-disk Arrow/Feather artifact next to the source.  Subsequent calls (one per
# metric task) reload that artifact instead of re-parsing the source.
#
# Only formats whose reader output round-trips through Feather without dtype or
# value drift are cached (verified at pandas 2.2.1).  json/npz/hdf5 build object
# and list columns that Feather would silently alter or reject, so they are never
# cached and always parsed directly — preserving their exact original behaviour.
# ---------------------------------------------------------------------------
_FRAME_CACHE_SUFFIX = ".aidrin.feather"
_CACHEABLE_FILE_TYPES = {".csv", ".parquet", ".xls, .xlsb, .xlsx, .xlsm"}


def _frame_cache_enabled():
    # Opt-out switch so the cache can be disabled without code changes.
    return os.environ.get("AIDRIN_FRAME_CACHE", "1") != "0"


def _frame_cache_path(file_path):
    # Key on (size, mtime_ns) so any content change yields a different cache file
    # name: a changed source simply misses the cache (and the old artifact is
    # later reaped) rather than risking a stale read from a coarse mtime compare.
    st = os.stat(file_path)
    return f"{file_path}.{st.st_size}-{st.st_mtime_ns}-v4{_FRAME_CACHE_SUFFIX}"


def clear_frame_cache(file_path):
    """Best-effort removal of the on-disk Feather cache sidecar for ``file_path``.

    The web app reaps its cache sidecars via the ``UPLOAD_FOLDER`` prune task
    (see ``worker.tasks.prune_upload_folder``), but CLI invocations read files
    from arbitrary, unmanaged locations on disk with nothing to sweep them
    later. Callers that own a single, short-lived invocation (e.g. the CLI's
    ``main()``) should call this once after the run so the sidecar doesn't
    linger next to the source file. Safe to call even when no cache was
    written (unsupported type, disabled cache, or write failure).
    """
    if not file_path or not os.path.exists(file_path):
        return
    try:
        cache_path = _frame_cache_path(file_path)
    except OSError:
        return
    try:
        os.remove(cache_path)
    except OSError:
        pass


def _write_frame_cache(cache_path, df):
    """Best-effort atomic Feather write of ``df`` to ``cache_path``.

    Returns ``True`` on success.  Returns ``False`` — leaving no artifact — on
    any failure (unwritable directory, unserialisable frame, missing pyarrow) so
    the caller can fall back to the in-memory frame without surfacing an error.
    """
    try:
        cache_dir = os.path.dirname(cache_path) or "."
        fd, tmp_path = tempfile.mkstemp(suffix=".tmp", dir=cache_dir)
        os.close(fd)
        try:
            df.to_feather(tmp_path)
            os.replace(tmp_path, cache_path)
            return True
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
    except Exception as e:
        file_upload_time_log.warning("Frame cache write skipped: %s", e)
        return False


def parse_file(file_info):
    """

    Parses a structured file to extract top-level keys or group identifiers.

    Parameters
    ----------
    file_info: tuple
        (file_path, file_name, file_type) where:
            -file_path: str, relative or absolute path of the file.
            -file_name: str, file name.
            -file_type: str, file format. Passed from front end select value.
    Returns
    ----------
    list, None, or str
    List of top-level keys if available, None if unsupported, or error
    message string if parsing fails.
    """
    file_path, file_name, file_type = file_info[:3]
    file_upload_time_log.info("Parsing File for keys...")
    try:
        if file_type in READER_MAP:
            keys = READER_MAP[file_type](file_path, file_upload_time_log).parse()
            return keys
        else:
            file_upload_time_log.warning(f"Unsupported file type: {file_type}")
            return None
    except Exception as e:
        file_upload_time_log.error(f"Error while File Parsing: {e}")
        return str(e)


def filter_file(file_info, kept_keys):
    """
    Filters the file to include only the specified
    top-level keys provided in kept_keys.

    Parameters
    ----------
    file_info: tuple
        (file_path, file_name, file_type) where:
            -file_path: str, relative or absolute path of the file.
            -file_name: str, file name.
            -file_type: str, file format. Passed from front end select value.
    Returns
    ----------
    str or None
    New filtered file path as str, None if the file type is not supported,
    or error message string if unsuccessful.
    """
    file_path, _, file_type = file_info[:3]
    file_upload_time_log.info(f"Filtering file on Keys: {kept_keys}")
    if file_type in READER_MAP:
        filtered_data_path = READER_MAP[file_type](
            file_path, file_upload_time_log
        ).filter(kept_keys)
        file_upload_time_log.info(f"Filtered File saved to: {filtered_data_path}")
    else:
        file_upload_time_log.warning(f"Unsupported file type: {file_type}")
        return None

    return filtered_data_path


# Parses the uploaded file into a pandas database


def _unpack_file_info_extras(file_info):
    """Extract optional ``selected_keys`` / custom-loader extras from ``file_info``.

    Celery workers have no Flask session, so the web layer may embed:
      ``(path, name, type, selected_keys)``
      ``(path, name, type, loader_spec)``
      ``(path, name, type, selected_keys, loader_spec)``

    ``selected_keys`` is a list when present. A trailing ``path.py:function``
    string is treated as the custom loader spec.
    """
    selected_keys = None
    embedded_loader = None
    extras = list(file_info[3:]) if len(file_info) > 3 else []
    if not extras:
        return None, None
    if isinstance(extras[-1], str) and ":" in extras[-1]:
        embedded_loader = extras.pop()
    if extras:
        selected_keys = extras[0]
    return selected_keys, embedded_loader


def read_file(file_info, columns=None, loader=None, *, write_cache=True, nullable_csv=False, sample_rows=None,
              allow_csv_integer_metadata=False, exact_csv_decimals=True):
    """

    Parses a given file into pandas Dataframe.

    For dtype-stable formats (csv, parquet, excel) the parsed frame is cached on
    disk so that repeated calls for the same upload reload the cached artifact
    instead of re-parsing the source.  ``columns`` lets a caller request only a
    subset of columns, read directly from the cache when available.

    Parameters
    ----------
    file_info: tuple
        (file_path, file_name, file_type) where:
            -file_path: str, relative or absolute path of the file.
            -file_name: str, file name.
            -file_type: str, file format. Passed from front end select value.
            - optional selected_keys (4th element) for HDF5/Zarr path selection.
    columns: list of str, optional
        When given, only these columns are returned.
    loader: str, optional
        Custom loader spec ``path.py:function``. When set (or present in the
        headless/Flask loader context), skips built-in readers.
    write_cache: bool, optional
        Allow a new frame cache beside the source. Existing cache reads are
        available even when this is disabled.
    nullable_csv: bool, optional
        Parse CSV integers with nullable dtypes for stacking. Bypass ordinary
        frame caches, which may already contain rounded integers. Other file
        formats and the default read path retain their existing behavior.
    sample_rows: int, optional
        Return up to this many rows from a bounded reader preview, or None
        when a preview is unavailable. Never falls back to a full read.
    allow_csv_integer_metadata: bool, optional
        Allow nullable CSV reads to keep exact integer tokens separately from
        mixed float columns. Use only when all consumers read that metadata.
    exact_csv_decimals: bool, optional
        Make nullable CSV reads refuse fractional tokens that a double cannot
        hold exactly. When False they round to the nearest double, as in the
        default read path; integral tokens that would round still refuse.
    Returns
    ----------
    pd.Dataframe, None, or str
    Parsed data as a DataFrame, None if file is unsupported,
    or error message string if an exception occurs.
    Raises ``CustomLoaderError`` when an active custom loader fails.
    For Zarr, an empty read raises ``ReaderReturnedNone`` so callers can
    supply ``selected_keys``.
    """
    loaded = _loaded_table.get()
    if loaded is not None and tuple(file_info) == tuple(loaded[0]):
        frame = loaded[1]
        if sample_rows is not None:
            frame = frame.iloc[:sample_rows]
        return (frame if columns is None else frame[columns]).copy(deep=True)

    from aidrin.file_handling.custom_loader import (
        CustomLoaderError,
        _format_loader_failure,
        get_active_loader_spec,
        load_dataframe,
    )

    file_upload_time_log.info("File parsing initiated...")

    file_path, file_name, file_type = file_info[:3]
    selected_keys, embedded_loader = _unpack_file_info_extras(file_info)
    # path and name are passed from flask, if not in session = None
    if not file_path and file_name:
        file_upload_time_log.error("Missing file path or file name.")
        return None

    # Check if the file actually exists
    if file_path and not os.path.exists(file_path):
        file_upload_time_log.error(f"File not found: {file_path}")
        return f"File not found: {file_path}"

    # Prefer an explicit/context loader; fall back to a spec embedded in
    # file_info (Celery has no Flask session, so the web layer packs it there).
    loader_spec = get_active_loader_spec(loader) or embedded_loader
    if sample_rows is not None:
        reader_cls = READER_MAP.get(file_type)
        if not file_path or loader_spec or not hasattr(reader_cls, "read_sample"):
            return None
        try:
            return reader_cls(file_path, file_upload_time_log).read_sample(sample_rows, columns)
        except (OSError, ValueError):
            return None

    if loader_spec:
        try:
            kwargs = {}
            if selected_keys is not None:
                kwargs["selected_keys"] = selected_keys
            df = load_dataframe(loader_spec, file_path, **kwargs)
            file_upload_time_log.info("File loaded via custom loader: %s", loader_spec)
            if columns is not None:
                df = df[columns]
            return df
        except CustomLoaderError as exc:
            # Raise so CLI/library/web never treat a loader failure as a silent miss.
            file_upload_time_log.error("%s", exc, exc_info=True)
            raise
        except Exception as e:
            file_upload_time_log.error(
                "Unexpected custom loader error: %s", e, exc_info=True
            )
            raise CustomLoaderError(
                _format_loader_failure(loader_spec, file_path, f"{type(e).__name__}: {e}")
            ) from e

    if file_type not in READER_MAP:
        file_upload_time_log.warning(f"Unsupported file type: {file_type}")
        return None

    try:
        cacheable = _frame_cache_enabled() and file_type in _CACHEABLE_FILE_TYPES and not (nullable_csv and file_type == ".csv")
        cache_path = _frame_cache_path(file_path) if cacheable else None

        # Fast path: reload a fresh cache without touching the source.
        if cacheable and os.path.exists(cache_path):
            try:
                import pandas as pd

                df = pd.read_feather(cache_path, columns=columns)
                file_upload_time_log.info("File loaded from frame cache!")
                return df
            except Exception as e:
                # Corrupt/unreadable cache — fall through and re-parse.
                file_upload_time_log.warning(
                    "Frame cache unreadable, rebuilding: %s", e
                )

        # Slow path: parse the source once.
        reader_cls = READER_MAP[file_type]
        if file_type in _SELECTION_FILE_TYPES:
            reader = reader_cls(file_path, file_upload_time_log, selected_keys=selected_keys)
        else:
            reader = reader_cls(file_path, file_upload_time_log)
        if nullable_csv and file_type == ".csv":
            df = reader.read(nullable=True, allow_integer_metadata=allow_csv_integer_metadata,
                             exact_decimals=exact_csv_decimals)
        else:
            df = reader.read()
        file_upload_time_log.info("File successfully parsed!")

        # If a reader returns None (for example an invalid Zarr store/path or
        # incompatible arrays), surface a clear error instead of allowing
        # downstream code to raise ``AttributeError: 'NoneType'``.
        if df is None:
            msg = (
                f"Reader returned no DataFrame for {file_path}. "
                "Check the store/path or selected keys; reader returned None."
            )
            if file_type in _RAISE_ON_EMPTY_FILE_TYPES and hasattr(reader, "inventory"):
                # Name the layout and point at the command that shows it, so
                # the caller doesn't have to guess why an ambiguous multi-array
                # store refused to flatten into one table.
                layout = reader.inventory().get("type")
                if layout == "multi_dataset":
                    msg = (
                        f"{file_type} store '{file_path}' has layout 'multi_dataset' "
                        "and needs an explicit dataset selection. Run "
                        f"`aidrin inventory {file_path}` to see the dataset/array "
                        "list, then pass --selected-keys (CLI) or "
                        "selected_keys=[...] (library) with compatible paths."
                    )
                elif layout == "empty":
                    msg = f"{file_type} store '{file_path}' has no readable datasets/arrays."
            file_upload_time_log.error(msg)
            # For HDF5/Zarr stores, prefer raising so the CLI/runner prints a
            # single clear error and exits non-zero.
            if file_type in _RAISE_ON_EMPTY_FILE_TYPES:
                raise ReaderReturnedNone(msg)
            # Every other format keeps returning None, which callers already
            # treat as unreadable. Returning the message string instead would
            # silently satisfy len()/truthiness checks at the call sites.
            return None

        # Best-effort cache for future calls. Failure is non-fatal: we still
        # return the freshly parsed frame below, so a read-only directory or an
        # unserialisable frame never turns a successful parse into an error.
        if cacheable and write_cache and not exact_integer_values(df):
            _write_frame_cache(cache_path, df)

        if columns is not None:
            df = df[columns]
        return df

    except ReaderReturnedNone:
        # Raised above on purpose: re-raise so the top-level CLI/runner prints
        # a single clear error and exits non-zero.
        raise
    except ImportError:
        # A missing optional reader dependency (e.g. aidrin[zarr]) is a setup
        # problem, not an unreadable file. Its message carries the install
        # command, so let it through rather than flattening it.
        raise
    except PDCError:
        # Bad descriptor, unreachable server or missing object: the message
        # says which, so let it through rather than flattening it.
        raise
    except Exception as e:
        if nullable_csv and file_type == ".csv":
            raise ValueError(f"Unable to read CSV losslessly for stacking: {e}") from e
        file_upload_time_log.error(f"Error while Reading File: {e}", exc_info=True)
        return "Unable to read the uploaded file."
