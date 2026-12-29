from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class CardValidationError(ValueError):
    pass


class CharacterCardData(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=20_000)
    personality: str = Field(default="", max_length=10_000)
    scenario: str = Field(default="", max_length=10_000)
    first_mes: str = Field(default="", max_length=20_000)
    mes_example: str = Field(default="", max_length=50_000)
    creator_notes: str = Field(default="", max_length=10_000)
    system_prompt: str = Field(default="", max_length=20_000)
    post_history_instructions: str = Field(default="", max_length=20_000)
    alternate_greetings: list[str] = Field(default_factory=list, max_length=20)
    character_book: dict[str, Any] | None = None
    tags: list[str] = Field(default_factory=list, max_length=50)
    creator: str = Field(default="", max_length=200)
    character_version: str = Field(default="1.0", max_length=50)
    extensions: dict[str, Any] = Field(default_factory=dict)


class CharacterCardV2(BaseModel):
    model_config = ConfigDict(extra="allow")

    spec: str = "chara_card_v2"
    spec_version: str = "2.0"
    data: CharacterCardData


MAX_CARD_BYTES = 1_048_576


def _size(card: dict[str, Any]) -> int:
    return len(json.dumps(card, ensure_ascii=False).encode("utf-8"))


def normalize_card(card: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(card, dict):
        raise CardValidationError("Character card must be a JSON object")
    if _size(card) > MAX_CARD_BYTES:
        raise CardValidationError("Character card exceeds 1 MiB")
    spec = card.get("spec")
    try:
        if spec is not None:
            if spec != "chara_card_v2" or card.get("spec_version") != "2.0":
                raise CardValidationError("Only Character Card V2 spec 2.0 is supported")
            parsed = CharacterCardV2.model_validate(card)
            return parsed.model_dump()
        if "name" not in card:
            raise CardValidationError("Character card has no name")
        data = CharacterCardData.model_validate(card)
        return CharacterCardV2(data=data).model_dump()
    except ValidationError as exc:
        raise CardValidationError(str(exc)) from exc


def export_card(role: Any) -> dict[str, Any]:
    card = role.card if isinstance(role.card, dict) else {}
    if card.get("spec") == "chara_card_v2":
        try:
            exported = normalize_card(card)
        except CardValidationError:
            exported = None
        if exported is not None:
            exported["data"]["name"] = role.name
            exported.setdefault("data", {}).setdefault("extensions", {})["aop"] = {
                "role_id": role.id,
                "active": role.active,
                "policy": role.policy,
            }
            return exported
    exported = CharacterCardV2(
        data=CharacterCardData(
            name=role.name,
            description=role.description,
            creator_notes=role.description,
            extensions={"aop_legacy_card": card},
        )
    ).model_dump()
    exported.setdefault("data", {}).setdefault("extensions", {})["aop"] = {
        "role_id": role.id,
        "active": role.active,
        "policy": role.policy,
    }
    return exported
