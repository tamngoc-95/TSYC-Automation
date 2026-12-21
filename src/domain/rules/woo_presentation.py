"""How verified product metadata is presented on a WooCommerce product.

2026-10-16 owner request: the author must not be repeated in the product
description. It stays in internal_products.author / product_details and is
shown once, as the WooCommerce "Tác giả" product attribute ("Additional
information" tab). The other verified details lines ("Nhà xuất bản: X",
"Số trang: 56", ...) become attributes the same way, so the description is
prose only -- no author/publisher/ISBN metadata section.

Conservative fallback: a details value that is not a plain "Label: value"
list (e.g. a combo's numbered list of volumes) cannot be split into
attributes without guessing, so it stays in the description as a list --
minus its author line, which is still an attribute.

Pure functions only; used by scripts/create_woocommerce_draft.py and
scripts/update_woocommerce_draft_content.py.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

from src.domain.rules import author_rules, contributor_roles, storefront_text

AUTHOR_ATTRIBUTE_NAME = "Tác giả"
_AUTHOR_LABELS = frozenset({"tác giả", "đồng tác giả", "author", "authors", "autor", "autorin", "autoren"})
_DETAIL_LINE_RE = re.compile(r"^\s*([^:：\n]{1,40}?)\s*[:：]\s*(\S.*?)\s*$")
_MAX_ATTRIBUTE_VALUE_LENGTH = 200


def _detail_lines(product_details: str | None) -> list[str]:
    if not product_details:
        return []
    text = storefront_text.decode_html_entities(str(product_details))
    return [line.strip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n") if line.strip()]


def parse_detail_line(line: str) -> tuple[str, str] | None:
    """("Label", "value") for a plain "Label: value" line, else None."""
    match = _DETAIL_LINE_RE.match(line)
    if not match or len(match.group(2)) > _MAX_ATTRIBUTE_VALUE_LENGTH:
        return None
    label = " ".join(match.group(1).split())
    if not label or label[0].isdigit():
        return None
    return label, match.group(2)


def is_author_detail_line(line: str) -> bool:
    parsed = parse_detail_line(line)
    return parsed is not None and parsed[0].casefold() in _AUTHOR_LABELS


def details_are_attribute_list(product_details: str | None) -> bool:
    """True when every details line is a plain "Label: value" pair."""
    lines = _detail_lines(product_details)
    return bool(lines) and all(parse_detail_line(line) for line in lines)


def description_detail_lines(product_details: str | None) -> list[str]:
    """Details lines still rendered in the description: none when the
    whole list becomes attributes; otherwise every line except the
    author line (never shown twice)."""
    if details_are_attribute_list(product_details):
        return []
    return [line for line in _detail_lines(product_details) if not is_author_detail_line(line)]


def author_names(author: str | None) -> list[str]:
    """Verified author names, roles/honorifics removed (author_rules)."""
    return [name for name in author_rules.split_person_names(author) if name]


def build_attributes(
    product: Mapping[str, Any],
    content: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """
    WooCommerce product attributes (custom, visible, not for variations):
    "Tác giả" from the verified internal_products.author -- or, when
    product_metadata.contributor_roles holds verified roles, one attribute
    per role ("Tác giả", "Người kể lại", "Minh họa", ...) -- then -- only
    when the details value is a plain attribute list -- every other
    details line in its stored order. Never invents a value: an absent
    author or detail simply produces no attribute.
    """
    attributes: list[dict[str, Any]] = []

    def add(name: str, options: list[str]) -> None:
        attributes.append(
            {"name": name, "position": len(attributes), "visible": True, "variation": False, "options": options}
        )

    seen = {AUTHOR_ATTRIBUTE_NAME.casefold()}
    roles = contributor_roles.verified_contributors(product.get("product_metadata"))
    if roles:
        # Verified roles replace the merged author field: a reteller or
        # illustrator is never presented as "Tác giả".
        for label, role_names in contributor_roles.attribute_groups(roles):
            add(label, role_names)
            seen.add(label.casefold())
        names = [name for name, _role in roles]
    else:
        names = author_names(product.get("author"))
        if names:
            add(AUTHOR_ATTRIBUTE_NAME, names)

    details = content.get("product_details")
    if details_are_attribute_list(details):
        for line in _detail_lines(details):
            label, value = parse_detail_line(line)  # type: ignore[misc]
            if label.casefold() in _AUTHOR_LABELS:
                if not names:
                    # No verified structured author: the details line is the
                    # only (already-approved) statement of it.
                    add(AUTHOR_ATTRIBUTE_NAME, [value])
                    names = [value]
                continue
            if label.casefold() in seen:
                continue
            seen.add(label.casefold())
            add(label, [value])
    return attributes


def attribute_value_key(value: str) -> str:
    """Whitespace- and case-insensitive key of one attribute value (the
    bridge computes the same key on the server)."""
    return " ".join(str(value).split()).casefold()


def localized_attribute_labels(product_details: str | None) -> list[tuple[str, str]]:
    """[(value, label)] for an EN/DE translation draft, from that language's
    own APPROVED product_details ("Publisher: Kim Đồng", "Seiten: 64").

    The bridge copies the VI source's attributes (values unchanged) and
    renames an attribute only when its joined options equal one of these
    values exactly. Nothing is translated here: the label is the approved
    text's own wording. A value given two different labels is ambiguous and
    left out, so that attribute keeps its VI label and is reported.
    """
    labels: dict[str, tuple[str, str]] = {}
    ambiguous: set[str] = set()
    for line in _detail_lines(product_details):
        parsed = parse_detail_line(line)
        if parsed is None:
            continue
        label, value = parsed
        key = attribute_value_key(value)
        if key in labels and labels[key][1] != label:
            ambiguous.add(key)
        labels.setdefault(key, (" ".join(value.split()), label))
    return [pair for key, pair in labels.items() if key not in ambiguous]


# Fallback labels for an EN/DE copy, keyed by the VI attribute label, used by
# the bridge only when the approved translation does not label that value
# itself. Presentation vocabulary only: the value is never touched. Limited
# to labels whose values are language-neutral (names, publisher names,
# numbers, sizes, ISBN, series names); "Định dạng", "Ngôn ngữ", "Bản quyền"
# hold Vietnamese words and are deliberately absent, so they keep their VI
# label and are reported. (singular, plural): plural when the attribute has
# more than one option. The DE author form follows the existing DE heading
# convention ("Über den Autor / die Autorin"); it is an owner-adjustable
# wording, not a fact.
ATTRIBUTE_LABEL_VOCABULARY: dict[str, dict[str, tuple[str, str]]] = {
    "en": {
        "Tác giả": ("Author", "Authors"),
        "Đồng tác giả": ("Co-author", "Co-authors"),
        "Nguyên tác": ("Original author", "Original authors"),
        "Người kể lại": ("Retold by", "Retold by"),
        "Biên soạn": ("Compiled by", "Compiled by"),
        "Người dịch": ("Translator", "Translators"),
        "Dịch giả": ("Translator", "Translators"),
        "Minh họa": ("Illustrator", "Illustrators"),
        "Nhà xuất bản": ("Publisher", "Publisher"),
        "Số trang": ("Pages", "Pages"),
        "Kích thước": ("Dimensions", "Dimensions"),
        "Trọng lượng": ("Weight", "Weight"),
        "ISBN": ("ISBN", "ISBN"),
        "Bộ sách": ("Series", "Series"),
    },
    "de": {
        "Tác giả": ("Autor / Autorin", "Autorinnen / Autoren"),
        "Đồng tác giả": ("Co-Autor / Co-Autorin", "Co-Autorinnen / Co-Autoren"),
        "Nguyên tác": ("Originalvorlage", "Originalvorlage"),
        "Người kể lại": ("Nacherzählung", "Nacherzählung"),
        "Biên soạn": ("Zusammengestellt von", "Zusammengestellt von"),
        "Người dịch": ("Übersetzung", "Übersetzung"),
        "Dịch giả": ("Übersetzung", "Übersetzung"),
        "Minh họa": ("Illustration", "Illustration"),
        "Nhà xuất bản": ("Verlag", "Verlag"),
        "Số trang": ("Seiten", "Seiten"),
        "Kích thước": ("Format", "Format"),
        "Trọng lượng": ("Gewicht", "Gewicht"),
        "ISBN": ("ISBN", "ISBN"),
        "Bộ sách": ("Reihe", "Reihe"),
    },
}


def attribute_label_vocabulary(lang: str) -> list[tuple[str, str, str]]:
    """[(VI label, singular, plural)] for one translation language."""
    return [(vi, one, many) for vi, (one, many) in ATTRIBUTE_LABEL_VOCABULARY.get(lang, {}).items()]


def comparable_attributes(attributes: Any) -> list[tuple[str, tuple[str, ...]]]:
    """Order-preserving (name, options) pairs for comparing what TSYC
    sent with what WooCommerce stored (ids/positions/slugs ignored)."""
    pairs: list[tuple[str, tuple[str, ...]]] = []
    for attribute in attributes or []:
        if not isinstance(attribute, Mapping):
            continue
        pairs.append(
            (
                " ".join(str(attribute.get("name") or "").split()),
                tuple(" ".join(str(option).split()) for option in attribute.get("options") or []),
            )
        )
    return pairs
