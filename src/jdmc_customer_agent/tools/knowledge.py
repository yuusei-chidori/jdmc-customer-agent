from __future__ import annotations

import calendar
import json
import re
import unicodedata
from collections.abc import Callable, Iterable
from datetime import date
from pathlib import Path
from typing import Any

from jdmc_customer_agent.schemas import Event, NearbyFacility, StoreInfo, Tenant


def phone_to_extension(phone: str | None) -> str | None:
    if phone is None:
        return None
    digits = "".join(character for character in phone if character.isdigit())
    return digits[-8:] if len(digits) >= 8 else None


# 同じ語の表記ゆれ。検索語とデータの両方を左の表記にそろえる
_VARIANTS = (
    ("子供", ("子ども", "こども")),
    ("おむつ", ("オムツ",)),
    ("車椅子", ("車いす", "車イス")),
    ("障害", ("障がい", "障碍")),
)


def _normalize(value: str) -> str:
    normalized = _normalize_variants(unicodedata.normalize("NFKC", value).casefold())
    return re.sub(r"[\s・·&＆'’\-]", "", normalized)


def _normalize_variants(text: str) -> str:
    for canonical, variants in _VARIANTS:
        for variant in variants:
            text = text.replace(variant, canonical)
    return text


# ほぼ全件に含まれ、絞り込みに役立たない語
# 店名だけでは一致させない（_tokens は小文字化するため小文字で持つ）
_STOP_TOKENS = {"jdmc百貨店", "jdmc", "みどり野"}
_FULL_MATCH = 100
# 階・カテゴリだけで一覧を求められたとき（検索語なし）に返す上限
_BROWSE_LIMIT = 20


def _tokens(query: str) -> list[str]:
    # _normalize は空白を消すため、区切りは正規化の前に分割する
    text = _normalize_variants(unicodedata.normalize("NFKC", query).casefold())
    parts = re.split(r"[\s、,・/]+|の", text)
    tokens = (_normalize(part) for part in parts)
    return [token for token in tokens if len(token) >= 2 and token not in _STOP_TOKENS]


def _score(query: str | None, values: list[str]) -> int:
    """検索語との一致度。0は不一致。"""
    if not query:
        return 1
    needle = _normalize(query)
    fields = [_normalize(value) for value in values if value]
    haystack = "".join(fields)
    if needle and needle in haystack:
        return _FULL_MATCH
    # 「MIKURI JDMC感謝会 アーティスト企画」のような複数語・長い語句は、語ごとの一致と
    # 「アーティスト」のようなキーワードが検索語に含まれるかで数える
    score = sum(token in haystack for token in _tokens(query))
    score += sum(
        len(field) >= 2 and field not in _STOP_TOKENS and field in needle for field in fields
    )
    return score


def _matches(query: str | None, values: list[str]) -> bool:
    return _score(query, values) > 0


def _category_matches(requested: str, actual: str) -> bool:
    return _normalize(requested) in _normalize(actual)


_FLOOR = re.compile(r"(?<![0-9A-Z])(B?[0-9]+F|R)(?![0-9A-Z])")


def _venue_matches(requested: str, venue: str) -> bool:
    # 「2F」が「B2F」に一致しないよう、階は階同士で比べる
    floors = set(_FLOOR.findall(unicodedata.normalize("NFKC", requested).upper()))
    if floors and _normalize(requested) in {_normalize(floor) for floor in floors}:
        return bool(floors & set(_FLOOR.findall(unicodedata.normalize("NFKC", venue).upper())))
    return _matches(requested, [venue])


def _overlaps_month(start: date, end: date, month: int, year: int | None) -> bool:
    years = [year] if year else range(start.year, end.year + 1)
    for candidate in years:
        first = date(candidate, month, 1)
        last = date(candidate, month, calendar.monthrange(candidate, month)[1])
        if start <= last and end >= first:
            return True
    return False


def _date_order(start: date, end: date, anchor: date) -> tuple[int, int]:
    """基準日に開催中 → これから → 終了（新しい順）の並び。"""
    if start <= anchor <= end:
        return (0, (anchor - start).days)
    if start > anchor:
        return (1, (start - anchor).days)
    return (2, (anchor - end).days)


def _ranked[T](items: Iterable[T], score: Callable[[T], int], limit: int) -> list[T]:
    scored = [(score(item), index, item) for index, item in enumerate(items)]
    hits = sorted((entry for entry in scored if entry[0] > 0), key=lambda e: (-e[0], e[1]))
    return [item for _, _, item in hits][: max(0, limit)]


