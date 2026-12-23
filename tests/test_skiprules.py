"""The skip rules of review objections (review-skip T§2; review-skip F§2 and F§3)."""
import re
from pathlib import Path

import pytest

import kankan
from kankan import skiprules, tune

LIKELIHOOD = ("very unlikely", "unlikely", "possible", "likely", "certain")
EFFECTS = ("minor", "moderate", "serious", "critical")
EFFORT = ("trivial", "small", "medium", "large")


def test_scales_are_listed_from_lowest_to_highest():
    assert skiprules.SCALES == {"likelihood": LIKELIHOOD, "effects": EFFECTS, "fix effort": EFFORT}


def test_scales_have_the_words_the_review_skill_prescribes():
    skill = (Path(kankan.__file__).parent / "skills" / "kankan-review" / "SKILL.md").read_text(encoding="utf-8")
    for item, scale in skiprules.SCALES.items():
        sentence = re.search(rf"`{item.capitalize()}:` Start with (.+?), then", skill)
        assert sentence is not None, item
        assert tuple(re.findall(r"`([^`]+)`", sentence.group(1))) == scale


def test_default_value_gives_the_two_rules():
    first, second = skiprules.parse(tune.BY_KEY["skip_objections_when"].default)
    assert first.as_json() == {
        "rule": "likelihood < possible and effects < serious and fix effort > small",
        "ratings": {"likelihood": ["very unlikely", "unlikely"], "effects": ["minor", "moderate"],
                    "fix effort": ["medium", "large"]}}
    assert second.as_json() == {
        "rule": "likelihood < certain and effects < serious and fix effort > medium",
        "ratings": {"likelihood": ["very unlikely", "unlikely", "possible", "likely"],
                    "effects": ["minor", "moderate"], "fix effort": ["large"]}}


@pytest.mark.parametrize("item,scale", [("likelihood", LIKELIHOOD), ("effects", EFFECTS), ("fix effort", EFFORT)])
def test_each_comparison_on_each_scale_including_its_ends(item, scale):
    compare = {"<": lambda a, b: a < b, "<=": lambda a, b: a <= b, "=": lambda a, b: a == b,
               ">=": lambda a, b: a >= b, ">": lambda a, b: a > b}
    for operator, accepts in compare.items():
        for position, rating in enumerate(scale):
            expected = tuple(other for index, other in enumerate(scale) if accepts(index, position))
            value = f"{item} {operator} {rating}"
            if not expected:  # below the lowest or above the highest
                with pytest.raises(ValueError):
                    skiprules.parse(value)
                continue
            [rule] = skiprules.parse(value)
            assert rule.ratings == {item: expected}, value


def test_two_conditions_on_an_item_give_a_range():
    [rule] = skiprules.parse("likelihood >= unlikely and likelihood <= likely")
    assert rule.ratings == {"likelihood": ("unlikely", "possible", "likely")}


def test_an_item_left_out_is_absent_and_a_whole_scale_stays():
    [rule] = skiprules.parse("effects = minor and fix effort >= medium")
    assert rule.ratings == {"effects": ("minor",), "fix effort": ("medium", "large")}
    [whole] = skiprules.parse("effects >= minor")
    assert whole.ratings == {"effects": EFFECTS}


@pytest.mark.parametrize("value", [
    "likelihood < possible and fix effort > small",
    "LIKELIHOOD < Possible AND Fix Effort > SMALL",
    "likelihood<possible and fix effort>small",
    "  likelihood   <  possible   and   fix    effort >   small  ",
    "likelihood\t<\tpossible and fix\teffort > small",
])
def test_case_and_spacing_give_the_same_canonical_text(value):
    [rule] = skiprules.parse(value)
    assert rule.text == "likelihood < possible and fix effort > small"


def test_spaces_around_the_separator_are_optional():
    rules = skiprules.parse("effects=minor;likelihood <= very   unlikely")
    assert [rule.text for rule in rules] == ["effects = minor", "likelihood <= very unlikely"]


@pytest.mark.parametrize("value", ["", "   ", "\t"])
def test_an_empty_value_gives_no_rule(value):
    assert skiprules.parse(value) == []


@pytest.mark.parametrize("value", [
    "severity = minor",                              # unknown item
    "effects != minor",                              # unknown comparison
    "effects => minor",
    "effects = small",                               # a rating of another item's scale
    "effects = minor;; effects = moderate",          # an empty rule between two `;`
    "effects = minor;",                              # a `;` at the end
    ";effects = minor",                              # a leading `;`
    ";",
    "effects =",                                     # no rating
    "effects",
    "= minor",                                       # no item
    "effects = minor and",                           # a trailing `and`
    "and effects = minor",
    "likelihood < very unlikely",                    # no rating left
    "effects < moderate and effects > minor",
    "effects = minor, fix effort = small",
    "fixeffort = small",
    "effects = minor or effects = moderate",
])
def test_invalid_values_are_refused(value):
    with pytest.raises(ValueError):
        skiprules.parse(value)
