import csv
import io
import re
from decimal import Decimal

import numpy as np
import pandas as pd

from aidrin.file_handling.readers.base_reader import (
    BaseFileReader,
    exact_integer_values,
    possible_rounded_integer_columns,
    preserve_integer_values,
)

# Delimiters a file named .csv is realistically written with.
_DELIMITERS = ",;\t|"
# Enough leading bytes for the sniffer to compare several rows.
_SNIFF_BYTES = 64 * 1024
_INTEGER = re.compile(r"[+-]?[0-9]+")


class csvReader(BaseFileReader):
    def read(self, *, nullable=False, allow_integer_metadata=False, exact_decimals=True):
        delimiter = self._detect_delimiter()
        if not nullable:
            return self._read(self.file_path, delimiter)

        options = {"index_col": False, "sep": delimiter}

        # Infer nullable integers in the C parser, before a blank can cause a
        # float conversion. Converting an already parsed frame is too late.
        frame = pd.read_csv(self.file_path, dtype_backend="numpy_nullable", float_precision="round_trip", **options)
        tokens = pd.read_csv(self.file_path, dtype="string", **options)
        if not frame.isna().equals(tokens.isna()):
            raise ValueError("CSV nullable parsing changed missing values; use a lossless tabular format")
        for column in frame.select_dtypes(include="floating"):
            text = tokens[column]
            # A token spelled exactly as its float's shortest repr round-trips,
            # so only the rest need the per-value Decimal comparison below.
            shortest = frame[column].to_numpy(dtype="float64", na_value=np.nan).astype(str)
            differs = text.notna() & (text.str.strip() != shortest)
            rounded_integers = False
            for value, token in zip(frame[column][differs], text[differs]):
                # Compare decimal values, not binary representations: ordinary
                # decimals such as 0.1 are valid, but rounded IDs spelled with
                # .0 or an exponent must not become false duplicates either.
                token = token.strip()
                if allow_integer_metadata and _INTEGER.fullmatch(token):
                    rounded_integers |= int(token) != float(value)
                    continue
                exact = Decimal(token)
                # Without exact_decimals, a fractional token may round to its
                # nearest double as in the ordinary reader. Integral values
                # still refuse, since rounded IDs would become false duplicates.
                if (exact_decimals or exact == exact.to_integral_value()) and exact != Decimal(str(float(value))):
                    raise ValueError(f"CSV column {column!r} contains values that lose numeric precision")
            if rounded_integers:
                exact_integer_values(frame, create=True)[column] = tuple(
                    None if pd.isna(token) else int(token) if _INTEGER.fullmatch(token.strip()) else float(value)
                    for token, value in zip(text, frame[column])
                )
        # Match the ordinary reader's text dtype (object on pandas 2, str on
        # pandas 3), so CSV/text stacks with other formats remain compatible.
        for column in frame:
            if isinstance(frame[column].dtype, pd.StringDtype):
                values = frame[column].astype(pd.Series([], dtype=str).dtype)
                frame[column] = values.where(values.notna(), float("nan"))
        return frame

    def read_sample(self, rows, columns):
        with open(self.file_path, "rb") as handle:
            prefix = handle.read(_SNIFF_BYTES + 1)
        if len(prefix) > _SNIFF_BYTES:
            prefix = prefix[:_SNIFF_BYTES].rpartition(b"\n")[0]
        delimiter = self._detect_delimiter(prefix.decode("utf-8-sig", errors="replace"))
        return self._read(io.BytesIO(prefix), delimiter, nrows=rows, usecols=columns)

    @staticmethod
    def _read(source, delimiter, nrows=None, usecols=None):
        frame = pd.read_csv(source, index_col=False, sep=delimiter, nrows=nrows, usecols=usecols)
        float_columns = possible_rounded_integer_columns(frame)
        # A nullable unsigned column may come back as strings and leave
        # standard missing markers as literal group keys.
        text_columns = [
            name for name, column in frame.items()
            if pd.api.types.is_string_dtype(column.dtype)
            and column.str.fullmatch(r"\s*[+-]?[0-9]{19,}\s*").any()
        ]
        candidates = [*float_columns, *text_columns]
        if not candidates:
            return frame
        if hasattr(source, "seek"):
            source.seek(0)
        # Read only suspect columns as text so a blank cell cannot cause
        # binary64 rounding before the exact integer conversion.
        raw = pd.read_csv(source, index_col=False, sep=delimiter, nrows=nrows, usecols=candidates, dtype="string")
        for name in candidates:
            if name in text_columns and not raw[name].dropna().str.strip().str.fullmatch(_INTEGER).all():
                continue
            values = []
            for token, parsed in zip(raw[name], frame[name]):
                if pd.isna(token):
                    values.append(None)
                elif _INTEGER.fullmatch(token.strip()):
                    values.append(int(token))
                else:
                    values.append(parsed)
            # Full reads keep ordinary pandas dtypes. Grouped analysis reads
            # the source integers from metadata and previews return them directly.
            preserve_integer_values(frame, name, values, restore_dtype=nrows is not None)
        return frame

    def _detect_delimiter(self, sample=None):
        """Delimiter reported by csv.Sniffer, or comma when it cannot tell.

        A file named .csv is not always comma-separated. Parsing a pipe-, tab-
        or semicolon-separated file as comma-separated counts the separators
        inside quoted text as fields, so the rows look ragged: pandas then
        either raises a ParserError or, when the header has fewer commas than
        the data rows, warns and silently drops columns.

        csv.Sniffer is quoting-aware, so a delimiter inside a quoted column
        name does not mislead it. It raises when there is nothing to detect,
        as in a single-column file, and comma is the right answer there.

        The result is handed to read_csv as ``sep``: passing ``sep=None``
        instead would select pandas' python engine, whose stdlib csv backend
        rejects any field larger than 128 KiB.
        """
        try:
            if sample is None:
                with open(self.file_path, newline="", errors="replace") as handle:
                    sample = handle.read(_SNIFF_BYTES)
            delimiter = csv.Sniffer().sniff(sample, delimiters=_DELIMITERS).delimiter
        except (OSError, csv.Error):
            return ","

        if delimiter != ",":
            self.logger.info("Reading %s with delimiter %r.", self.file_path, delimiter)
        return delimiter