class KnowledgeBase:
    def __init__(self, data_dir: Path, today: date | None = None) -> None:
        self.today = today
        self.tenants = self._load(data_dir / "tenants.json", Tenant)
        self.events = self._load(data_dir / "events_2026.json", Event)
        self.facilities = self._load(data_dir / "nearby_facilities.json", NearbyFacility)
        self.store = StoreInfo.model_validate_json(
            (data_dir / "store_info.json").read_text(encoding="utf-8")
        )
        for tenant in self.tenants:
            expected = phone_to_extension(tenant.representative_phone)
            if tenant.inquiry_extension != expected:
                raise ValueError(f"{tenant.tenant_id}: inquiry_extensionが電話番号規則と不一致です")

    @staticmethod
    def _load(path: Path, model: type[Tenant] | type[Event] | type[NearbyFacility]) -> list[Any]:
        with path.open(encoding="utf-8") as stream:
            values = json.load(stream)
        return [model.model_validate(value) for value in values]

    def search_tenants(
        self,
        query: str | None = None,
        floor: str | None = None,
        category: str | None = None,
        limit: int = 5,
    ) -> dict[str, Any]:
        candidates = [
            tenant
            for tenant in self.tenants
            if (not floor or _normalize(tenant.floor or "") == _normalize(floor))
            # 検索語があるときのカテゴリは絞り込みでなく順位づけに使う
            # （推測したカテゴリで0件になるのを防ぐ）
            and (query or not category or _category_matches(category, tenant.category))
        ]

        def score(tenant: Tenant) -> int:
            base = _score(query, [tenant.name, tenant.description, *tenant.keywords])
            bonus = bool(category and _category_matches(category, tenant.category))
            return base + bonus if base else 0

        if query:
            matches = _ranked(candidates, score, limit)
            return {
                "matches": [item.model_dump(mode="json") for item in matches],
                "count": len(matches),
            }
        # 一覧の質問（「和食を食べたい」→ レストラン街）は5件では足りないため多めに返す
        matches = _ranked(candidates, score, max(limit, _BROWSE_LIMIT))
        return {
            "matches": [item.model_dump(mode="json") for item in matches],
            "count": len(matches),
            "total": len(candidates),
        }

    def get_store_info(self) -> dict[str, Any]:
        return {"matches": [self.store.model_dump(mode="json")], "count": 1}

    def get_tenant_contact(
        self, query: str | None = None, tenant_id: str | None = None
    ) -> dict[str, Any]:
        if tenant_id:
            matches = [tenant for tenant in self.tenants if tenant.tenant_id == tenant_id]
        else:
            matches = _ranked(
                self.tenants, lambda tenant: _score(query, [tenant.name, *tenant.keywords]), 5
            )
        return {
            "matches": [
                {
                    "tenant_id": item.tenant_id,
                    "name": item.name,
                    "representative_phone": item.representative_phone,
                    "inquiry_extension": item.inquiry_extension,
                    "source_ids": item.source_ids,
                }
                for item in matches[:5]
            ],
            "count": min(len(matches), 5),
        }

    def search_events(
        self,
        query: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        month: int | None = None,
        year: int | None = None,
        venue: str | None = None,
        limit: int = 5,
    ) -> dict[str, Any]:
        requested_start = date.fromisoformat(start_date) if start_date else None
        requested_end = date.fromisoformat(end_date) if end_date else None
        candidates = []
        for event in self.events:
            event_end = event.end_date or event.start_date
            if venue and not _venue_matches(venue, event.venue):
                continue
            if month and not _overlaps_month(event.start_date, event_end, month, year):
                continue
            if year and not month and not event.start_date.year <= year <= event_end.year:
                continue
            if requested_start and event_end < requested_start:
                continue
            if requested_end and event.start_date > requested_end:
                continue
            candidates.append(event)
        # 一致度が同じなら、基準日（指定の期間、なければ今日）に近いものを先に返す
        anchor = requested_start or requested_end or self.today
        if anchor:
            candidates.sort(
                key=lambda event: _date_order(
                    event.start_date, event.end_date or event.start_date, anchor
                )
            )

        def score(event: Event) -> int:
            return _score(query, [event.title, event.venue, event.description, *event.keywords])

        matches = _ranked(candidates, score, limit)
        return {
            "matches": [item.model_dump(mode="json") for item in matches],
            "count": len(matches),
            "total": sum(score(event) > 0 for event in candidates),
        }

    def search_nearby_facilities(
        self, query: str | None = None, category: str | None = None, limit: int = 5
    ) -> dict[str, Any]:
        def score(facility: NearbyFacility) -> int:
            base = _score(
                query, [facility.name, facility.address or "", facility.access, *facility.keywords]
            )
            return base + (facility.category == category) if base else 0

        candidates = [
            facility
            for facility in self.facilities
            if query or not category or facility.category == category
        ]
        matches = _ranked(candidates, score, limit)
        return {
            "matches": [item.model_dump(mode="json") for item in matches],
            "count": len(matches),
        }

    def execute(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if tool == "search_tenants":
            return self.search_tenants(**arguments)
        if tool == "get_tenant_contact":
            return self.get_tenant_contact(**arguments)
        if tool == "search_events":
            return self.search_events(**arguments)
        if tool == "search_nearby_facilities":
            return self.search_nearby_facilities(**arguments)
        if tool == "get_store_info":
            return self.get_store_info(**arguments)
        raise ValueError(f"許可されていないToolです: {tool}")
