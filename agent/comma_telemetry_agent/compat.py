"""The only place that imports openpilot.

Forks lay their Python packages out differently. StarPilot keeps cereal and
common under the `openpilot` package; upstream openpilot has them at the top
level. Every import tries both.
"""
from __future__ import annotations

import importlib


class OpenpilotUnavailable(ImportError):
    pass


def _import_first(*names: str):
    errors = []
    for name in names:
        try:
            return importlib.import_module(name)
        except Exception as err:  # a broken build can raise more than ImportError
            errors.append(f"{name}: {err!r}")
    raise OpenpilotUnavailable("; ".join(errors))


def messaging():
    return _import_first("openpilot.cereal.messaging", "cereal.messaging")


def service_names() -> set[str]:
    module = _import_first("openpilot.cereal.services", "cereal.services")
    return set(module.SERVICE_LIST)


def params():
    """Return a Params instance."""
    module = _import_first("openpilot.common.params", "common.params")
    return module.Params()


def read_param(params_obj, key: str):
    """Read a param, returning None when it is unset or unknown to this fork."""
    try:
        value = params_obj.get(key)
    except Exception:
        return None
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            return value
    return value


def _car_params_struct():
    """The capnp CarParams type. Its home moved between openpilot versions."""
    try:
        return _import_first("opendbc.car.structs").car.CarParams
    except Exception:
        return _import_first("openpilot.cereal", "cereal").car.CarParams


def _parse_car_params(struct, raw) -> tuple[str | None, str | None]:
    with struct.from_bytes(raw) as car_params:
        return str(car_params.carFingerprint) or None, str(car_params.brand) or None


def read_car_identity(params_obj) -> tuple[str | None, str | None]:
    """Return (fingerprint, brand) of the last car openpilot recognised.

    Best effort. The agent also remembers the fingerprint itself once it has
    seen a `carParams` message, so this only matters on the first run.
    """
    try:
        struct = _car_params_struct()
    except Exception:
        return None, None

    for key in ("CarParams", "CarParamsPersistent"):
        try:
            raw = params_obj.get(key)
        except Exception:
            continue
        if not raw:
            continue
        try:
            fingerprint, brand = _parse_car_params(struct, raw)
            if fingerprint:
                return fingerprint, brand
        except Exception:
            pass
        # StarPilot stores this param inside a versioned envelope and ships
        # its own reader for it.
        try:
            schema_cache = importlib.import_module("openpilot.starpilot.schema_cache")
            payload = schema_cache.get_cache(params_obj, key)
            if payload:
                fingerprint, brand = _parse_car_params(struct, payload)
                if fingerprint:
                    return fingerprint, brand
        except Exception:
            pass
    return None, None
