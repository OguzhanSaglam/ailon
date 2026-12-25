"""packages/schemas altındaki JSON Schema'larla doğrulama ve değişmez tanım checksum'ı."""
import hashlib
import json
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from .config import settings
from .errors import invalid


@lru_cache
def _validator(name: str) -> Draft202012Validator:
    return Draft202012Validator(json.loads((Path(settings().schemas_dir) / f"{name}.schema.json").read_text()))


def errors_of(validator: Draft202012Validator, value) -> list[dict]:
    return [{"path": "/".join(map(str, e.absolute_path)) or "(kök)", "message": e.message}
            for e in sorted(validator.iter_errors(value), key=lambda e: list(map(str, e.absolute_path)))][:20]


def validate(name: str, value: dict) -> dict:
    errs = errors_of(_validator(name), value)
    if errs:
        raise invalid(f"Tanım şemaya uymuyor: {errs[0]['path']}: {errs[0]['message']}", errors=errs)
    return value


def validate_input(schema: dict, value) -> list[dict]:
    return errors_of(Draft202012Validator(schema), value)


def check_schema(schema: dict) -> None:
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as e:
        raise invalid(f"input_schema geçerli bir JSON Schema değil: {e.message}") from e
    if "$ref" in json.dumps(schema) and '"$ref": "#' not in json.dumps(schema):
        raise invalid("Şemada dış $ref kullanılamaz.")


def checksum(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
