"""Open pandas HDFStore files without PyTables' unrestricted unpickling.

PyTables stores non-primitive attribute values as pickles and auto-unpickles
them on read: any ``numpy.bytes_`` attribute ending in ``b'.'`` is fed to
``pickle.loads`` with no allowlist (``tables/attributeset.py``). Reading one
metadata attribute of an untrusted ``.h5`` file therefore executes whatever
the file's author put there (CVE-2026-134019, GHSA-3r7g-mq96-7hhc, critical).
AIDRIN reads uploaded datasets, so every HDF5 read is an untrusted read.

PyTables before 3.12 has no opt-out; 3.12 added ``allow_pickle``/
``tables.parameters.ALLOW_PICKLE`` but still defaults to on. So we replace the
unpickler used for attributes with one that
only reconstructs the handful of types pandas actually round-trips through
attributes (timezones, date offsets, numpy scalars, PyTables filters).
Anything else raises instead of being constructed.

Route every ``pd.HDFStore`` open through :func:`open_hdf_store` so the guard is
in place before PyTables touches a file.
"""

import io
import logging
import pickle
import sys
import zoneinfo

import pandas as pd
import tables.atom
import tables.attributeset
import tables.exceptions

# What PyTables >= 3.12 raises when a file refuses unpickling; older releases
# have no such setting, so fall back to the generic unpickling error.
_PICKLE_NOT_ALLOWED = getattr(tables.exceptions, "PickleNotAllowedError", pickle.UnpicklingError)

# Exact (module, name) pairs that may be reconstructed. Besides value types
# this holds the few reconstructor functions pickle itself needs.
_ALLOWED_GLOBALS = frozenset(
    [
        ("builtins", "bytearray"),
        ("builtins", "complex"),
        ("builtins", "frozenset"),
        ("builtins", "getattr"),  # resolves to _restricted_getattr, see find_class
        ("builtins", "set"),
        ("copyreg", "_reconstructor"),
        ("numpy", "dtype"),
        ("numpy", "ndarray"),
        ("numpy.core.multiarray", "scalar"),
        ("numpy.core.multiarray", "_reconstruct"),
        ("numpy._core.multiarray", "scalar"),
        ("numpy._core.multiarray", "_reconstruct"),
        ("tables.filters", "Filters"),
        ("zoneinfo", "ZoneInfo"),
    ]
)

# Python 3 writes protocol 0-2 pickles, which PyTables uses for attributes,
# under the Python 2 module names. Map them back before checking the allowlist.
_PY2_MODULES = {"__builtin__": "builtins", "copy_reg": "copyreg"}

# The only (object, attribute) lookups a pickle may make through ``getattr``.
# ``ZoneInfo`` pickles as ``getattr(ZoneInfo, "_unpickle")(key, from_cache)``,
# and pandas 3 stores named timezones (``"Europe/Berlin"``) as ``ZoneInfo``.
_ALLOWED_GETATTR = ((zoneinfo.ZoneInfo, "_unpickle"),)

# Module trees holding dates, timezones and pandas' date offsets. Only classes
# defined inside these trees may be reconstructed from them; see find_class.
_ALLOWED_MODULE_TREES = (
    "datetime",
    "dateutil.tz",
    "pandas._libs.tslibs",
    "pytz",
    "zoneinfo",
)


def _in_allowed_tree(module):
    return any(
        module == allowed or module.startswith(f"{allowed}.")
        for allowed in _ALLOWED_MODULE_TREES
    )


logger = logging.getLogger(__name__)


class UnsafeHDF5Attribute(pickle.UnpicklingError):
    """Raised when an HDF5 pickle names a type we will not reconstruct."""


def _restricted_getattr(obj, name, *default):
    """``getattr`` limited to the lookups in ``_ALLOWED_GETATTR``."""
    if not any(obj is allowed and name == attr for allowed, attr in _ALLOWED_GETATTR):
        raise UnsafeHDF5Attribute(f"refusing to unpickle getattr(..., {name!r})")
    return getattr(obj, name)


