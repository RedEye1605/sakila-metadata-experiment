from decimal import Decimal

from text_to_sql.dataset import ReferenceSQL
from text_to_sql.evaluation import compare_results, comparison_spec
from text_to_sql.execution import ResultTable


def table(*rows, width=None):
    width = width or len(rows[0])
    return ResultTable(("c",) * width, (), tuple(rows))


def spec(**fields):
    return comparison_spec(ReferenceSQL(question_id="Q001", sql="SELECT 1", **fields))


def test_duplicates_count_and_order_is_ignored():
    rule = spec(column_count=1, column_order="fixed")
    assert compare_results(table((1,), (2,)), table((2,), (1,)), rule).execution_accuracy == 1
    assert compare_results(table((1,), (1,)), table((1,), (2,)), rule).execution_accuracy == 0


def test_column_order_and_aliases_are_ignored_with_one_global_bijection():
    rule = spec(column_count=2, column_order="permutation")
    result = compare_results(table(("a", 1), ("b", 2)), table((1, "a"), (2, "b")), rule)
    assert result.execution_accuracy == 1 and result.column_permutation == (1, 0)
    assert compare_results(table(("a", 2), ("b", 1)), table((1, "a"), (2, "b")), rule).execution_accuracy == 0


def test_numbers_are_compared_exactly_and_order_when_requested():
    assert compare_results(table((Decimal("2.50"),)), table((Decimal("2.5"),)), spec(column_count=1)).execution_accuracy == 1
    ordered = spec(column_count=1, ordered=True)
    assert compare_results(table((1,), (2,)), table((2,), (1,)), ordered).execution_accuracy == 0


def test_wrong_width_is_incorrect():
    assert compare_results(table((1, 2)), table((1,)), spec(column_count=1)).reason == "column_count_mismatch"
