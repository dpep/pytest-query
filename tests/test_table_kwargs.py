"""Per-target counts as keywords: assert_queries(users=1)."""

import pytest

from pytest_query import assert_only_queries, assert_only_writes, assert_queries, assert_writes
from pytest_query.capture import record


def checkout():
    record("SELECT * FROM users")
    record("INSERT INTO orders (id) VALUES (1)")
    record("INSERT INTO payments (id) VALUES (1)")
    record("UPDATE orders SET paid = 1")


@pytest.mark.parametrize(
    "assertion",
    [
        lambda: assert_queries(users=1, orders=(1, None)),
        lambda: assert_only_queries(users=1, orders=2, payments=(0, None)),
        lambda: assert_writes(orders=2, users=0),
        lambda: assert_only_writes(orders=2, payments=1),
        lambda: assert_only_queries("users", {"orders": 2}, payments=1),  # with the other forms
        lambda: assert_queries(matching="INSERT", orders=1, payments=1),  # with an option
    ],
)
def test_a_keyword_counts_a_table(assertion):
    with assertion():
        checkout()


@pytest.mark.parametrize(
    ("assertion", "message"),
    [
        (lambda: assert_queries(users=2), "expected block to query 'users' exactly 2 times, but it queried"),
        (lambda: assert_only_queries(users=1, orders=2), r"payments: 1 \(not listed\)"),
        (lambda: assert_writes(orders=1), "expected block to write to 'orders' exactly 1 time"),
        (lambda: assert_only_writes(orders=2), r"payments: 1 \(not listed\)"),
    ],
)
def test_a_wrong_count_fails(assertion, message):
    with pytest.raises(AssertionError, match=message), assertion():
        checkout()


@pytest.mark.parametrize(
    ("assertion", "message"),
    [
        (lambda: assert_queries(users="1"), "count for 'users' must be a non-negative int"),
        (lambda: assert_queries("users", users=1), "'users' is listed more than once"),
        (lambda: assert_queries(users=1, exactly=1), "a count applies to one target"),
    ],
)
def test_a_keyword_is_held_to_the_rules_of_a_dict(assertion, message):
    with pytest.raises(ValueError, match=message):
        assertion()


@pytest.mark.parametrize(
    ("typo", "option"),
    [("exacty", "exactly"), ("at_mst", "at_most"), ("atleast", "at_least"), ("matchin", "matching")],
)
def test_a_misspelled_option_is_refused(typo, option):
    # as a table, a count of 0 would always pass
    with pytest.raises(TypeError, match=rf"no option '{typo}'; did you mean {option}=\?.*\{{'{typo}': 0\}}"):
        assert_queries(**{typo: 0})


def test_a_table_may_loosely_resemble_an_option():
    with assert_queries(matches=1):
        record("SELECT * FROM matches")
