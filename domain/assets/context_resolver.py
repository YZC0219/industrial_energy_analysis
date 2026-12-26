"""Decision-1A plant context resolver and cross-plant scope consistency guard."""
from __future__ import annotations

from typing import Sequence

from domain.assets.models import DEFAULT_PLANT_ID, validate_identifier


class PlantScopeError(ValueError):
    """Base error for invalid or inconsistent plant scoping (maps to HTTP 422)."""


class PlantSelectionRequired(PlantScopeError):
    """Raised when plant_id cannot be unambiguously resolved under Decision 1A (HTTP 422)."""


class CrossPlantScopeError(PlantScopeError):
    """Raised when scoped assets belong to different plants (HTTP 422)."""


class PlantNotFoundError(PlantScopeError):
    """Raised when an explicitly requested plant_id is not an active plant (HTTP 404/422)."""


def resolve_plant_context(
    requested_plant_id: str | None,
    active_plant_ids: Sequence[str],
    *,
    env_default_plant_id: str | None = None,
) -> str:
    """Resolve the effective plant_id strictly following Decision 1A.

    Rules:
    - If requested_plant_id is provided: validate its identifier format (PlantScopeError),
      verify membership in active_plant_ids (PlantNotFoundError), and return it.
    - If requested_plant_id is None:
      - Never infer from plant name or row ordering.
      - If active_plant_ids contains only the stable business ID 'P01': return 'P01'.
      - Otherwise: accept env_default_plant_id only if valid and active; else raise
        PlantSelectionRequired.
    """
    if isinstance(active_plant_ids, (str, bytes)):
        raise PlantScopeError("active_plant_ids must be a sequence of plant IDs, not a string")

    active_set: set[str] = set()
    for pid in active_plant_ids:
        if isinstance(pid, str):
            active_set.add(pid)

    if requested_plant_id is not None:
        try:
            validated = validate_identifier(requested_plant_id, "plant_id")
        except ValueError as exc:
            raise PlantScopeError(str(exc)) from exc
        if validated not in active_set:
            raise PlantNotFoundError(
                f"Plant {validated!r} was not found among active plants"
            )
        return validated

    if active_set == {DEFAULT_PLANT_ID}:
        return DEFAULT_PLANT_ID

    if env_default_plant_id is not None:
        try:
            env_validated = validate_identifier(env_default_plant_id, "env_default_plant_id")
        except ValueError as exc:
            raise PlantSelectionRequired(
                f"ENERGY_DEFAULT_PLANT_ID is invalid ({exc}); "
                "provide an explicit valid plant_id"
            ) from exc
        if env_validated not in active_set:
            raise PlantSelectionRequired(
                f"ENERGY_DEFAULT_PLANT_ID={env_validated!r} is not an active plant; "
                "provide an explicit active plant_id"
            )
        return env_validated

    if not active_set:
        raise PlantSelectionRequired(
            "No active plants are registered; cannot resolve plant context"
        )
    raise PlantSelectionRequired(
        "Explicit plant_id or ENERGY_DEFAULT_PLANT_ID is required when multiple plants "
        "are active or the sole active plant is not stable ID 'P01'"
    )


def validate_scope_consistency(
    plant_id: str,
    *,
    workshop_plant: str | None = None,
    line_plant: str | None = None,
    equipment_plant: str | None = None,
    meter_plant: str | None = None,
) -> None:
    """Verify every supplied child asset belongs to the resolved plant_id."""
    try:
        resolved_plant = validate_identifier(plant_id, "plant_id")
    except ValueError as exc:
        raise PlantScopeError(str(exc)) from exc

    checks = (
        ("workshop", workshop_plant),
        ("line", line_plant),
        ("equipment", equipment_plant),
        ("meter", meter_plant),
    )
    for asset_label, owner_plant in checks:
        if owner_plant is None:
            continue
        try:
            validated_owner = validate_identifier(owner_plant, f"{asset_label}_plant")
        except ValueError as exc:
            raise PlantScopeError(str(exc)) from exc
        if validated_owner != resolved_plant:
            raise CrossPlantScopeError(
                f"Cross-plant scope mismatch: requested plant_id={resolved_plant!r}, "
                f"but {asset_label} belongs to plant_id={validated_owner!r}"
            )