class _RestrictedUnpickler(pickle._Unpickler):
    """Reconstructs value types only.

    This subclasses the pure-Python unpickler because the C one cannot refuse
    ``BUILD`` on a global: BUILD with a ``(None, {...})`` state calls
    ``setattr`` on whatever sits below it on the stack, so a file that pushes
    an allowed class and then BUILDs could overwrite that class's attributes
    process-wide (``tables.filters.Filters``, ``zoneinfo.ZoneInfo`` and most
    ``dateutil.tz`` classes are mutable). The cost is roughly 0.5 s per million
    cells of a pickled object column, against 0.04 s for the C unpickler.

    Four rules, because an allowlist on the module alone is not enough:

    * Under protocol 4 a global's *name* may be a dotted attribute path, which
      pickle walks: ``find_class("zoneinfo._tzpath", "os.system")`` resolves to
      the real ``os.system`` through the ``os`` that module imported. A dot in
      the name is therefore refused outright.
    * A module tree yields classes only, so a function reachable from one of
      them (``pandas._libs.tslibs.offsets.to_offset``, an imported
      ``os.system``) is refused.
    * The class must also be *defined* in an allowed tree, so a dangerous class
      re-exported into one cannot be reached either.
    * Nothing returned by ``find_class`` may be the target of ``BUILD``.
    """

    dispatch = dict(pickle._Unpickler.dispatch)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._globals = []

    def find_class(self, module, name):
        module = _PY2_MODULES.get(module, module)
        found = None
        if (module, name) in _ALLOWED_GLOBALS:
            found = _restricted_getattr if (module, name) == ("builtins", "getattr") else self._resolve(module, name)
        elif "." not in name and _in_allowed_tree(module):
            # Safe to import: the module itself is inside an allowed tree.
            candidate = self._resolve(module, name)
            if isinstance(candidate, type) and _in_allowed_tree(
                getattr(candidate, "__module__", "")
            ):
                found = candidate
        if found is not None:
            self._globals.append(found)
            return found
        # PyTables swallows unpickling errors on the attribute path and hands
        # back the raw bytes, so without this line a blocked payload would be
        # invisible.
        logger.warning(
            "Refused to unpickle '%s.%s' from an HDF5 file; it may be "
            "malicious (CVE-2026-134019).",
            module,
            name,
        )
        raise UnsafeHDF5Attribute(f"refusing to unpickle '{module}.{name}'")

    @staticmethod
    def _resolve(module, name):
        # ``name`` holds no dot here, so this is a plain attribute lookup.
        __import__(module)
        return getattr(sys.modules[module], name)

    def load_build(self):
        target = self.stack[-2]
        if any(target is reached for reached in self._globals):
            logger.warning(
                "Refused to set state on '%r' from an HDF5 file; it may be malicious.",
                target,
            )
            raise UnsafeHDF5Attribute(f"refusing to set state on {target!r}")
        super().load_build()

    dispatch[pickle.BUILD[0]] = load_build


class _RestrictedPickleModule:
    """Stand-in for the ``pickle`` module PyTables reads attributes with.

    Writing keeps the real pickler: only loading untrusted bytes is restricted.
    """

    HIGHEST_PROTOCOL = pickle.HIGHEST_PROTOCOL
    UnpicklingError = pickle.UnpicklingError
    dumps = staticmethod(pickle.dumps)

    @staticmethod
    def loads(data, /, *, allow_pickle=True, **kwargs):
        # PyTables >= 3.12 passes the file's ALLOW_PICKLE setting, which the
        # stdlib unpickler does not accept. Honor a refusal, never widen it.
        if not allow_pickle:
            raise _PICKLE_NOT_ALLOWED("automatic unpickling is disabled for this HDF5 file")
        return _RestrictedUnpickler(io.BytesIO(data), **kwargs).load()


def install():
    """Restrict PyTables' unpickling process-wide. Idempotent.

    Covers both pickle readers: HDF5 attributes (``tables.attributeset``) and
    ``ObjectAtom`` values, which pandas stores reach as well
    (``tables.atom``).
    """
    tables.attributeset.pickle = _RestrictedPickleModule
    tables.atom.pickle = _RestrictedPickleModule


def open_hdf_store(file_path, mode="r", **kwargs):
    """``pd.HDFStore`` with the attribute-unpickling guard installed."""
    install()
    return pd.HDFStore(file_path, mode=mode, **kwargs)
