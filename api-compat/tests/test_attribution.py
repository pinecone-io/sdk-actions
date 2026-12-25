import unittest

from driver.attribution import Commit, attribute


class Attribute(unittest.TestCase):
    def attribute(self, wanted, *states):
        """Each state is the text of its keys, or None for a commit that can't be compared."""
        rows = [None if state is None else {(key, "rule") for key in state} for state in states]
        history = [Commit(str(index), "") for index in range(1, len(states))]
        found = attribute({(key, "rule") for key in wanted}, "0", history, lambda id: rows[int(id)])
        return {name: commit.id for (name, _), commit in found.commits.items()}, found.not_compared

    def test_first_commit_wins_even_when_the_row_comes_and_goes(self):
        self.assertEqual(self.attribute("ab", "", "a", "", "ab"), ({"a": "1", "b": "3"}, 0))

    def test_row_already_there_at_the_start_is_unattributed(self):
        self.assertEqual(self.attribute("ab", "a", "ab"), ({"b": "1"}, 0))

    def test_row_that_appears_after_a_gap_is_unattributed(self):
        self.assertEqual(self.attribute("ab", "", None, "a", "ab"), ({"b": "3"}, 1))
        self.assertEqual(self.attribute("a", None, "a"), ({}, 0))

    def test_row_that_goes_away_and_comes_back_names_the_commit_that_brought_it_back(self):
        self.assertEqual(self.attribute("a", "a", "", "a"), ({"a": "2"}, 0))
        self.assertEqual(self.attribute("a", "", None, "a", "", "a"), ({"a": "4"}, 1))

    def test_stops_once_every_row_is_explained(self):
        self.assertEqual(self.attribute("a", "", "a", None), ({"a": "1"}, 0))
